"""Ableton Link 节拍同步（通过 aalink 绑定）。"""

from __future__ import annotations

import asyncio
import threading
import time
from typing import Dict, Optional


class LinkSync:
    """在独立线程中运行 asyncio 事件循环并持有一个 Ableton Link 会话。"""

    def __init__(self) -> None:
        self._thread: Optional[threading.Thread] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._link = None
        self._lock = threading.Lock()
        self._bpm = 120.0
        self.ready = False
        self.error = ""

    # ------------------------------------------------------------------ 生命周期
    def start(self, bpm: float = 120.0) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                self.set_tempo(bpm)
                return
            self._bpm = float(bpm)
            self._thread = threading.Thread(target=self._run, name="ableton-link", daemon=True)
            self._thread.start()

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            import aalink

            link = aalink.Link(self._bpm, loop)
            link.quantum = 4.0
            link.start_stop_sync_enabled = True
            link.enabled = True
            self._link = link
            self.ready = True
        except Exception as exc:
            self.error = str(exc)
            self.ready = False
        loop.run_forever()

    def close(self) -> None:
        link = self._link
        if link is not None:
            try:
                link.enabled = False
            except Exception:
                pass
        loop = self._loop
        if loop is not None:
            loop.call_soon_threadsafe(loop.stop)
        self._link = None
        self.ready = False

    # ------------------------------------------------------------------ 控制
    def set_tempo(self, bpm: float) -> None:
        self._bpm = float(bpm)
        link = self._link
        if link is None:
            return
        try:
            link.tempo = float(bpm)
        except Exception as exc:
            self.error = str(exc)

    def set_playing(self, playing: bool) -> None:
        link = self._link
        if link is None:
            return
        try:
            link.playing = bool(playing)
        except Exception:
            pass

    def request_beat(self, beat: float = 0.0) -> None:
        link = self._link
        if link is None:
            return
        try:
            link.request_beat(float(beat))
        except Exception:
            pass

    # ------------------------------------------------------------------ 状态
    def snapshot(self) -> Dict[str, float]:
        link = self._link
        info = {
            "enabled": 1.0 if self.ready else 0.0,
            "tempo": self._bpm,
            "beat": 0.0,
            "phase": 0.0,
            "peers": 0.0,
            "playing": 0.0,
        }
        if link is None:
            return info
        try:
            info["tempo"] = float(link.tempo)
            info["beat"] = float(link.beat)
            info["phase"] = float(link.phase)
            info["peers"] = float(link.num_peers)
            info["playing"] = 1.0 if link.playing else 0.0
        except Exception:
            pass
        return info

    def wait_ready(self, timeout: float = 3.0) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.ready or self.error:
                return self.ready
            time.sleep(0.05)
        return self.ready
