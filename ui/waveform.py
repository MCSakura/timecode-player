"""波形时间轴控件：DJ 风格的频谱彩色波形，支持缩放 / 平移、Cue 标记与播放头。"""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QWidget

from . import theme

RULER_H = 22
PAD = 12
MIN_VISIBLE_SECONDS = 0.2

# 频谱分段配色（DJ 风格高饱和）：低频（鼓 / 贝斯）品红 → 中频（人声 / 旋律）亮绿 → 高频（镲片 / 空气感）蓝
BAND_COLORS = (
    (232, 58, 158),
    (28, 206, 114),
    (58, 156, 226),
)


class WaveformWidget(QWidget):
    seekRequested = Signal(float)
    cueEditRequested = Signal(str)
    cueAddRequested = Signal(float)
    cueMoved = Signal(str, float)
    cueMoveFinished = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._peaks_min = np.zeros(0, np.float32)
        self._peaks_max = np.zeros(0, np.float32)
        self._band_low = np.zeros(0, np.float32)
        self._band_mid = np.zeros(0, np.float32)
        self._band_high = np.zeros(0, np.float32)
        self._duration = 0.0
        self._position = 0.0
        self._cues = []
        self._hover_x = -1.0
        self._wave_pixmap: QPixmap | None = None
        self._wave_key = None

        # 视图窗口：可见起点与可见时长（0 表示全览）
        self._view_start = 0.0
        self._view_span = 0.0

        # 交互状态
        self._panning = False
        self._seek_drag = False
        self._moved = False
        self._press_x = 0.0
        self._pan_origin_start = 0.0
        self._drag_cue = None

        self.setMinimumHeight(180)
        self.setMouseTracking(True)
        self.setToolTip("滚轮缩放 · 拖动 Cue 标记移动时间点 · 按住左键拖动平移 · 双击标尺还原视图")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    # ------------------------------------------------------------------ 数据
    def set_audio(
        self,
        peaks_min: np.ndarray,
        peaks_max: np.ndarray,
        duration: float,
        band_low: np.ndarray | None = None,
        band_mid: np.ndarray | None = None,
        band_high: np.ndarray | None = None,
    ) -> None:
        self._peaks_min = peaks_min
        self._peaks_max = peaks_max
        self._band_low = band_low if band_low is not None else np.zeros(0, np.float32)
        self._band_mid = band_mid if band_mid is not None else np.zeros(0, np.float32)
        self._band_high = band_high if band_high is not None else np.zeros(0, np.float32)
        self._duration = float(duration)
        self.reset_view()

    def set_cues(self, cues) -> None:
        self._cues = list(cues)
        self.update()

    def set_position(self, position: float) -> None:
        position = float(position)
        if position == self._position:
            return  # 位置没变不重绘，避免空转
        self._position = position
        self.update()

    # ------------------------------------------------------------------ 视图
    def _view_range(self) -> tuple[float, float]:
        """返回当前可见窗口的 (起点秒, 时长秒)。"""
        if self._duration <= 0:
            return 0.0, 0.0
        span = self._view_span if self._view_span > 0 else self._duration
        span = min(max(span, min(MIN_VISIBLE_SECONDS, self._duration)), self._duration)
        start = min(max(0.0, self._view_start), max(0.0, self._duration - span))
        return start, span

    def reset_view(self) -> None:
        self._view_start = 0.0
        self._view_span = 0.0
        self._wave_pixmap = None
        self.update()

    @property
    def zoom(self) -> float:
        start, span = self._view_range()
        return self._duration / span if span > 0 else 1.0

    def _max_zoom(self) -> float:
        width = max(1, int(self._plot_rect().width()))
        bins = max(1, int(self._peaks_max.size))
        return max(4.0, bins / width)

    def _set_view(self, start: float, span: float) -> None:
        if self._duration <= 0:
            return
        span = max(min(span, self._duration), min(MIN_VISIBLE_SECONDS, self._duration))
        span = max(span, self._duration / self._max_zoom())
        start = max(0.0, min(start, self._duration - span))
        changed = abs(start - self._view_start) > 1e-9 or abs(span - self._view_span) > 1e-9
        self._view_start = start
        self._view_span = span if span < self._duration - 1e-9 else 0.0
        if self._view_span == 0.0:
            self._view_start = 0.0
        if changed:
            self._wave_pixmap = None
            self.update()

    def _zoom_at(self, anchor_x: float, factor: float) -> None:
        rect = self._plot_rect()
        if rect.width() <= 0 or self._duration <= 0:
            return
        anchor_x = max(rect.left(), min(rect.right(), anchor_x))
        anchor_time = self._x_to_time(anchor_x)
        start, span = self._view_range()
        new_span = max(
            self._duration / self._max_zoom(),
            min(self._duration, span * factor),
        )
        if abs(new_span - span) < 1e-9:
            return
        ratio = (anchor_x - rect.left()) / rect.width()
        self._set_view(anchor_time - ratio * new_span, new_span)

    # ------------------------------------------------------------------ 坐标
    def _plot_rect(self) -> QRectF:
        return QRectF(PAD, RULER_H, max(1.0, self.width() - 2 * PAD), max(1.0, self.height() - RULER_H - PAD))

    def _time_to_x(self, seconds: float) -> float:
        rect = self._plot_rect()
        start, span = self._view_range()
        if span <= 0:
            return rect.left()
        return rect.left() + (seconds - start) / span * rect.width()

    def _x_to_time(self, x: float) -> float:
        rect = self._plot_rect()
        start, span = self._view_range()
        if rect.width() <= 0 or span <= 0:
            return 0.0
        ratio = (x - rect.left()) / rect.width()
        return max(0.0, min(self._duration, start + ratio * span))

    def _cue_at_x(self, x: float, tolerance: float = 6.0):
        """返回 x 位置附近（像素容差内）的 Cue，未命中返回 None。"""
        if not self._cues or self._duration <= 0:
            return None
        best = None
        best_dist = tolerance
        for cue in self._cues:
            dist = abs(self._time_to_x(cue.time) - x)
            if dist <= best_dist:
                best = cue
                best_dist = dist
        return best

    # ------------------------------------------------------------------ 绘制
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = self._plot_rect()

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#07080c"))
        painter.drawRoundedRect(QRectF(0, 0, self.width(), self.height()), 8, 8)

        self._draw_ruler(painter)
        self._draw_waveform(painter, rect)
        self._draw_cues(painter, rect)
        self._draw_playhead(painter, rect)
        self._draw_view_hint(painter, rect)

        if self._hover_x >= 0 and not self._panning:
            painter.setPen(QPen(QColor(255, 255, 255, 40), 1))
            painter.drawLine(QPointF(self._hover_x, RULER_H), QPointF(self._hover_x, self.height() - PAD))

        if self._duration <= 0:
            painter.setPen(QColor(theme.MUTED))
            font = QFont(self.font())
            font.setPointSize(11)
            painter.setFont(font)
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "尚未加载歌曲 · 点击「打开歌曲」或把音频文件拖进窗口")
        painter.end()

    def _draw_ruler(self, painter: QPainter) -> None:
        if self._duration <= 0:
            return
        rect = self._plot_rect()
        painter.setPen(QPen(QColor(255, 255, 255, 22), 1))
        painter.drawLine(QPointF(rect.left(), RULER_H - 0.5), QPointF(rect.right(), RULER_H - 0.5))

        start, span = self._view_range()
        target = max(0.05, span / max(1.0, rect.width() / 110.0))
        step = 0.1
        for candidate in (0.05, 0.1, 0.2, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600):
            step = float(candidate)
            if target <= candidate:
                break

        font = QFont(self.font())
        font.setPointSize(8)
        painter.setFont(font)
        value = round((start // step) * step, 6)
        end = start + span
        while value <= end + 1e-6:
            x = self._time_to_x(value)
            if x >= rect.left() - 1:
                painter.setPen(QPen(QColor(255, 255, 255, 34), 1))
                painter.drawLine(QPointF(x, RULER_H - 6), QPointF(x, RULER_H))
                painter.setPen(QColor(theme.MUTED))
                painter.drawText(QPointF(x + 4, RULER_H - 8), _fmt_time(value, step))
            value = round(value + step, 6)

    def _draw_waveform(self, painter: QPainter, rect: QRectF) -> None:
        if self._duration <= 0 or self._peaks_max.size == 0:
            return
        start, span = self._view_range()
        key = (
            int(rect.width()),
            int(rect.height()),
            int(self._peaks_max.size),
            round(start, 4),
            round(span, 4),
            round(float(self.devicePixelRatioF()), 2),
        )
        if self._wave_pixmap is None or self._wave_key != key:
            self._wave_pixmap = self._render_wave(rect)
            self._wave_key = key

        painter.drawPixmap(int(rect.left()), int(rect.top()), self._wave_pixmap)

        mid_y = rect.center().y()
        painter.setPen(QPen(QColor(255, 255, 255, 30), 1))
        painter.drawLine(QPointF(rect.left(), mid_y), QPointF(rect.right(), mid_y))

    def _render_wave(self, rect: QRectF) -> QPixmap:
        """把当前视图内的彩色波形渲染到 QPixmap：从中心向外依次叠低频、中频、高频段。"""
        dpr = self.devicePixelRatioF()
        width = max(1, int(round(rect.width())))
        height = max(1, int(round(rect.height())))
        pixmap = QPixmap(int(round(width * dpr)), int(round(height * dpr)))
        pixmap.setDevicePixelRatio(dpr)
        pixmap.fill(Qt.GlobalColor.transparent)

        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)

        mid_y = height // 2
        half = height / 2.0 - 3.0
        peak_min = self._peaks_min
        peak_max = self._peaks_max
        total = peak_max.size
        duration = self._duration
        if total == 0 or duration <= 0:
            painter.end()
            return pixmap

        start, span = self._view_range()
        band_total = int(self._band_low.size)
        has_bands = (
            band_total > 0 and self._band_mid.size > 0 and self._band_high.size > 0
        )

        for x in range(width):
            t = start + (x + 0.5) / width * span
            idx = min(total - 1, max(0, int(t / duration * total)))
            amp = max(abs(float(peak_min[idx])), abs(float(peak_max[idx])))
            if amp <= 0.002:
                continue

            if has_bands:
                b = min(band_total - 1, max(0, int(t / duration * band_total)))
                weights = np.array(
                    [self._band_low[b], self._band_mid[b], self._band_high[b]], dtype=np.float64
                )
                weights = np.maximum(weights, 0.0)
                if weights.sum() <= 1e-6:
                    weights = np.array([1.0, 0.0, 0.0])
                else:
                    # 各频段独立增强；总高超过振幅时才等比压缩，弱频段也能保留
                    weights = np.power(weights, 0.7)
                    total_weight = float(weights.sum())
                    if total_weight > 1.0:
                        weights = weights / total_weight
            else:
                weights = np.array([1.0, 0.0, 0.0])

            # 振幅越大越亮，弱信号稍暗；等比缩放保持高饱和，避免泛白
            level = 0.72 + 0.28 * min(1.0, float(amp) ** 0.5)
            up = float(mid_y)
            down = float(mid_y)
            for segment, weight in zip(BAND_COLORS, weights):
                seg = float(weight) * amp * half
                if seg < 0.6:
                    continue
                color = QColor(
                    min(255, int(segment[0] * level)),
                    min(255, int(segment[1] * level)),
                    min(255, int(segment[2] * level)),
                )
                painter.setPen(QPen(color, 1))
                painter.drawLine(x, int(round(up)), x, int(round(up - seg)))
                painter.drawLine(x, int(round(down)), x, int(round(down + seg)))
                up -= seg
                down += seg

        painter.end()
        return pixmap

    def _draw_view_hint(self, painter: QPainter, rect: QRectF) -> None:
        """缩放状态下在底部显示总览条，右上角显示倍率。"""
        start, span = self._view_range()
        if span <= 0 or self._duration <= 0:
            return
        zoom = self._duration / span
        if zoom <= 1.01:
            return

        bar_h = 3.0
        bar_y = rect.bottom() - bar_h
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, 26))
        painter.drawRoundedRect(QRectF(rect.left(), bar_y, rect.width(), bar_h), 1.5, 1.5)
        painter.setBrush(QColor(theme.ACCENT))
        painter.drawRoundedRect(
            QRectF(
                rect.left() + start / self._duration * rect.width(),
                bar_y,
                max(6.0, span / self._duration * rect.width()),
                bar_h,
            ),
            1.5,
            1.5,
        )

        text = f"×{zoom:.1f}"
        font = QFont(self.font())
        font.setPointSize(8)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        box = QRectF(
            rect.right() - metrics.horizontalAdvance(text) - 14,
            rect.top() + 4,
            metrics.horizontalAdvance(text) + 10,
            16,
        )
        painter.setBrush(QColor(15, 17, 21, 205))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(box, 4, 4)
        painter.setPen(QColor(theme.ACCENT))
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)

    def _draw_cues(self, painter: QPainter, rect: QRectF) -> None:
        start, span = self._view_range()
        font = QFont(self.font())
        font.setPointSize(8)
        painter.setFont(font)
        last_x = -1e9
        for cue in self._cues:
            if cue.time < start - 1e-6 or cue.time > start + span + 1e-6:
                continue
            # 透明度关键帧可能成百上千个：只画细标记，不画标签/三角，
            # 否则每帧几百次文本绘制会把 UI 线程拖慢，回放反而变卡。
            address = cue.actions[0].address if cue.actions else ""
            is_opacity = address.endswith("/opacity")
            dragging = cue is self._drag_cue
            x = self._time_to_x(cue.time)
            if is_opacity and not dragging:
                if x - last_x < 2.0:
                    continue
                last_x = x
                painter.setPen(QPen(QColor(255, 180, 84, 70), 1.0))
                painter.drawLine(QPointF(x, rect.bottom() - 16), QPointF(x, rect.bottom() - 2))
                continue
            color = QColor(theme.WARN) if cue.enabled else QColor(120, 120, 120)
            if dragging:
                painter.setPen(QPen(QColor(color.red(), color.green(), color.blue(), 255), 2.4))
            else:
                painter.setPen(QPen(QColor(color.red(), color.green(), color.blue(), 190), 1.4))
            painter.drawLine(QPointF(x, RULER_H + 6), QPointF(x, rect.bottom() - 2))

            triangle = QPolygonF([
                QPointF(x - 5, RULER_H + 6),
                QPointF(x + 5, RULER_H + 6),
                QPointF(x, RULER_H + 14),
            ])
            painter.setBrush(color)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawPolygon(triangle)

            label = cue.name or "cue"
            painter.setPen(color)
            painter.drawText(QPointF(x + 7, RULER_H + 20), label[:14])

            if dragging:
                # 拖动时在底部显示精确时间，便于对点
                stamp = _fmt_time(cue.time, 0.01)
                metrics = painter.fontMetrics()
                box = QRectF(
                    x - metrics.horizontalAdvance(stamp) / 2 - 6,
                    rect.bottom() - 22,
                    metrics.horizontalAdvance(stamp) + 12,
                    16,
                )
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(15, 17, 21, 220))
                painter.drawRoundedRect(box, 4, 4)
                painter.setPen(color)
                painter.drawText(box, Qt.AlignmentFlag.AlignCenter, stamp)

    def _draw_playhead(self, painter: QPainter, rect: QRectF) -> None:
        if self._duration <= 0:
            return
        start, span = self._view_range()
        if span <= 0 or self._position < start - 1e-6 or self._position > start + span + 1e-6:
            return
        x = self._time_to_x(self._position)
        painter.setPen(QPen(QColor(theme.ACCENT), 2))
        painter.drawLine(QPointF(x, RULER_H), QPointF(x, rect.bottom()))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(theme.ACCENT))
        painter.drawEllipse(QPointF(x, RULER_H - 2), 4, 4)

    # ------------------------------------------------------------------ 交互
    def wheelEvent(self, event) -> None:
        if self._duration <= 0:
            super().wheelEvent(event)
            return
        delta = event.angleDelta().y()
        if delta == 0:
            super().wheelEvent(event)
            return
        self._zoom_at(event.position().x(), 0.8 if delta > 0 else 1.25)
        event.accept()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._duration > 0:
            pos = event.position()
            if pos.y() < RULER_H:
                # 标尺区点击直接跳转
                self.seekRequested.emit(self._x_to_time(pos.x()))
                super().mousePressEvent(event)
                return
            # 命中 Cue 时拖动该 Cue（Shift 保留拖动播放头的手感）
            if not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
                cue = self._cue_at_x(pos.x())
                if cue is not None:
                    self._drag_cue = cue
                    self._press_x = pos.x()
                    self._hover_x = pos.x()
                    self.setCursor(Qt.CursorShape.SizeHorCursor)
                    self.update()
                    super().mousePressEvent(event)
                    return
            self._press_x = pos.x()
            self._hover_x = pos.x()
            self._pan_origin_start = self._view_range()[0]
            self._panning = True
            self._moved = False
            self._seek_drag = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            if self._seek_drag:
                self.seekRequested.emit(self._x_to_time(pos.x()))
                self.setCursor(Qt.CursorShape.SizeHorCursor)
            else:
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self.update()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        pos = event.position()
        if self._drag_cue is not None:
            when = round(max(0.0, min(self._duration, self._x_to_time(pos.x()))), 3)
            if abs(when - self._drag_cue.time) > 1e-9:
                self._drag_cue.time = when
                self.cueMoved.emit(self._drag_cue.cue_id, when)
            self._hover_x = pos.x()
            self.update()
            return
        if self._panning:
            dx = pos.x() - self._press_x
            if abs(dx) > 3:
                self._moved = True
            if self._seek_drag:
                if self._moved:
                    self.seekRequested.emit(self._x_to_time(pos.x()))
                    self._hover_x = pos.x()
                    self.update()
            elif self._moved:
                rect = self._plot_rect()
                start, span = self._view_range()
                delta = -dx / max(1.0, rect.width()) * span
                self._set_view(self._pan_origin_start + delta, span)
            return
        self._hover_x = pos.x()
        if self._cue_at_x(pos.x()) is not None:
            self.setCursor(Qt.CursorShape.SizeHorCursor)
        else:
            self.unsetCursor()
        self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._drag_cue is not None:
            cue_id = self._drag_cue.cue_id
            self._drag_cue = None
            self.unsetCursor()
            self.cueMoveFinished.emit(cue_id)
            self.update()
            super().mouseReleaseEvent(event)
            return
        if event.button() == Qt.MouseButton.LeftButton and self._panning:
            if not self._moved and not self._seek_drag:
                self.seekRequested.emit(self._x_to_time(self._press_x))
            self._panning = False
            self._moved = False
            self._seek_drag = False
            self.unsetCursor()
            self.update()
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if self._duration <= 0:
            return
        pos = event.position()
        if pos.y() < RULER_H:
            self.reset_view()
            return
        x = pos.x()
        tolerance = 7.0
        for cue in self._cues:
            if abs(self._time_to_x(cue.time) - x) <= tolerance:
                self.cueEditRequested.emit(cue.cue_id)
                return
        self.cueAddRequested.emit(self._x_to_time(x))

    def leaveEvent(self, event) -> None:
        self._hover_x = -1
        if self._drag_cue is None:
            self.unsetCursor()
        self.update()
        super().leaveEvent(event)


def _fmt_time(seconds: float, step: float = 1.0) -> str:
    if step < 0.1:
        return f"{int(seconds // 60):02d}:{seconds % 60:05.2f}"
    if step < 1.0:
        return f"{int(seconds // 60):02d}:{seconds % 60:04.1f}"
    total = int(round(seconds))
    return f"{total // 60:02d}:{total % 60:02d}"
