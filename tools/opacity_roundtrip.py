"""端到端复现：向 Arena 发 60Hz 透明度斜坡 -> 抓包回推 -> 走 CueRecorder -> OpacityInterpolator。"""
import glob
import json
import os
import sys
import time

sys.path.insert(0, r"E:\Traecode\timecode-player")
from pythonosc.udp_client import SimpleUDPClient

from core.cues import OpacityInterpolator
from core.record import CueRecorder

CAP_GLOB = os.path.join(os.path.dirname(__file__), "osc_capture_*.jsonl")
cap = max(glob.glob(CAP_GLOB), key=os.path.getmtime)
print("capture:", cap)

ADDR = "/composition/layers/2/video/opacity"
client = SimpleUDPClient("127.0.0.1", 7000)

start_off = os.path.getsize(cap)
# 0 -> 1，0.4 秒，60Hz（模拟 "快速滑动"）
N = 24
for i in range(N + 1):
    v = i / N
    client.send_message(ADDR, [v])
    time.sleep(0.4 / N)
time.sleep(0.5)

with open(cap, "rb") as fh:
    fh.seek(start_off)
    chunk = fh.read().decode("utf-8", "replace")

rows = []
for line in chunk.splitlines():
    try:
        r = json.loads(line)
    except Exception:
        continue
    if r["addr"] == ADDR:
        rows.append(r)
print(f"回推帧数: {len(rows)}")
if rows:
    print(f"首帧 t={rows[0]['t']:.3f} v={rows[0]['args'][0]:.4f}")
    print(f"末帧 t={rows[-1]['t']:.3f} v={rows[-1]['args'][0]:.4f}")
    vals = [float(r["args"][0]) for r in rows]
    print(f"max={max(vals):.4f} min={min(vals):.4f}  去重后={len(set(round(v,4) for v in vals))}")

# 用抓包时间作为“播放头位置”喂给真正的录制器
rec = CueRecorder()
rec.start()
t0 = rows[0]["t"] if rows else 0.0
for r in rows:
    rec.handle(ADDR, list(r["args"]), round(r["t"] - t0, 3))
cues = rec.stop()
print(f"录制器收录 Cue: {len(cues)}")
if cues:
    print(f"  起点 t={cues[0].time:.3f} v={cues[0].actions[0].args[0]:.4f}")
    print(f"  终点 t={cues[-1].time:.3f} v={cues[-1].actions[0].args[0]:.4f}")

interp = OpacityInterpolator()
interp.set_cues(cues)
sent, pos = [], 0.0
while pos < (cues[-1].time + 0.2 if cues else 1.0):
    for _a, v in interp.tick(pos):
        sent.append((round(pos, 3), round(v, 4)))
    pos += 1 / 60.0
if sent:
    print(f"回放帧数: {len(sent)}  首={sent[0]}  末={sent[-1]}  max={max(v for _p, v in sent):.4f}")
