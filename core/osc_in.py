"""OSC 监听：接收 Resolume Arena 的状态反馈（Preferences → OSC → OSC Output）。

Arena 在选中 Clip / 图层 / 列时会推送对应的 /selected 消息，
本模块在后台线程监听 UDP，并持续跟踪当前选中位置。
"""

from __future__ import annotations

import re
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple

from pythonosc.dispatcher import Dispatcher
from pythonosc.osc_server import ThreadingOSCUDPServer

_CLIP_SELECTED = re.compile(r"^/composition/layers/(\d+)/clips/(\d+)/selected$")
_LAYER_SELECTED = re.compile(r"^/composition/layers/(\d+)/selected$")
_COLUMN_SELECTED = re.compile(r"^/composition/columns/(\d+)/selected$")
# Arena 推送的透明度路径有两种变体：
#   /composition/layers/N/opacity         （图层整体，Resolume 3.x）
#   /composition/layers/N/video/opacity   （video 面板下的 opacity，Resolume 7 实际推这个）
#   /composition/layers/N/clips/M/opacity （单个 Clip 的 opacity）
_LAYER_OPACITY = re.compile(r"^/composition/layers/(\d+)/(?:video/)?opacity$")
_CLIP_OPACITY = re.compile(r"^/composition/layers/(\d+)/clips/(\d+)/opacity$")


class OscListener:
    """后台 OSC 监听服务，跟踪 Arena 当前选中的 Clip（图层, 列）、图层与列。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._server: Optional[ThreadingOSCUDPServer] = None
        self._thread: Optional[threading.Thread] = None
        self.on_message: Optional[Callable[[str, List[Any]], None]] = None
        self.last_error = ""
        self.port = 0
        self.clip: Optional[Tuple[int, int]] = None
        self.layer: Optional[int] = None
        self.column: Optional[int] = None
        # Arena 推送的各图层透明度：key=图层号, value=0-100 整数
        self.layer_opacities: Dict[int, int] = {}
        # Arena 推送的各 Clip 透明度：key=(图层号, 列号), value=0-100 整数
        self.clip_opacities: Dict[Tuple[int, int], int] = {}

    @property
    def is_active(self) -> bool:
        return self._server is not None

    def start(self, port: int, host: str = "0.0.0.0") -> bool:
        self.stop()
        dispatcher = Dispatcher()
        dispatcher.set_default_handler(self._handle)
        try:
            server = ThreadingOSCUDPServer((host, int(port)), dispatcher)
        except Exception as exc:
            self._server = None
            self.last_error = str(exc)
            return False
        self._server = server
        self.port = int(port)
        self.last_error = ""
        self._thread = threading.Thread(target=server.serve_forever, daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        server = self._server
        self._server = None
        self._thread = None
        if server is not None:
            try:
                server.shutdown()
                server.server_close()
            except Exception:
                pass

    # ------------------------------------------------------------------ 接收
    def _handle(self, address: str, *args: Any) -> None:
        # opacity 不是 bool selected，单独处理
        pct: int | None = None
        m_layer = _LAYER_OPACITY.match(address)
        m_clip = _CLIP_OPACITY.match(address)
        if m_layer or m_clip:
            try:
                raw = float(args[0]) if args else 0.0
                # Arena 推 0.0-1.0 浮点，转 0-100 整数
                pct = int(round(max(0.0, min(1.0, raw)) * 100))
            except (ValueError, IndexError):
                pass
        if m_layer and pct is not None:
            with self._lock:
                self.layer_opacities[int(m_layer.group(1))] = pct
        elif m_clip and pct is not None:
            with self._lock:
                self.clip_opacities[(int(m_clip.group(1)), int(m_clip.group(2)))] = pct
        else:
            value = args[0] if args else 0
            selected = bool(value)
            with self._lock:
                self._update_selection(address, selected)
        if self.on_message is not None:
            try:
                self.on_message(address, list(args))
            except Exception:
                pass

    def _update_selection(self, address: str, selected: bool) -> None:
        match = _CLIP_SELECTED.match(address)
        if match:
            pair = (int(match.group(1)), int(match.group(2)))
            if selected:
                self.clip = pair
            elif self.clip == pair:
                self.clip = None
            return
        match = _LAYER_SELECTED.match(address)
        if match:
            layer = int(match.group(1))
            if selected:
                self.layer = layer
            elif self.layer == layer:
                self.layer = None
            return
        match = _COLUMN_SELECTED.match(address)
        if match:
            column = int(match.group(1))
            if selected:
                self.column = column
            elif self.column == column:
                self.column = None
