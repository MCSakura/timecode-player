"""把 Arena 的实时操作录制成带时间码的 Cue。

播放歌曲时，用户在 Resolume Arena 中触发 Clip / 清层 / 触发列 / 调透明度，
这些操作会通过 Arena 的 OSC Output 推送回本机；本模块按当前播放位置记录，
停止录制后合并成一组 Cue，回放时即可自动重现整段操作。
"""

from __future__ import annotations

import re
import threading
from typing import Callable, Dict, List, Optional, Tuple

from .project import Cue, OscAction

# 只录制"操作类"消息；/selected、/position 等状态推送不产生 Cue
_CLIP_CONNECT = re.compile(r"^/composition/layers/(\d+)/clips/(\d+)/connect$")
_LAYER_CLEAR = re.compile(r"^/composition/layers/(\d+)/clear$")
_COLUMN_CONNECT = re.compile(r"^/composition/columns/(\d+)/connect$")
# 图层组（Layer Group）内的列，Arena 推送的地址是 /composition/groups/G/columns/C/connect
_GROUP_COLUMN_CONNECT = re.compile(r"^/composition/groups/(\d+)/columns/(\d+)/connect$")
# Arena 推送的透明度路径有多种变体：
#   /composition/layers/N/opacity             （图层整体，Resolume 3.x）
#   /composition/layers/N/video/opacity       （Resolume 7 实际推这个）
#   /composition/layers/N/clips/M/opacity     （单个 Clip）
#   /composition/groups/G/video/opacity       （图层组）
_LAYER_OPACITY = re.compile(r"^/composition/layers/(\d+)/(?:video/)?opacity$")
_CLIP_OPACITY = re.compile(r"^/composition/layers/(\d+)/clips/(\d+)/opacity$")
_GROUP_OPACITY = re.compile(r"^/composition/groups/(\d+)/(?:video/)?opacity$")
# 全停：断开所有正在播放的 Clip（Resolume 的 Disconnect All）
_DISCONNECT_ALL = re.compile(r"^/composition/disconnectall$")

MERGE_WINDOW = 0.08  # 非透明度操作，时间差小于该值合并为同一个 Cue 的多个动作（透明度不合并）
OPACITY_THROTTLE = 0.04  # 透明度关键帧采样间隔：回放端逐帧插值，此处只需保留关键帧密度


def classify(address: str) -> Optional[str]:
    """返回操作类型；不可录制的地址返回 None。"""
    if _CLIP_CONNECT.match(address):
        return "clip"
    if _COLUMN_CONNECT.match(address) or _GROUP_COLUMN_CONNECT.match(address):
        return "column"
    if _LAYER_CLEAR.match(address):
        return "clear"
    if _DISCONNECT_ALL.match(address):
        return "disconnectall"
    if _LAYER_OPACITY.match(address) or _CLIP_OPACITY.match(address) or _GROUP_OPACITY.match(address):
        return "opacity"
    return None


def event_name(address: str) -> str:
    match = _CLIP_CONNECT.match(address)
    if match:
        return f"L{match.group(1)} Clip{match.group(2)}"
    match = _LAYER_CLEAR.match(address)
    if match:
        return f"L{match.group(1)} 清层"
    if _DISCONNECT_ALL.match(address):
        return "全停 Disconnect All"
    match = _COLUMN_CONNECT.match(address)
    if match:
        return f"触发第 {match.group(1)} 列"
    match = _GROUP_COLUMN_CONNECT.match(address)
    if match:
        return f"组{match.group(1)} 触发第 {match.group(2)} 列"
    match = _LAYER_OPACITY.match(address)
    if match:
        return f"L{match.group(1)} 透明度"
    match = _CLIP_OPACITY.match(address)
    if match:
        return f"L{match.group(1)} Clip{match.group(2)} 透明度"
    match = _GROUP_OPACITY.match(address)
    if match:
        return f"组{match.group(1)} 透明度"
    return "录制操作"


def clean_args(args: list) -> list:
    """bool 转 int，浮点保留 4 位小数；其余原样保留（录到什么就回放什么）。"""
    cleaned = []
    for value in args:
        if isinstance(value, bool):
            cleaned.append(int(value))
        elif isinstance(value, float):
            cleaned.append(round(value, 4))
        else:
            cleaned.append(value)
    return cleaned


