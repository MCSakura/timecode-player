"""工程数据模型与工程文件读写。"""

from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Tuple

from .ltc import normalize_frame_rate

PROJECT_VERSION = 1


def parse_arg(text: str) -> Any:
    """把用户输入的一个参数解析成 int / float / str。"""
    text = text.strip()
    if not text:
        return ""
    low = text.lower()
    if low in ("true", "false"):
        return 1 if low == "true" else 0
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        return text


def format_args(args: List[Any]) -> str:
    return ", ".join(str(a) for a in args)


def parse_args(text: str) -> List[Any]:
    if not text.strip():
        return []
    return [parse_arg(part) for part in text.split(",")]


@dataclass
class OscAction:
    address: str = ""
    args: List[Any] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {"address": self.address, "args": list(self.args)}

    @staticmethod
    def from_dict(data: Dict[str, Any]) -> "OscAction":
        return OscAction(str(data.get("address", "")), list(data.get("args", [])))

    def describe(self) -> str:
        return f"{self.address} {format_args(self.args)}".strip()


@dataclass
class Cue:
    time: float = 0.0
    name: str = ""
    actions: List[OscAction] = field(default_factory=list)
    enabled: bool = True
    cue_id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.cue_id,
            "time": round(float(self.time), 6),
            "name": self.name,
            "enabled": self.enabled,
            "actions": [a.to_dict() for a in self.actions],
        }

    @staticmethod
    def from_dict(data: Dict[str, Any]) -> "Cue":
        cue = Cue(
            time=float(data.get("time", 0.0)),
            name=str(data.get("name", "")),
            enabled=bool(data.get("enabled", True)),
            cue_id=str(data.get("id") or uuid.uuid4().hex[:8]),
        )
        cue.actions = [OscAction.from_dict(a) for a in data.get("actions", [])]
        return cue


@dataclass
class Project:
    audio_path: str = ""
    fps: str = "25"
    gain: float = 1.0
    cues: List[Cue] = field(default_factory=list)
    osc_host: str = "127.0.0.1"
    osc_port: int = 7000
    tc_broadcast: bool = False
    tc_address: str = "/timecode/position"
    ltc_enabled: bool = False
    ltc_device_name: str = ""
    ltc_sample_rate: int = 48000
    ltc_channel: int = 0
    ltc_amplitude: float = 0.25
    link_enabled: bool = False
    bpm: float = 120.0
    # 触发偏移（毫秒）：正数=提前触发，负数=滞后触发；用于补偿 Arena 响应/声卡延迟
    trigger_offset_ms: float = 0.0

    # ------------------------------------------------------------------ 读写
    def to_dict(self) -> Dict[str, Any]:
        return {
            "version": PROJECT_VERSION,
            "audio_path": self.audio_path,
            "fps": self.fps,
            "gain": self.gain,
            "osc": {
                "host": self.osc_host,
                "port": self.osc_port,
                "broadcast": self.tc_broadcast,
                "address": self.tc_address,
            },
            "ltc": {
                "enabled": self.ltc_enabled,
                "device": self.ltc_device_name,
                "sample_rate": self.ltc_sample_rate,
                "channel": self.ltc_channel,
                "amplitude": self.ltc_amplitude,
            },
            "link": {"enabled": self.link_enabled, "bpm": self.bpm},
            "trigger": {"offset_ms": round(self.trigger_offset_ms, 3)},
            "cues": [c.to_dict() for c in self.cues],
        }

    @staticmethod
    def from_dict(data: Dict[str, Any]) -> "Project":
        osc = data.get("osc", {})
        ltc = data.get("ltc", {})
        link = data.get("link", {})
        trigger = data.get("trigger", {})
        project = Project(
            audio_path=str(data.get("audio_path", "")),
            fps=normalize_frame_rate(str(data.get("fps", "25"))),
            gain=float(data.get("gain", 1.0)),
            osc_host=str(osc.get("host", "127.0.0.1")),
            osc_port=int(osc.get("port", 7000)),
            tc_broadcast=bool(osc.get("broadcast", False)),
            tc_address=str(osc.get("address", "/timecode/position")),
            ltc_enabled=bool(ltc.get("enabled", False)),
            ltc_device_name=str(ltc.get("device", "")),
            ltc_sample_rate=int(ltc.get("sample_rate", 48000)),
            ltc_channel=int(ltc.get("channel", 0)),
            ltc_amplitude=float(ltc.get("amplitude", 0.25)),
            link_enabled=bool(link.get("enabled", False)),
            bpm=float(link.get("bpm", 120.0)),
            trigger_offset_ms=float(trigger.get("offset_ms", 0.0)),
        )
        project.cues = [Cue.from_dict(c) for c in data.get("cues", [])]
        return project

    def save(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(self.to_dict(), fh, ensure_ascii=False, indent=2)

    @staticmethod
    def load(path: str) -> "Project":
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        project = Project.from_dict(data)
        if project.audio_path and not os.path.isabs(project.audio_path):
            base = os.path.dirname(os.path.abspath(path))
            project.audio_path = os.path.normpath(os.path.join(base, project.audio_path))
        return project


# ------------------------------------------------------------------ 常用动作
RESOLUME_PRESETS: List[Tuple[str, str, str]] = [
    ("触发 Clip（图层/列）", "/composition/layers/1/clips/1/connect", "1"),
    ("选中列", "/composition/columns/1/connect", "1"),
    ("清除图层", "/composition/layers/1/clear", "1"),
    ("全停 Disconnect All", "/composition/disconnectall", "1"),
    ("图层不透明度", "/composition/layers/1/video/opacity", "1.0"),
    ("图层视频混合", "/composition/layers/1/video/mixer", "1.0"),
    ("主输出不透明度", "/composition/master", "1.0"),
    ("Clip 播放进度(0-1)", "/composition/layers/1/clips/1/transport/position", "0.0"),
    ("Clip 播放速度", "/composition/layers/1/clips/1/transport/position/speed", "1.0"),
    ("设置 BPM", "/composition/tempocontroller/tempo", "120.0"),
    ("节拍重同步", "/composition/tempocontroller/resync", "1"),
]
