"""音频播放引擎与 LTC 输出。"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import threading
import time
from typing import List, Optional, Tuple

import numpy as np
import sounddevice as sd

from .ltc import LtcEncoder

PEAK_BINS = 32000
BAND_BINS = 6000


# --------------------------------------------------------------------- 设备
def list_output_devices() -> List[Tuple[int, str]]:
    """返回 [(设备索引, 显示名称)]，只包含有输出通道的设备。"""
    result: List[Tuple[int, str]] = []
    try:
        hostapis = sd.query_hostapis()
        for idx, dev in enumerate(sd.query_devices()):
            if dev["max_output_channels"] <= 0:
                continue
            api = hostapis[dev["hostapi"]]["name"]
            result.append((idx, f"{dev['name']}  [{api}]"))
    except Exception:
        pass
    return result


def default_output_device() -> Optional[int]:
    try:
        return int(sd.default.device[1])
    except Exception:
        return None


def describe_audio_error(exc: Optional[BaseException]) -> str:
    """把 PortAudio 底层错误翻译成可读的中文原因与处理建议。"""
    if exc is None:
        return "未知错误"
    text = str(exc)
    advice = ""
    if "-9985" in text or "Device unavailable" in text:
        advice = (
            "设备不可用：通常是被其它程序以独占模式占用（如 Arena、ASIO 驱动、"
            "其它音频软件），或设备已断开/被禁用，或刚插拔后设备序号变了。"
            "请先关闭占用它的程序；再到输出设备下拉里重新选一次该设备（可刷新序号）。"
        )
    elif "-9997" in text or "Invalid sample rate" in text:
        advice = "该设备不支持当前采样率，请改用设备默认采样率（多数为 48000 Hz）。"
    elif "-9998" in text or "Invalid number of channels" in text:
        advice = "该设备不支持当前声道数，请改用双声道设备。"
    elif "-9999" in text:
        advice = "设备驱动拒绝了打开请求，请换用 MME / DirectSound 的同名设备再试。"
    return f"{text}\n{advice}" if advice else text


# --------------------------------------------------------------------- 解码
def decode_audio(path: str) -> Tuple[np.ndarray, int]:
    """解码音频为 (frames, channels) 的 float32 数组。"""
    import soundfile as sf

    try:
        data, sr = sf.read(path, dtype="float32", always_2d=True)
        if data.size:
            return data.astype(np.float32, copy=False), int(sr)
        raise RuntimeError("音频文件为空")
    except Exception as sf_error:
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise RuntimeError(
                f"无法解码该文件（{sf_error}）。\n"
                "该格式需要 ffmpeg 支持，请安装 ffmpeg 并加入 PATH。"
            ) from sf_error
        tmp_dir = tempfile.mkdtemp(prefix="tcp_")
        wav_path = os.path.join(tmp_dir, "decoded.wav")
        try:
            subprocess.run(
                [
                    ffmpeg, "-y", "-loglevel", "error", "-i", path,
                    "-vn", "-acodec", "pcm_f32le", wav_path,
                ],
                check=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            data, sr = sf.read(wav_path, dtype="float32", always_2d=True)
            return data.astype(np.float32, copy=False), int(sr)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)


def compute_peaks(data: np.ndarray, bins: int = PEAK_BINS) -> Tuple[np.ndarray, np.ndarray]:
    """计算波形缩略图的每列最小值 / 最大值。"""
    if data.size == 0:
        return np.zeros(0, np.float32), np.zeros(0, np.float32)
    mono = data.mean(axis=1) if data.ndim > 1 else data
    n = mono.size
    bins = max(1, min(bins, n))
    step = max(1, n // bins)
    usable = step * (n // step)
    block = mono[:usable].reshape(-1, step)
    return block.min(axis=1).astype(np.float32), block.max(axis=1).astype(np.float32)


# 频段划分（Hz）：低频（鼓/贝斯）、中频（人声/旋律）、高频（镲片/空气感）
BAND_LOW_HZ = 160.0
BAND_MID_HZ = 1800.0


def compute_bands(
    data: np.ndarray, sample_rate: int, bins: int = BAND_BINS
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """按列计算低 / 中 / 高频能量包络，各自归一化到 0-1，用于 DJ 风格的彩色波形。"""
    empty = np.zeros(0, np.float32)
    if data.size == 0 or sample_rate <= 0:
        return empty, empty.copy(), empty.copy()

    mono = data.mean(axis=1) if data.ndim > 1 else data.astype(np.float32)
    n = mono.size
    bins = max(1, min(bins, n))
    step = max(64, n // bins)
    count = n // step
    if count <= 0:
        return empty, empty.copy(), empty.copy()

    frames = mono[: count * step].reshape(count, step)
    window = np.hanning(step).astype(np.float32)
    freqs = np.fft.rfftfreq(step, 1.0 / sample_rate)
    low_mask = freqs < BAND_LOW_HZ
    mid_mask = (freqs >= BAND_LOW_HZ) & (freqs < BAND_MID_HZ)
    high_mask = freqs >= BAND_MID_HZ

    low = np.empty(count, np.float32)
    mid = np.empty(count, np.float32)
    high = np.empty(count, np.float32)
    # 分块做 FFT，避免一次性申请过大的频谱数组
    chunk = 256
    for start in range(0, count, chunk):
        end = min(count, start + chunk)
        seg = frames[start:end] * window
        power = np.abs(np.fft.rfft(seg, axis=1)).astype(np.float32)
        low[start:end] = np.sqrt(np.square(power[:, low_mask]).sum(axis=1))
        mid[start:end] = np.sqrt(np.square(power[:, mid_mask]).sum(axis=1))
        high[start:end] = np.sqrt(np.square(power[:, high_mask]).sum(axis=1))

    def _normalize(values: np.ndarray) -> np.ndarray:
        ref = float(np.percentile(values, 98)) if values.size else 0.0
        if ref <= 1e-9:
            return np.zeros_like(values)
        return np.clip(values / ref, 0.0, 1.0).astype(np.float32)

    return _normalize(low), _normalize(mid), _normalize(high)


def _resample_linear(data: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    if src_rate == dst_rate or data.size == 0:
        return data
    n_out = int(round(data.shape[0] * dst_rate / src_rate))
    x_old = np.linspace(0.0, 1.0, data.shape[0], endpoint=False)
    x_new = np.linspace(0.0, 1.0, n_out, endpoint=False)
    out = np.empty((n_out, data.shape[1]), dtype=np.float32)
    for ch in range(data.shape[1]):
        out[:, ch] = np.interp(x_new, x_old, data[:, ch]).astype(np.float32)
    return out


# --------------------------------------------------------------------- 播放
class SongPlayer:
    """歌曲播放：基于 PortAudio 回调，按采样计数跟踪播放位置。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._data = np.zeros((0, 2), dtype=np.float32)
        self._play_sr = 48000
        self._source_sr = 48000
        self._pos = 0
        self._playing = False
        self._stream: Optional[sd.OutputStream] = None
        self._device: Optional[int] = None
        self._gain = 1.0
        self._latency = 0.0
        self.last_notice = ""
        self.path: Optional[str] = None
        self.duration = 0.0
        self.finished_flag = False
        self.peaks_min = np.zeros(0, np.float32)
        self.peaks_max = np.zeros(0, np.float32)
        self.bands_low = np.zeros(0, np.float32)
        self.bands_mid = np.zeros(0, np.float32)
        self.bands_high = np.zeros(0, np.float32)

    # ------------------------------------------------------------------ 载入
    def load(self, path: str) -> None:
        data, sr = decode_audio(path)
        mono = data.mean(axis=1) if data.ndim > 1 else data
        peak = float(np.max(np.abs(mono))) if mono.size else 0.0
        if peak > 0:
            data = data / max(1.0, peak / 0.98)
        if data.shape[1] == 1:
            data = np.repeat(data, 2, axis=1)
        elif data.shape[1] > 2:
            data = data[:, :2]

        with self._lock:
            self.close()
            self.path = path
            self._data = np.ascontiguousarray(data, dtype=np.float32)
            self._source_sr = int(sr)
            self._play_sr = int(sr)
            self.duration = float(self._data.shape[0]) / float(sr)
            self._pos = 0
            self.peaks_min, self.peaks_max = compute_peaks(self._data)
            self.bands_low, self.bands_mid, self.bands_high = compute_bands(
                self._data, self._source_sr
            )

    @property
    def sample_rate(self) -> int:
        return self._play_sr

    # ------------------------------------------------------------------ 设备
    def set_device(self, device: Optional[int]) -> None:
        with self._lock:
            if device == self._device:
                return
            self.close()
            self._device = device

    def _open_stream(self) -> None:
        if self._data.size == 0:
            raise RuntimeError("尚未加载歌曲")
        self.last_notice = ""
        last_error: Optional[Exception] = None
        # 用户明确指定设备时只尝试该设备；使用"系统默认输出"时，
        # 默认设备不可用（被独占 / 已断开）会自动寻找其它可用设备，保证能出声。
        candidates: List[Optional[int]] = [self._device]
        if self._device is None:
            for idx, label in list_output_devices():
                if "WDM-KS" in label:
                    continue  # WDM-KS 不支持阻塞式回调，直接跳过
                candidates.append(idx)
        seen = set()
        resample_cache = {}
        for device in candidates:
            if device in seen:
                continue
            seen.add(device)
            try:
                self._open_stream_on(device, resample_cache)
            except Exception as exc:
                last_error = exc
                continue
            if device != self._device:
                names = dict(list_output_devices())
                self.last_notice = (
                    f"默认输出设备不可用，已自动切换到：{names.get(device, '可用设备')}"
                )
            return
        raise RuntimeError(describe_audio_error(last_error))

    def _open_stream_on(self, device: Optional[int], resample_cache: dict) -> None:
        attempts: List[int] = [int(self._source_sr)]
        try:
            if device is not None:
                info = sd.query_devices(device)
                default_sr = int(info.get("default_samplerate") or 48000)
            else:
                default_sr = int(sd.query_devices(kind="output")["default_samplerate"])
            if default_sr not in attempts:
                attempts.append(default_sr)
        except Exception:
            pass

        # 打开前的播放位置（秒）：重开设备时按新采样率还原，
        # 保证暂停后再点播放是「从当前位置继续」，而不是从头开始。
        resume_seconds = self._pos / float(self._play_sr) if self._play_sr else 0.0

        last_error: Optional[Exception] = None
        for rate in attempts:
            stream: Optional[sd.OutputStream] = None
            try:
                if rate != self._source_sr:
                    if rate not in resample_cache:
                        resample_cache[rate] = _resample_linear(self._data, self._source_sr, rate)
                    data = resample_cache[rate]
                else:
                    data = self._data
                stream = sd.OutputStream(
                    samplerate=rate,
                    channels=2,
                    device=device,
                    dtype="float32",
                    blocksize=0,
                    callback=self._callback,
                )
                stream.start()
            except Exception as exc:  # 尝试下一个采样率
                last_error = exc
                # OutputStream 建好但 start 失败时，必须把它关掉，
                # 否则它会继续占着设备，导致之后同一设备一直报 -9985「设备不可用」。
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass
                continue
            # 先更新状态再让回调出声，避免回调读到旧的采样率/数据
            self._data = np.ascontiguousarray(data)
            self._play_sr = rate
            # 保留打开前的位置（按新采样率换算），实现从当前位置继续播放
            self._pos = min(int(round(resume_seconds * rate)), self._data.shape[0])
            self._stream = stream
            try:
                lat = stream.latency
                self._latency = max(lat) if isinstance(lat, tuple) else float(lat)
            except Exception:
                self._latency = 0.0
            return
        raise RuntimeError(describe_audio_error(last_error))

    def close(self) -> None:
        self._playing = False
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None

    # ------------------------------------------------------------------ 回调
    def _callback(self, outdata, frames, time_info, status) -> None:
        try:
            with self._lock:
                playing = self._playing
                pos = self._pos
                data = self._data
                gain = self._gain
            outdata.fill(0)
            if not playing or data.size == 0:
                return
            end = min(pos + frames, data.shape[0])
            count = end - pos
            if count > 0:
                np.multiply(data[pos:end], gain, out=outdata[:count])
            with self._lock:
                if self._playing:
                    self._pos = end
                    if end >= data.shape[0]:
                        self._playing = False
                        self.finished_flag = True
        except Exception:
            outdata.fill(0)

    # ------------------------------------------------------------------ 传输
    def play(self) -> None:
        with self._lock:
            if self._data.size == 0:
                return
            if self._stream is None:
                self._open_stream()
            if self._pos >= self._data.shape[0]:
                self._pos = 0
            self._playing = True

    def pause(self) -> None:
        with self._lock:
            self._playing = False
        # 暂停即释放输出设备（避免长期占用虚拟声卡），再次播放会自动重开
        self.close()

    def stop(self) -> None:
        with self._lock:
            self._playing = False
            self._pos = 0
        self.close()

    def seek(self, seconds: float) -> None:
        with self._lock:
            if self._data.size == 0:
                return
            pos = int(max(0.0, min(seconds, self.duration)) * self._play_sr)
            self._pos = min(pos, self._data.shape[0])
            self.finished_flag = False

    @property
    def is_playing(self) -> bool:
        with self._lock:
            return self._playing

    @property
    def position(self) -> float:
        with self._lock:
            pos = self._pos
            playing = self._playing
        pos = pos / float(self._play_sr)
        if playing:
            pos -= self._latency
        return max(0.0, min(pos, self.duration if self.duration else pos))

    def set_gain(self, gain: float) -> None:
        with self._lock:
            self._gain = float(max(0.0, min(2.0, gain)))


