"""用真实 Arena 复现"人手变速拖拽图层不透明度"的录制与回放保真度。

流程：本脚本监听 7001（与 app 相同）-> 向 Arena 发送变速 0->1 拖拽 -> Arena 回推
      -> core.record.CueRecorder 录制 -> core.cues.OpacityInterpolator 以 60Hz 回放。
"""
from __future__ import annotations

import math
import random
import sys
import threading
import time

sys.path.insert(0, r"E:\Traecode\timecode-player")

from pythonosc.udp_client import SimpleUDPClient

from core.cues import OpacityInterpolator
from core.osc_in import OscListener
from core.record import CueRecorder

ADDR = "/composition/layers/2/video/opacity"
DUR = 0.6          # 总拖拽时长
SEND_HZ = 90       # 模拟鼠标事件频率


def human_curve(u: float) -> float:
    """前 60% 路程在 0.15s 内完成（快速甩），后 40% 慢慢推（手抖微调）。"""
    fast_end = 0.15 / DUR
    if u <= fast_end:
        return 0.6 * (u / fast_end) ** 0.85
    tail = (u - fast_end) / (1.0 - fast_end)
    return 0.6 + 0.4 * tail


def main() -> int:
    rec = CueRecorder()
    t0_wall = time.monotonic()

    def on_msg(address: str, args: list) -> None:
        if rec.recording:
            rec.handle(address, args, round(time.monotonic() - t0_wall, 3))

    listener = OscListener()
    listener.on_message = on_msg
    if not listener.start(7001):
        print("监听 7001 失败:", listener.last_error)
        return 1
    time.sleep(0.3)

    client = SimpleUDPClient("127.0.0.1", 7000)
    rec.start()
    t_start = time.monotonic()
    n = int(DUR * SEND_HZ)
    for i in range(n + 1):
        u = i / n
        client.send_message(ADDR, [round(human_curve(u), 5)])
        time.sleep(1.0 / SEND_HZ + random.uniform(-0.001, 0.001))
    # 松手后保持 300ms，看 Arena 是否会补推末帧
    client.send_message(ADDR, [1.0])
    time.sleep(0.3)
    t_end = time.monotonic()
    cues = rec.stop()
    listener.stop()
    client.send_message(ADDR, [1.0])

    real_span = t_end - t_start
    print(f"\n真实拖拽时长 {real_span:.3f}s，录制得到 {len(cues)} 个 Cue")
    if not cues:
        print("没有录到任何 opacity（classify 未命中？）")
        return 2
    print(f"录制跨度 {cues[0].time:.3f}s -> {cues[-1].time:.3f}s "
          f"（{(cues[-1].time - cues[0].time):.3f}s）")
    print(f"首值 {cues[0].actions[0].args[0]}  末值 {cues[-1].actions[0].args[0]}")
    vals = [c.actions[0].args[0] for c in cues]
    print(f"值域 {min(vals):.4f} ~ {max(vals):.4f}")

    interp = OpacityInterpolator()
    interp.set_cues(cues)
    sent = []
    pos = 0.0
    end = cues[-1].time + 0.25
    while pos < end:
        for _a, v in interp.tick(pos):
            sent.append((round(pos, 3), round(v, 4)))
        pos += 1 / 60.0
    print(f"\n回放发送 {len(sent)} 帧，跨度 {sent[0][0]:.3f}s -> {sent[-1][0]:.3f}s")
    print(f"回放首值 {sent[0][1]}  末值 {sent[-1][1]}  max {max(v for _p, v in sent):.4f}")
    first_full = next((p for p, v in sent if v >= 0.999), None)
    print(f"首次到 1.0 的时刻: {first_full}")
    print("回放采样:", [f"{p}:{v}" for p, v in sent[::3]][:14])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
