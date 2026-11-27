"""SMPTE LTC（Linear Time Code）编码器。

波形生成被实现为「绝对时间 -> 采样值」的纯函数：给定播放位置即可直接算出
任意采样的电平，因此拖动进度条、跳转、暂停后继续播放都不会产生相位断裂。

LTC 使用双相标志码（Biphase Mark Code）：
  - 每个 bit 起始处必有一次电平翻转；
  - 值为 1 的 bit 在中间再翻转一次；
  - 每个视频帧由 80 个 bit 组成，其中第 64~79 位是同步字。
"""

from __future__ import annotations

from typing import Dict, Tuple

import numpy as np

BITS_PER_FRAME = 80

# SMPTE 12M 同步字（bit 64..79），二进制 0011 1111 1111 1101
SYNC_WORD = np.array(
    (0, 0, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 0, 1), dtype=np.int8
)

# 显示名称 -> (实际帧率, 标称帧率, 是否丢帧)
FRAME_RATES: Dict[str, Tuple[float, int, bool]] = {
    "24": (24.0, 24, False),
    "25": (25.0, 25, False),
    "29.97 DF": (30000.0 / 1001.0, 30, True),
    "30": (30.0, 30, False),
}


def normalize_frame_rate(name: str) -> str:
    """把各种写法的帧率名称收敛到 FRAME_RATES 的键。"""
    key = str(name).strip().upper().replace(" ", "")
    aliases = {
        "24": "24",
        "24P": "24",
        "25": "25",
        "25P": "25",
        "PAL": "25",
        "30": "30",
        "30P": "30",
        "29.97": "29.97 DF",
        "29.97DF": "29.97 DF",
        "29.97DROP": "29.97 DF",
        "DF": "29.97 DF",
    }
    if key in aliases:
        return aliases[key]
    return "25"


