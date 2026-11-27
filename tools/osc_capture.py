"""抓取 Arena 推送到本机的原始 OSC 消息，用于分析录制密度与末帧完整性。

用法：.venv\\Scripts\\python.exe tools\\osc_capture.py --port 7001
输出：tools\\osc_capture_<时间戳>.jsonl，每行 {"t": 单调时钟, "addr": 地址, "args": 参数}
"""

from __future__ import annotations

import argparse
import json
import socket
import sys
import time


def parse_osc(data: bytes):
    from pythonosc.osc_message import OscMessage

    msg = OscMessage(data)
    return str(msg.address), list(msg.params)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=7001)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    out_path = args.out or time.strftime("tools/osc_capture_%Y%m%d_%H%M%S.jsonl")
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind((args.host, args.port))
    except Exception as exc:
        print(f"[capture] bind {args.host}:{args.port} failed: {exc}", flush=True)
        return 1

    print(f"[capture] listening udp {args.host}:{args.port} -> {out_path}", flush=True)
    print("[capture] 现在去 Arena 里拖一次不透明度，松手后停止监听。", flush=True)

    t_start = time.monotonic()
    count = 0
    with open(out_path, "w", encoding="utf-8") as fh:
        while True:
            try:
                data, addr = sock.recvfrom(65535)
            except KeyboardInterrupt:
                break
            except OSError:
                break
            now = time.monotonic() - t_start
            try:
                address, osc_args = parse_osc(data)
            except Exception:
                continue
            count += 1
            rec = {"t": round(now, 6), "addr": address, "args": osc_args}
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            fh.flush()
            if count <= 400:
                preview = ", ".join(f"{a:.4f}" if isinstance(a, float) else str(a) for a in osc_args)
                print(f"{now:8.3f}s  {address}  [{preview}]", flush=True)
            elif count == 401:
                print("... 消息很多，后续只写文件不再逐条打印", flush=True)
    sock.close()
    print(f"[capture] 结束：共 {count} 条 -> {out_path}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
