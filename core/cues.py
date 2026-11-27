"""Cue 触发调度：按播放位置推进，命中时间点时返回需要触发的 Cue。"""

from __future__ import annotations

import bisect
from typing import Dict, List, Tuple

from .project import Cue
from .record import classify


class CueRunner:
    def __init__(self) -> None:
        self._cues: List[Cue] = []
        self._last = 0.0
        # 触发偏移（秒）：正数=提前触发，负数=滞后触发。
        # 用于补偿 Arena 接收 OSC 后的响应延迟、声卡输出缓冲延迟等，
        # 让回放画面与音乐重新对齐。
        self.offset = 0.0

    def set_cues(self, cues: List[Cue]) -> None:
        self._cues = list(cues)

    def reset(self, position: float) -> None:
        self._last = float(position)

    def tick(self, position: float) -> List[Cue]:
        position = float(position)
        if position < self._last:
            # 播放位置回退（跳转），本帧不触发
            self._last = position
            return []
        offset = float(self.offset)
        fired: List[Cue] = []
        for cue in self._cues:
            # 有效触发时刻 = cue.time - offset：offset>0 时更早命中（提前）
            if cue.enabled and self._last < cue.time - offset <= position + 1e-6:
                fired.append(cue)
        self._last = position
        return fired


class OpacityInterpolator:
    """透明度渐变回放：忠实发送原始关键帧 + 稀疏段插值补帧。

    真实回放诊断显示：上一版"只发特征点 + 单调段限频30Hz"会把原始密集关键帧抽稀，
    快速滑动时相邻发送值跳变大（>0.15 甚至 0.85），Arena 应用后就是肉眼可见的阶梯/
    卡顿；而发送端其实有把终点 1.0 发出去。因此改为：**原始关键帧全部按时间忠实
    发送**（不丢帧，还原操作本身的平滑度），仅在原始帧较稀疏的区间用约60Hz插值
    补帧填平空隙。
    """

    MIN_INTERVAL = 0.016   # 补帧最小间隔（秒）：约60Hz，快速滑动更平滑
    SEND_EPSILON = 0.005   # 补帧最小值差：小于该差值的中间帧不重复发
    MAX_INTERP_GAP = 0.12  # 相邻关键帧超过该间隔（秒）视为"两次操作之间的空档"，只保持不插值

    def __init__(self) -> None:
        self._tracks: Dict[str, Tuple[List[float], List[float]]] = {}  # address -> (times, values)
        self._cursor: Dict[str, int] = {}        # address -> 下一个未发送原始帧下标
        self._sent_value: Dict[str, float] = {}  # address -> 上次发送的值
        self._sent_at: Dict[str, float] = {}     # address -> 上次发送时的 position
        self._terminal_sent: Dict[str, bool] = {}  # address -> 终点值是否已强制发送
        # 录制期间置 True：暂停回放发送，避免把自己的回放值经 Arena 回推录音进 Cue
        self.muted = False

    def set_cues(self, cues: List[Cue]) -> None:
        tracks: Dict[str, List[Tuple[float, float]]] = {}
        for cue in cues:
            for action in cue.actions:
                if classify(action.address) == "opacity" and action.args:
                    try:
                        value = float(action.args[0])
                    except (TypeError, ValueError):
                        continue
                    tracks.setdefault(action.address, []).append((cue.time, value))
        self._tracks = {}
        for address, points in tracks.items():
            points.sort(key=lambda p: p[0])
            self._tracks[address] = ([p[0] for p in points], [p[1] for p in points])
        self.reset()

    def reset(self) -> None:
        # seek / 重新播放后清空，下一帧按当前位置重新定位（不补发历史帧）
        self._cursor = {}
        self._sent_value = {}
        self._sent_at = {}
        self._terminal_sent = {}

    def tick(self, position: float) -> List[Tuple[str, float]]:
        if self.muted:
            return []
        out: List[Tuple[str, float]] = []
        for address, (times, values) in self._tracks.items():
            n = len(times)
            if n == 0:
                continue
            if address not in self._cursor:
                # 首次 / seek 后：游标定位到当前位置，历史帧不补发
                self._cursor[address] = bisect.bisect_right(times, position)
                self._sent_value[address] = None
                self._sent_at[address] = None
            cur = self._cursor[address]
            last_val = self._sent_value[address]
            last_at = self._sent_at[address]

            # 1) 原始关键帧全部忠实发送（不丢帧，还原操作本身的平滑度）
            while cur < n and times[cur] <= position + 1e-9:
                v = values[cur]
                if last_val is None or abs(v - last_val) > 1e-9:
                    out.append((address, v))
                    last_val = v
                last_at = position
                cur += 1

            # 2) 稀疏段插值补帧（约60Hz），填平原始帧之间的空隙
            interp = self._value_at(times, values, position)
            if interp is not None:
                if last_val is None:
                    out.append((address, interp))
                    last_val = interp
                    last_at = position
                elif (last_at is not None and position - last_at >= self.MIN_INTERVAL
                        and abs(interp - last_val) >= self.SEND_EPSILON):
                    out.append((address, interp))
                    last_val = interp
                    last_at = position

            # 3) 终点兜底：一旦走过最后一个关键帧，必须再发一次终点值。
            #    稀疏录制 + UI 卡顿 + SEND_EPSILON 都有可能在终点前"停住"，
            #    这一步保证 1.0 / 0.0 一定落到 Arena。
            if position >= times[-1] - 1e-9 and not self._terminal_sent.get(address):
                if last_val is None or abs(values[-1] - last_val) > 1e-9:
                    out.append((address, values[-1]))
                    last_val = values[-1]
                    last_at = position
                self._terminal_sent[address] = True

            self._cursor[address] = cur
            self._sent_value[address] = last_val
            self._sent_at[address] = last_at
        return out

    @staticmethod
    def _value_at(times: List[float], values: List[float], position: float):
        if not times or position < times[0]:
            return None  # 尚未进入该渐变区间，不介入
        if position >= times[-1]:
            return values[-1]  # 终点值（淡出时归 0）
        idx = bisect.bisect_right(times, position) - 1  # 所在区间左端点
        if idx < 0:
            return None
        if idx >= len(times) - 1:
            return values[-1]
        t0, t1 = times[idx], times[idx + 1]
        v0, v1 = values[idx], values[idx + 1]
        if t1 - t0 < 1e-9:
            return v1
        if t1 - t0 > OpacityInterpolator.MAX_INTERP_GAP:
            # 两次操作之间有长空档（用户手停住了）：不能线性插值，否则会凭空
            # 造出一段"慢慢滑"的假动作（实测 0->0.039 被拉成 300ms 的缓慢爬升）。
            # 空档内保持上一个落点值，等下一个关键帧到了再跳。
            return v0
        frac = (position - t0) / (t1 - t0)
        return v0 + (v1 - v0) * frac
