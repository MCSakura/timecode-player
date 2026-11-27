"""OSC 发送（用于控制 Resolume Arena）。"""

from __future__ import annotations

import threading
from typing import Any, Iterable, List

from pythonosc.udp_client import SimpleUDPClient


class OscSender:
    def __init__(self, host: str = "127.0.0.1", port: int = 7000) -> None:
        self._lock = threading.Lock()
        self._client: SimpleUDPClient | None = None
        self.host = host
        self.port = int(port)
        self.last_error = ""
        self.configure(host, port)

    def configure(self, host: str, port: int) -> None:
        with self._lock:
            self.host = host.strip() or "127.0.0.1"
            self.port = int(port)
            try:
                self._client = SimpleUDPClient(self.host, self.port)
                self.last_error = ""
            except Exception as exc:
                self._client = None
                self.last_error = str(exc)

    @staticmethod
    def _clean(args: Iterable[Any]) -> List[Any]:
        cleaned: List[Any] = []
        for value in args:
            if isinstance(value, bool):
                cleaned.append(int(value))
            else:
                cleaned.append(value)
        return cleaned

    def send(self, address: str, args: Iterable[Any] = ()) -> bool:
        if not address:
            return False
        with self._lock:
            client = self._client
        if client is None:
            return False
        try:
            client.send_message(address, self._clean(args))
            return True
        except Exception as exc:
            self.last_error = str(exc)
            return False

    def send_cue(self, actions) -> int:
        count = 0
        for action in actions:
            if self.send(action.address, action.args):
                count += 1
        return count