class CueRecorder:
    """录制会话：收集 (时间, 地址, 参数)，停止时合并为 Cue 列表。"""

    def __init__(self) -> None:
        self._events: List[Tuple[float, str, list]] = []
        # 透明度每个地址的采样状态：最后一次采样基准时间 / 最后落盘参数 / 窗口内暂存的最新值
        self._opacity_last_pos: Dict[str, float] = {}
        self._opacity_last_args: Dict[str, list] = {}
        self._opacity_pending: Dict[str, Tuple[float, list]] = {}
        self._lock = threading.Lock()
        self.recording = False
        # 原始透明度事件（未去重），仅用于落盘诊断：录到了多少帧、帧间隔多大
        self.raw_opacity: List[Tuple[float, str, float]] = []
        # 录制时收到无法识别的地址会回调（用于 UI 诊断，不参与录制）
        self.on_unrecognized: Optional[Callable[[str, list], None]] = None

    @property
    def count(self) -> int:
        with self._lock:
            return len(self._events)

    def start(self) -> None:
        with self._lock:
            self._events = []
            self._opacity_last_pos = {}
            self._opacity_last_args = {}
            self._opacity_pending = {}
            self.raw_opacity = []
            self.recording = True

    def handle(self, address: str, args: list, position: float) -> bool:
        """记录一条操作，返回是否被收录。

        在 OSC 接收线程中调用，收到消息的当下即打时间戳；
        若等 UI 线程再处理，界面繁忙时多条消息会被记成同一时刻。
        """
        if not self.recording:
            return False
        kind = classify(address)
        position = round(float(position), 3)
        cleaned = clean_args(args)
        with self._lock:
            if not self.recording:
                return False
            if kind is None:
                cb = self.on_unrecognized
                if cb is not None:
                    try:
                        cb(address, list(args))
                    except Exception:
                        pass
                return False
            if kind == "opacity":
                self._record_opacity(address, position, cleaned)
                return True
            # clip / column / clear / 全停：直接落盘。
            # 注意 /connect 0 是 Arena 的"断开该 Clip"，是真实动作，必须照录，
            # 否则回放时 Clip 只会被触发、永远不会被断开（表现为"按住不松"）。
            self._events.append((position, address, cleaned))
            return True

    def _record_opacity(self, address: str, position: float, cleaned: list) -> None:
        """保留每一次透明度变化（不丢帧），快速滑动才能被完整捕获。

        此前按 OPACITY_THROTTLE 降频，快速滑动时窗口内的中间值被丢弃，连峰值都会
        被吞（快速来回滑动的顶点丢失），回放就"跟不上"。现在每帧变化都落盘，
        仅跳过与上一帧完全相同的值（平段去重），配合回放端逐帧插值器即可精确重现。
        """
        try:
            raw_value = float(cleaned[0]) if cleaned else 0.0
        except (TypeError, ValueError):
            raw_value = 0.0
        if len(self.raw_opacity) < 20000:
            self.raw_opacity.append((position, address, raw_value))
        if cleaned == self._opacity_last_args.get(address):
            return  # 值没变，跳过（平段去重，避免静止时刷屏）
        self._events.append((position, address, cleaned))
        self._opacity_last_args[address] = list(cleaned)

    def stop(self) -> List[Cue]:
        with self._lock:
            self.recording = False
            # 补录每个透明度地址最后一个尚未落盘的值，保留渐变终点
            for address, pending in self._opacity_pending.items():
                pos, cleaned = pending
                if cleaned != self._opacity_last_args.get(address):
                    self._events.append((pos, address, cleaned))
            self._opacity_pending = {}
            self._opacity_last_pos = {}
            self._opacity_last_args = {}
            cues = self.build_cues(self._events)
            self._events = []
            return cues

    @staticmethod
    def build_cues(events: List[Tuple[float, str, list]]) -> List[Cue]:
        cues: List[Cue] = []
        last_trigger: Optional[Cue] = None  # 最近的非透明度 Cue（跨透明度持续参与合并）
        for when, address, args in sorted(events, key=lambda item: item[0]):
            action = OscAction(address=address, args=list(args))
            if classify(address) == "opacity":
                # 透明度一律独立成 Cue（不参与时间窗合并，否则终点值会被吞），
                # 且不更新 last_trigger，避免打断后续普通操作的合并。
                cues.append(Cue(time=when, name=event_name(address), actions=[action]))
                continue
            # 非透明度（clip/列/清层/全停）触发类操作。
            if last_trigger is not None and abs(when - last_trigger.time) <= MERGE_WINDOW:
                # Arena 对同一次操作会重复回推相同 connect（状态同步、多路径回显），
                # 同地址同参数视为重复回推，去重——否则同一操作会被录成多个动作/多个
                # Cue，回放时对 Arena 重复触发（用户感知为"触发乱/丢触发"）。
                duplicate = any(
                    a.address == address and list(a.args) == list(args)
                    for a in last_trigger.actions
                )
                if not duplicate:
                    last_trigger.actions.append(action)
                continue
            cue = Cue(time=when, name=event_name(address), actions=[action])
            cues.append(cue)
            last_trigger = cue
        return cues