class LtcEncoder:
    """按绝对时间生成 LTC 音频波形。"""

    def __init__(
        self,
        fps_name: str = "25",
        sample_rate: int = 48000,
        amplitude: float = 0.25,
    ) -> None:
        fps_name = normalize_frame_rate(fps_name)
        self.fps_name = fps_name
        self.fps, self.nominal, self.drop = FRAME_RATES[fps_name]
        self.sample_rate = max(8000, int(sample_rate))
        self.amplitude = float(amplitude)
        # 累计 1 的个数的锚点，用于快速推导波形极性
        self._anchor_frame = 0
        self._anchor_ones = 0

    # ------------------------------------------------------------------ 工具
    def anchor(self, frame_no: int) -> None:
        """跳转到某个帧时重置极性锚点（跳转本身即信号不连续，极性无关紧要）。"""
        self._anchor_frame = max(0, int(frame_no))
        self._anchor_ones = 0

    def frame_bits(self, frames: np.ndarray) -> np.ndarray:
        """把帧序号数组转换为 (n, 80) 的 bit 矩阵。"""
        frames = np.asarray(frames, dtype=np.int64).reshape(-1)
        if frames.size == 0:
            return np.zeros((0, BITS_PER_FRAME), dtype=np.int8)

        if self.drop:
            ten_min = frames // 17982
            rest = frames % 17982
            adjust = 18 * ten_min + np.where(rest >= 2, 2 * ((rest - 2) // 1798), 0)
            numbered = frames + adjust
        else:
            numbered = frames

        nominal = self.nominal
        ff = numbered % nominal
        ss = (numbered // nominal) % 60
        mm = (numbered // (nominal * 60)) % 60
        hh = (numbered // (nominal * 3600)) % 24

        bits = np.zeros((frames.size, BITS_PER_FRAME), dtype=np.int8)

        def put(start: int, values: np.ndarray, width: int) -> None:
            for i in range(width):
                bits[:, start + i] = (values >> i) & 1

        put(0, ff % 10, 4)          # 帧个位
        put(8, ff // 10, 2)         # 帧十位
        put(16, ss % 10, 4)         # 秒个位
        put(24, ss // 10, 3)        # 秒十位
        put(32, mm % 10, 4)         # 分个位
        put(40, mm // 10, 3)        # 分十位
        put(48, hh % 10, 4)         # 时个位
        put(56, hh // 10, 2)        # 时十位
        bits[:, 27] = 0             # 双相标志校正位
        bits[:, 43] = 0             # 二进制组标志
        bits[:, 58] = 0             # GMT 标志
        bits[:, 64:80] = SYNC_WORD
        if self.drop:
            bits[:, 10] = 1
        return bits

    def frame_to_timecode(self, frame_no: int) -> Tuple[int, int, int, int]:
        """帧序号 -> (时, 分, 秒, 帧)。"""
        frame_no = int(frame_no)
        if self.drop:
            ten_min = frame_no // 17982
            rest = frame_no % 17982
            frame_no += 18 * ten_min
            if rest >= 2:
                frame_no += 2 * ((rest - 2) // 1798)
        nominal = self.nominal
        ff = frame_no % nominal
        ss = (frame_no // nominal) % 60
        mm = (frame_no // (nominal * 60)) % 60
        hh = (frame_no // (nominal * 3600)) % 24
        return hh, mm, ss, ff

    def format_timecode(self, seconds: float) -> str:
        """秒 -> HH:MM:SS:FF 字符串。"""
        seconds = max(0.0, float(seconds))
        frame_no = int(seconds * self.fps)
        hh, mm, ss, ff = self.frame_to_timecode(frame_no)
        sep = ";" if self.drop else ":"
        return f"{hh:02d}:{mm:02d}:{ss:02d}{sep}{ff:02d}"

    # ------------------------------------------------------------------ 渲染
    def _ones_before(self, frame_no: int) -> int:
        """第 frame_no 帧之前（不含）所有 bit 中 1 的个数。"""
        if frame_no < self._anchor_frame:
            # 向后跳转：对话框中的极性无所谓，直接以该帧为新锚点
            self._anchor_frame = frame_no
            self._anchor_ones = 0
        if frame_no > self._anchor_frame:
            chunk = np.arange(self._anchor_frame, frame_no, dtype=np.int64)
            self._anchor_ones += int(self.frame_bits(chunk).sum())
            self._anchor_frame = frame_no
        return self._anchor_ones

    def render(self, start_time: float, num_samples: int) -> np.ndarray:
        """生成 [start_time, start_time + num_samples/sr) 区间的 LTC 波形。"""
        n = int(num_samples)
        if n <= 0:
            return np.zeros(0, dtype=np.float32)

        sr = self.sample_rate
        t = float(start_time) + np.arange(n, dtype=np.float64) / sr
        frame_f = t * self.fps
        frames = np.floor(frame_f).astype(np.int64)
        local = frame_f - frames

        bit_f = local * BITS_PER_FRAME
        bit_idx = np.minimum(bit_f.astype(np.int64), BITS_PER_FRAME - 1)
        phase = bit_f - bit_idx

        f0 = int(frames[0])
        f1 = int(frames[-1])
        bits = self.frame_bits(np.arange(f0, f1 + 1))

        rel = frames - f0
        cum_ones = np.cumsum(bits, axis=1)               # 含当前位
        before_in_frame = np.zeros(n, dtype=np.int64)
        mask = bit_idx > 0
        before_in_frame[mask] = cum_ones[rel[mask], bit_idx[mask] - 1]

        frame_ones = bits.sum(axis=1)
        prefix = np.concatenate(([0], np.cumsum(frame_ones)[:-1]))
        ones_before = self._ones_before(f0) + prefix[rel] + before_in_frame

        glob_bit = frames * BITS_PER_FRAME + bit_idx
        mid = (bits[rel, bit_idx] == 1) & (phase >= 0.5)
        exponent = glob_bit + ones_before + mid.astype(np.int64)

        level = np.where(exponent % 2 == 0, 1.0, -1.0)
        return (level * self.amplitude).astype(np.float32)