# --------------------------------------------------------------------- LTC
class LtcOutput:
    """独立设备的 LTC 时间码输出流。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._stream: Optional[sd.OutputStream] = None
        self._encoder: Optional[LtcEncoder] = None
        self._device: Optional[int] = None
        self._sample_rate = 48000
        self._channel = 0
        self._channels = 2
        self._amplitude = 0.25
        self._fps = "25"
        self._start_time = 0.0
        self._frames_done = 0
        self._playing = False
        self.enabled = False
        self.last_error = ""

    # ------------------------------------------------------------------ 配置
    def configure(
        self,
        enabled: bool,
        device: Optional[int],
        sample_rate: int = 48000,
        channel: int = 0,
        amplitude: float = 0.25,
        fps: str = "25",
    ) -> None:
        self.close()
        with self._lock:
            self.enabled = bool(enabled)
            self._device = device
            self._sample_rate = int(sample_rate)
            self._channel = max(0, int(channel))
            self._amplitude = float(amplitude)
            self._fps = fps
            self._encoder = LtcEncoder(fps, self._sample_rate, self._amplitude)
        if enabled:
            # 只做一次“可打开性”校验后立即释放：空闲时不长期占用虚拟声卡，
            # 否则 CABLE In 等虚拟设备会被本程序一直占住，其它软件打不开。
            self._open()
            if self._stream is not None:
                self.close()

    def set_fps(self, fps: str) -> None:
        with self._lock:
            self._fps = fps
            if self._encoder is not None:
                self._encoder = LtcEncoder(fps, self._sample_rate, self._amplitude)

    def set_amplitude(self, amplitude: float) -> None:
        with self._lock:
            self._amplitude = float(amplitude)
            if self._encoder is not None:
                self._encoder.amplitude = float(amplitude)

    def _open(self) -> None:
        """打开 LTC 输出流；采样率 / 声道不支持时自动降级，避免设备差异导致无声。"""
        max_out = 2
        default_sr: Optional[int] = None
        try:
            if self._device is not None:
                info = sd.query_devices(self._device)
            else:
                info = sd.query_devices(kind="output")
            max_out = max(1, int(info["max_output_channels"]))
            default_sr = int(info.get("default_samplerate") or 0) or None
        except Exception:
            pass

        channel_options: List[int] = []
        for ch in (max(1, min(max_out, self._channel + 1)), min(2, max_out)):
            if ch not in channel_options:
                channel_options.append(ch)
        rate_options: List[int] = []
        for rate in (self._sample_rate, default_sr):
            if rate and rate not in rate_options:
                rate_options.append(int(rate))

        last_error: Optional[Exception] = None
        # 虚拟声卡刚被上一条流释放时，端口可能瞬时不可用（-9985）。
        # 这里整体重试几次，让这种「刚关又开」的瞬时占用自愈，而不是直接报打开失败。
        for attempt in range(3):
            for channels in channel_options:
                for rate in rate_options:
                    stream: Optional[sd.OutputStream] = None
                    try:
                        stream = sd.OutputStream(
                            samplerate=rate,
                            channels=channels,
                            device=self._device,
                            dtype="float32",
                            blocksize=0,
                            callback=self._callback,
                        )
                        stream.start()
                    except Exception as exc:
                        last_error = exc
                        # 建好却没启动成功的流要主动关闭，否则会一直占住设备
                        if stream is not None:
                            try:
                                stream.close()
                            except Exception:
                                pass
                        continue
                    with self._lock:
                        self._channels = channels
                        if rate != self._sample_rate:
                            # 采样率被降级后必须重建编码器，否则时间码速率错误
                            self._sample_rate = rate
                            self._encoder = LtcEncoder(self._fps, rate, self._amplitude)
                        self._stream = stream
                    self.last_error = ""
                    return
            if attempt < 2:
                time.sleep(0.08)
        self._stream = None
        self.last_error = describe_audio_error(last_error)

    def close(self) -> None:
        self._playing = False
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None

    # ------------------------------------------------------------------ 回调
    def _callback(self, outdata, frames, time_info, status) -> None:
        try:
            with self._lock:
                playing = self._playing
                encoder = self._encoder
                channel = min(self._channel, outdata.shape[1] - 1)
                start = self._start_time + self._frames_done / float(self._sample_rate)
            outdata.fill(0)
            if not playing or encoder is None:
                return
            signal = encoder.render(start, frames)
            outdata[:, channel] = signal
            with self._lock:
                if self._playing:
                    self._frames_done += frames
        except Exception:
            outdata.fill(0)

    # ------------------------------------------------------------------ 传输
    def start(self, position_seconds: float) -> bool:
        """开始输出时间码；设备按需打开（空闲时释放，避免虚拟声卡被长期占用）。"""
        if self._stream is None:
            if not self.enabled:
                return False
            self._open()
            if self._stream is None:
                return False
        with self._lock:
            self._start_time = max(0.0, float(position_seconds))
            self._frames_done = 0
            if self._encoder is not None:
                self._encoder.anchor(int(self._start_time * self._encoder.fps))
            self._playing = True
        return True

    def seek(self, position_seconds: float) -> None:
        self.start(position_seconds)

    def pause(self) -> None:
        with self._lock:
            self._playing = False
        # 暂停即释放设备，让其它软件可以使用虚拟声卡
        self.close()

    def stop(self) -> None:
        with self._lock:
            self._playing = False
            self._start_time = 0.0
            self._frames_done = 0
        self.close()

    @property
    def is_active(self) -> bool:
        return self._stream is not None
