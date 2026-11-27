"""主窗口。"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import json

from PySide6.QtCore import QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSlider,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.audio import LtcOutput, SongPlayer, default_output_device, list_output_devices
from core.cues import CueRunner, OpacityInterpolator
from core.link_sync import LinkSync
from core.ltc import FRAME_RATES, LtcEncoder, normalize_frame_rate
from core.osc_out import OscSender
from core.osc_in import OscListener
from core.project import Cue, OscAction, Project, format_args
from core.record import CueRecorder, classify, event_name
from ui import theme
from ui.cue_dialog import CueDialog
from ui.waveform import WaveformWidget

AUDIO_EXTENSIONS = {".wav", ".mp3", ".flac", ".ogg", ".aif", ".aiff", ".m4a", ".aac", ".opus", ".wma"}
APP_VERSION = "1.0.0"


class MainWindow(QMainWindow):
    oscReceived = Signal(str, list)

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("LTC Player · 时间码播放器")
        self.resize(1400, 860)
        self.setAcceptDrops(True)

        self.settings = QSettings("TraeCode", "LTCPlayer")
        self.project = Project()
        self.player = SongPlayer()
        self.ltc = LtcOutput()
        self.osc = OscSender()
        self.listener = OscListener()
        self.listener.on_message = self._on_listener_message
        self.link = LinkSync()
        self.runner = CueRunner()
        self.opacity_interp = OpacityInterpolator()
        self._diag = []          # 回放诊断：实际发送的透明度值序列
        self._dev_mode = False   # 开发者选项：启用后才输出诊断日志与 JSON 文件
        self._diag_counter = 0
        self.recorder = CueRecorder()
        # 录制时"未识别地址"只提示一次：Arena 会以 300+ 条/秒持续推 position，
        # 逐条写日志会把 UI 线程拖死（日志框每秒追加几百行）。
        self._unrec_seen: set[str] = set()
        self._unrec_lock = threading.Lock()
        self._last_record_label = 0.0
        # 回放抖动统计：UI 线程被拖慢时 tick 间隔会变大，透明度发送随之变稀
        self._tick_gaps: list[float] = []
        self._last_tick_at = 0.0
        self._ui_position = -1.0
        self._diag_paths: list[str] = []

        self._loading = False
        self._current_project_path: str | None = None
        self._last_broadcast = 0.0
        self._last_link_poll = 0.0
        self._last_arena_bpm = 0.0   # 上次推给 Arena 的 BPM（避免重复发送）
        self._selection_text = ""      # Arena 信息标签当前文本（避免重复重绘）
        self._last_sel_refresh = 0.0   # 上次刷新 Arena 信息的时间
        self._tc_encoder = LtcEncoder(self.project.fps)
        self._audio_devices = list_output_devices()

        self._build_ui()
        self._load_settings()

        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

        self._apply_osc_settings()
        self._apply_ltc_settings()
        self._refresh_cue_table()
        self._update_buttons()
        # 启动时探测各目录是否可写（仅在开发者选项启用时输出，避免日常使用产生垃圾文件）
        if self._dev_mode:
            self._probe_write_dirs()
        self.oscReceived.connect(self._handle_osc_message)
        # 在全部控件（含日志区）构建完成后再恢复监听，避免启动时访问未创建的控件
        if self.settings.value("osc_listen_enabled", False, type=bool):
            self.listen_enable_box.setChecked(True)

    # ================================================================== 界面
    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("Root")
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        layout.addWidget(self._build_topbar())

        body = QHBoxLayout()
        body.setContentsMargins(14, 12, 14, 10)
        body.setSpacing(12)
        body.addWidget(self._build_stage(), 1)
        body.addWidget(self._build_side_panel(), 0)
        layout.addLayout(body, 1)

        self._build_statusbar()
        self._install_shortcuts()

    # ------------------------------------------------------------------ 顶栏
    def _build_topbar(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("TopBar")
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(16, 9, 16, 9)
        lay.setSpacing(10)

        title_box = QVBoxLayout()
        title_box.setSpacing(0)
        title = QLabel("LTC PLAYER")
        title.setObjectName("AppTitle")
        sub = QLabel("SMPTE 时间码播放 · Resolume OSC 控制")
        sub.setObjectName("AppSub")
        title_box.addWidget(title)
        title_box.addWidget(sub)
        lay.addLayout(title_box)
        lay.addSpacing(18)

        self.open_song_btn = QPushButton("打开歌曲")
        self.open_song_btn.setObjectName("Primary")
        self.open_song_btn.clicked.connect(self._open_song_dialog)
        lay.addWidget(self.open_song_btn)

        self.open_project_btn = QPushButton("打开工程")
        self.open_project_btn.clicked.connect(self._open_project_dialog)
        lay.addWidget(self.open_project_btn)

        self.save_project_btn = QPushButton("保存工程")
        self.save_project_btn.clicked.connect(self._save_project)
        lay.addWidget(self.save_project_btn)

        lay.addStretch(1)

        self.osc_badge = QLabel("● OSC")
        self.ltc_badge = QLabel("● LTC")
        self.link_badge = QLabel("● LINK")
        for badge in (self.osc_badge, self.ltc_badge, self.link_badge):
            badge.setFont(QFont("Consolas", 10, QFont.Weight.Bold))
            lay.addWidget(badge)
        self._set_badge(self.osc_badge, True, "OSC")
        self._set_badge(self.ltc_badge, False, "LTC")
        self._set_badge(self.link_badge, False, "LINK")
        return bar

    def _set_badge(self, label: QLabel, active: bool, text: str) -> None:
        color = theme.ACCENT if active else "#3d4b57"
        label.setText(f"● {text}")
        label.setStyleSheet(f"color: {color}; padding-left: 6px;")

    # ------------------------------------------------------------------ 主区
    def _build_stage(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("Panel")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(20, 16, 20, 14)
        lay.setSpacing(10)

        # 时间码
        tc_row = QHBoxLayout()
        tc_box = QVBoxLayout()
        tc_box.setSpacing(0)
        self.tc_label = QLabel("00:00:00:00")
        self.tc_label.setObjectName("TimecodeIdle")
        self.tc_info = QLabel("FRAME 000000 · 25 fps")
        self.tc_info.setObjectName("TimecodeInfo")
        tc_box.addWidget(self.tc_label)
        tc_box.addWidget(self.tc_info)
        tc_row.addLayout(tc_box)
        tc_row.addStretch(1)

        right_box = QVBoxLayout()
        right_box.setSpacing(6)
        right_box.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.duration_label = QLabel("总时长 00:00:00:00")
        self.duration_label.setObjectName("TimecodeInfo")
        self.duration_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        fps_row = QHBoxLayout()
        fps_row.setSpacing(6)
        fps_label = QLabel("帧率")
        fps_label.setObjectName("SectionTitle")
        self.fps_combo = QComboBox()
        self.fps_combo.addItems(list(FRAME_RATES.keys()))
        self.fps_combo.setCurrentText(self.project.fps)
        self.fps_combo.setFixedWidth(110)
        self.fps_combo.currentTextChanged.connect(self._on_fps_changed)
        fps_row.addWidget(fps_label)
        fps_row.addWidget(self.fps_combo)
        right_box.addWidget(self.duration_label)
        right_box.addLayout(fps_row)
        tc_row.addLayout(right_box)
        lay.addLayout(tc_row)

        # 传输控制
        transport = QHBoxLayout()
        transport.setSpacing(8)
        self.play_btn = QPushButton("▶  播放")
        self.play_btn.setObjectName("Primary")
        self.play_btn.setFixedWidth(120)
        self.play_btn.clicked.connect(self._toggle_play)
        self.stop_btn = QPushButton("■  停止")
        self.stop_btn.setFixedWidth(96)
        self.stop_btn.clicked.connect(self._stop)
        self.back_btn = QPushButton("−10s")
        self.back_btn.setObjectName("Ghost")
        self.back_btn.clicked.connect(lambda: self._seek(self.player.position - 10))
        self.fwd_btn = QPushButton("+10s")
        self.fwd_btn.setObjectName("Ghost")
        self.fwd_btn.clicked.connect(lambda: self._seek(self.player.position + 10))
        transport.addWidget(self.play_btn)
        transport.addWidget(self.stop_btn)
        transport.addWidget(self.back_btn)
        transport.addWidget(self.fwd_btn)
        transport.addSpacing(16)

        vol_label = QLabel("音量")
        vol_label.setObjectName("SectionTitle")
        self.volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.volume_slider.setRange(0, 120)
        self.volume_slider.setValue(100)
        self.volume_slider.setFixedWidth(130)
        self.volume_slider.valueChanged.connect(self._on_volume)
        transport.addWidget(vol_label)
        transport.addWidget(self.volume_slider)

        transport.addStretch(1)
        dev_label = QLabel("输出设备")
        dev_label.setObjectName("SectionTitle")
        self.device_combo = QComboBox()
        self.device_combo.setMinimumWidth(280)
        self._fill_song_devices()
        self.device_combo.currentIndexChanged.connect(self._on_song_device_changed)
        transport.addWidget(dev_label)
        transport.addWidget(self.device_combo)
        lay.addLayout(transport)

        # 波形
        self.waveform = WaveformWidget()
        self.waveform.seekRequested.connect(self._seek)
        self.waveform.cueEditRequested.connect(self._edit_cue_by_id)
        self.waveform.cueAddRequested.connect(self._add_cue_at)
        self.waveform.cueMoved.connect(self._move_cue)
        self.waveform.cueMoveFinished.connect(self._on_cue_move_finished)
        lay.addWidget(self.waveform, 1)

        # Cue 区
        cue_head = QHBoxLayout()
        cue_title = QLabel("CUE 编排")
        cue_title.setObjectName("SectionTitle")
        cue_head.addWidget(cue_title)
        cue_head.addStretch(1)
        # Arena 信息（选中 Clip + 图层不透明度）放在录制按钮左边，录制时便于对照
        self.selected_clip_label = QLabel("尚未收到 Arena 选中消息")
        self.selected_clip_label.setObjectName("AppSub")
        cue_head.addWidget(self.selected_clip_label)
        self.record_btn = QPushButton("● 录制操作")
        self.record_btn.setObjectName("Ghost")
        self.record_btn.setToolTip(
            "录制你在 Arena 中的实时操作并自动生成 Cue。\n"
            "需要先开启 OSC 监听，并在播放歌曲期间于 Arena 中触发 Clip / 清层 / 触发列 / 调透明度。"
        )
        self.record_btn.clicked.connect(self._toggle_recording)
        cue_head.addWidget(self.record_btn)
        # 一键打点：把「歌曲当前时间 + Arena 当前选中 Clip」记成一个 Cue，紧挨录制按钮右侧
        self.clip_cue_btn = QPushButton("＋ 记录当前 Clip")
        self.clip_cue_btn.setObjectName("Primary")
        self.clip_cue_btn.setToolTip(
            "在歌曲当前播放位置创建一个 Cue，动作直接取自 Arena 当前选中的 Clip。\n"
            "先在 Arena 里点选 Clip、并开启 OSC 监听，再点这里打点。"
        )
        self.clip_cue_btn.clicked.connect(self._add_current_clip_cue)
        cue_head.addWidget(self.clip_cue_btn)
        self.cue_add_btn = QPushButton("＋ 当前时间添加")
        self.cue_add_btn.clicked.connect(lambda: self._add_cue_at(self.player.position))
        self.cue_edit_btn = QPushButton("编辑")
        self.cue_edit_btn.clicked.connect(self._edit_selected_cue)
        self.cue_del_btn = QPushButton("删除")
        self.cue_del_btn.setObjectName("Danger")
        self.cue_del_btn.clicked.connect(self._delete_selected_cue)
        cue_head.addWidget(self.cue_add_btn)
        cue_head.addWidget(self.cue_edit_btn)
        cue_head.addWidget(self.cue_del_btn)
        lay.addLayout(cue_head)

        self.cue_table = QTableWidget(0, 4)
        self.cue_table.setHorizontalHeaderLabels(["时间码", "名称", "动作", "状态"])
        self.cue_table.verticalHeader().setVisible(False)
        self.cue_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.cue_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.cue_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.cue_table.setShowGrid(False)
        header = self.cue_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.cue_table.doubleClicked.connect(lambda _idx: self._edit_selected_cue())
        # Ctrl 点击多选（ExtendedSelection），Ctrl+A 全选，Del 删除选中
        self.cue_del_shortcut = QShortcut(QKeySequence.StandardKey.Delete, self.cue_table)
        self.cue_del_shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
        self.cue_del_shortcut.activated.connect(self._delete_selected_cue)
        self.cue_select_all_shortcut = QShortcut(QKeySequence.StandardKey.SelectAll, self.cue_table)
        self.cue_select_all_shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
        self.cue_select_all_shortcut.activated.connect(self.cue_table.selectAll)
        self.cue_table.setMinimumHeight(170)
        lay.addWidget(self.cue_table, 1)

        return panel

    def _fill_song_devices(self) -> None:
        current = self.settings.value("song_device", "", type=str)
        self.device_combo.blockSignals(True)
        self.device_combo.clear()
        self.device_combo.addItem("系统默认输出", None)
        for index, name in self._audio_devices:
            self.device_combo.addItem(name, index)
        target = 0
        if current:
            for i in range(self.device_combo.count()):
                if self.device_combo.itemText(i) == current:
                    target = i
                    break
        else:
            default_idx = default_output_device()
            for i in range(self.device_combo.count()):
                if self.device_combo.itemData(i) == default_idx:
                    target = i
                    break
        self.device_combo.setCurrentIndex(target)
        self.device_combo.blockSignals(False)

    # ------------------------------------------------------------------ 侧栏
    def _build_side_panel(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("SidePanel")
        panel.setFixedWidth(352)
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(12)

        # ---------------- OSC
        lay.addWidget(self._section_title("OSC 输出 / RESOLUME"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        self.osc_host_edit = QLineEdit(self.project.osc_host)
        self.osc_port_spin = QSpinBox()
        self.osc_port_spin.setRange(1, 65535)
        self.osc_port_spin.setValue(self.project.osc_port)
        grid.addWidget(QLabel("主机"), 0, 0)
        grid.addWidget(self.osc_host_edit, 0, 1)
        grid.addWidget(QLabel("端口"), 1, 0)
        grid.addWidget(self.osc_port_spin, 1, 1)
        lay.addLayout(grid)
        self.osc_host_edit.editingFinished.connect(self._apply_osc_settings)
        self.osc_port_spin.valueChanged.connect(self._apply_osc_settings)

        osc_btns = QHBoxLayout()
        self.osc_apply_btn = QPushButton("应用并测试")
        self.osc_apply_btn.clicked.connect(self._test_osc)
        osc_btns.addWidget(self.osc_apply_btn)
        lay.addLayout(osc_btns)

        self.broadcast_box = QCheckBox("持续广播播放头")
        self.broadcast_box.setChecked(self.project.tc_broadcast)
        self.broadcast_box.toggled.connect(self._on_broadcast_toggled)
        lay.addWidget(self.broadcast_box)
        self.broadcast_edit = QLineEdit(self.project.tc_address)
        self.broadcast_edit.setPlaceholderText("/timecode/position")
        self.broadcast_edit.setEnabled(self.project.tc_broadcast)
        self.broadcast_edit.editingFinished.connect(self._on_broadcast_toggled)
        lay.addWidget(self.broadcast_edit)

        lay.addSpacing(6)

        # ---------------- 触发校准
        lay.addWidget(self._section_title("触发校准"))
        cal_row = QHBoxLayout()
        cal_row.addWidget(QLabel("偏移"))
        self.trigger_offset_spin = QDoubleSpinBox()
        self.trigger_offset_spin.setRange(-2000.0, 2000.0)
        self.trigger_offset_spin.setDecimals(0)
        self.trigger_offset_spin.setSingleStep(10.0)
        self.trigger_offset_spin.setSuffix(" ms")
        self.trigger_offset_spin.setValue(self.project.trigger_offset_ms)
        self.trigger_offset_spin.setToolTip(
            "正数=提前触发，负数=滞后触发。补偿 Arena 接收 OSC 后的响应延迟与声卡输出延迟，"
            "让回放画面与音乐对齐。触发日志里的“偏差”可作为校准参考。"
        )
        cal_row.addWidget(self.trigger_offset_spin)
        cal_row.addStretch(1)
        lay.addLayout(cal_row)
        offset_hint = QLabel("正=提前  负=滞后；触发日志会显示实际偏差，据此微调")
        offset_hint.setObjectName("AppSub")
        offset_hint.setWordWrap(True)
        lay.addWidget(offset_hint)
        self.trigger_offset_spin.valueChanged.connect(self._on_trigger_offset_changed)

        lay.addSpacing(6)

        # ---------------- OSC 监听（Arena 反馈）
        lay.addWidget(self._section_title("OSC 监听 / ARENA 反馈"))
        listen_row = QHBoxLayout()
        self.listen_enable_box = QCheckBox("启用监听")
        self.listen_port_spin = QSpinBox()
        self.listen_port_spin.setRange(1, 65535)
        self.listen_port_spin.setValue(int(self.settings.value("osc_listen_port", 7001)))
        self.listen_port_spin.valueChanged.connect(self._on_listen_toggled)
        self.listen_enable_box.toggled.connect(self._on_listen_toggled)
        listen_row.addWidget(self.listen_enable_box)
        listen_row.addWidget(QLabel("端口"))
        listen_row.addWidget(self.listen_port_spin)
        listen_row.addStretch(1)
        lay.addLayout(listen_row)

        self.listen_status_label = QLabel("未监听 · 请在 Arena 的 OSC Output 中推送到本机该端口")
        self.listen_status_label.setObjectName("AppSub")
        self.listen_status_label.setWordWrap(True)
        lay.addWidget(self.listen_status_label)

        lay.addSpacing(6)

        # ---------------- LTC
        lay.addWidget(self._section_title("LTC 时间码输出"))
        self.ltc_enable_box = QCheckBox("启用 LTC 输出（独立声卡 / 虚拟声卡）")
        self.ltc_enable_box.setChecked(self.project.ltc_enabled)
        self.ltc_enable_box.toggled.connect(self._apply_ltc_settings)
        lay.addWidget(self.ltc_enable_box)

        self.ltc_device_combo = QComboBox()
        self.ltc_device_combo.addItem("（未选择）", None)
        self.ltc_device_combo.addItem("系统默认输出", -1)
        for index, name in self._audio_devices:
            self.ltc_device_combo.addItem(name, index)
        self._select_ltc_device(self.project.ltc_device_name)
        self.ltc_device_combo.currentIndexChanged.connect(self._apply_ltc_settings)
        lay.addWidget(self.ltc_device_combo)

        ltc_grid = QGridLayout()
        ltc_grid.setHorizontalSpacing(8)
        ltc_grid.setVerticalSpacing(6)
        self.ltc_rate_combo = QComboBox()
        for rate in (44100, 48000, 96000):
            self.ltc_rate_combo.addItem(f"{rate} Hz", rate)
        idx = self.ltc_rate_combo.findData(self.project.ltc_sample_rate)
        self.ltc_rate_combo.setCurrentIndex(max(0, idx))
        self.ltc_rate_combo.currentIndexChanged.connect(self._apply_ltc_settings)
        self.ltc_channel_spin = QSpinBox()
        self.ltc_channel_spin.setRange(1, 8)
        self.ltc_channel_spin.setValue(self.project.ltc_channel + 1)
        self.ltc_channel_spin.valueChanged.connect(self._apply_ltc_settings)
        ltc_grid.addWidget(QLabel("采样率"), 0, 0)
        ltc_grid.addWidget(self.ltc_rate_combo, 0, 1)
        ltc_grid.addWidget(QLabel("声道"), 1, 0)
        ltc_grid.addWidget(self.ltc_channel_spin, 1, 1)
        lay.addLayout(ltc_grid)

        level_row = QHBoxLayout()
        level_label = QLabel("电平")
        level_label.setObjectName("SectionTitle")
        self.ltc_level_slider = QSlider(Qt.Orientation.Horizontal)
        self.ltc_level_slider.setRange(2, 100)
        self.ltc_level_slider.setValue(int(self.project.ltc_amplitude * 100))
        self.ltc_level_slider.valueChanged.connect(self._on_ltc_level)
        self.ltc_level_value = QLabel(f"{self.project.ltc_amplitude * 100:.0f}%")
        self.ltc_level_value.setObjectName("TimecodeInfo")
        self.ltc_level_value.setFixedWidth(42)
        level_row.addWidget(level_label)
        level_row.addWidget(self.ltc_level_slider, 1)
        level_row.addWidget(self.ltc_level_value)
        lay.addLayout(level_row)

        self.ltc_status_label = QLabel("未启用")
        self.ltc_status_label.setObjectName("AppSub")
        self.ltc_status_label.setWordWrap(True)
        lay.addWidget(self.ltc_status_label)

        lay.addSpacing(6)

        # ---------------- Link
        lay.addWidget(self._section_title("ABLETON LINK"))
        link_row = QHBoxLayout()
        self.link_enable_box = QCheckBox("启用 Link")
        self.link_enable_box.setChecked(self.project.link_enabled)
        self.link_enable_box.toggled.connect(self._on_link_toggled)
        self.bpm_spin = QDoubleSpinBox()
        self.bpm_spin.setRange(20.0, 300.0)
        self.bpm_spin.setDecimals(2)
        self.bpm_spin.setValue(self.project.bpm)
        self.bpm_spin.setSuffix(" BPM")
        self.bpm_spin.valueChanged.connect(self._on_bpm_changed)
        link_row.addWidget(self.link_enable_box)
        link_row.addWidget(self.bpm_spin, 1)
        lay.addLayout(link_row)

        self.link_status_label = QLabel("未启用")
        self.link_status_label.setObjectName("AppSub")
        self.link_status_label.setWordWrap(True)
        lay.addWidget(self.link_status_label)

        lay.addSpacing(6)
        self.dev_mode_box = QCheckBox("开发者选项（输出诊断日志与 JSON）")
        self.dev_mode_box.setToolTip(
            "启用后才会在日志中输出诊断信息，并生成 opacity_diag.json / record_diag.json / crash.log 等文件；\n"
            "关闭时完全不写任何诊断或崩溃日志文件（崩溃弹窗仍会提示）。"
        )
        self.dev_mode_box.toggled.connect(self._on_dev_mode_toggled)
        lay.addWidget(self.dev_mode_box)

        lay.addWidget(self._section_title("事件日志"))
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(300)
        self.log_view.setMinimumHeight(110)
        lay.addWidget(self.log_view, 1)
        return panel

    def _section_title(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("SectionTitle")
        return label

    def _select_ltc_device(self, name: str) -> None:
        index = 0
        if name:
            for i in range(self.ltc_device_combo.count()):
                if self.ltc_device_combo.itemText(i) == name:
                    index = i
                    break
        self.ltc_device_combo.setCurrentIndex(index)

    # ------------------------------------------------------------------ 状态栏
    def _build_statusbar(self) -> None:
        # 左下角显示版本号
        self.version_label = QLabel(f"v{APP_VERSION}")
        self.version_label.setObjectName("AppSub")
        self.version_label.setContentsMargins(2, 0, 10, 0)
        self.statusBar().addWidget(self.version_label)
        self.status_label = QLabel("就绪")
        self.statusBar().addWidget(self.status_label, 1)
        self.status_format = QLabel("")
        self.statusBar().addPermanentWidget(self.status_format)

    def _install_shortcuts(self) -> None:
        for keys, slot in (
            (QKeySequence(Qt.Key.Key_Space), self._on_space_key),
            (QKeySequence("Ctrl+O"), self._open_song_dialog),
            (QKeySequence("Ctrl+S"), self._save_project),
        ):
            shortcut = QShortcut(keys, self)
            shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
            shortcut.activated.connect(slot)

    def _on_space_key(self) -> None:
        # 输入框聚焦时把空格让给文本输入
        focus = QApplication.focusWidget()
        if isinstance(focus, (QLineEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox, QComboBox)):
            return
        self._toggle_play()

    # ================================================================== 设置
    def _apply_osc_settings(self) -> None:
        self.project.osc_host = self.osc_host_edit.text().strip() or "127.0.0.1"
        self.project.osc_port = int(self.osc_port_spin.value())
        self.osc.configure(self.project.osc_host, self.project.osc_port)
        self._set_badge(self.osc_badge, not self.osc.last_error, "OSC")
        self.status_format.setText(f"OSC → {self.project.osc_host}:{self.project.osc_port}")

    def _test_osc(self) -> None:
        self._apply_osc_settings()
        ok = self.osc.send("/composition/tempocontroller/tempo", [float(self.bpm_spin.value())])
        if ok:
            self._log(f"OSC 测试消息已发送到 {self.project.osc_host}:{self.project.osc_port}")
            self.status_label.setText("OSC 测试消息已发送")
        else:
            QMessageBox.warning(
                self, "OSC 发送失败",
                f"无法向 {self.project.osc_host}:{self.project.osc_port} 发送消息。\n{self.osc.last_error}",
            )

    def _on_broadcast_toggled(self, *_args) -> None:
        self.project.tc_broadcast = self.broadcast_box.isChecked()
        self.project.tc_address = self.broadcast_edit.text().strip() or "/timecode/position"
        self.broadcast_edit.setEnabled(self.project.tc_broadcast)

    # ------------------------------------------------------------------ OSC 监听
    def _on_listen_toggled(self, *_args) -> None:
        enabled = self.listen_enable_box.isChecked()
        port = int(self.listen_port_spin.value())
        self.settings.setValue("osc_listen_port", port)
        self.settings.setValue("osc_listen_enabled", enabled)
        if not enabled:
            self.listener.stop()
            self.listen_status_label.setText("未监听 · 请在 Arena 的 OSC Output 中推送到本机该端口")
            return
        if self.listener.is_active and self.listener.port == port:
            return
        if self.listener.start(port):
            self.listen_status_label.setText(f"监听中：端口 {port} · 等待 Arena OSC Output 推送")
            self._log(f"OSC 监听已启动，端口 {port}")
        else:
            self.listen_status_label.setText(f"监听失败：{self.listener.last_error}")
            self._log(f"OSC 监听失败：{self.listener.last_error}")

    def _on_listener_message(self, address: str, args: list) -> None:
        """OSC 接收线程：先给录制打时间戳，再只把界面真正需要的事件排队给 UI 线程。

        Arena 会以 300+ 条/秒持续推送 position / opacity。若每条都 emit 给 UI 线程，
        16ms 的发送定时器会被事件堆积拖慢，透明度发送节奏随之变慢、变卡，快速滑动
        看起来就"只滑一半、越滑越慢"。因此这里只转发低频事件：
          - 录制：所有消息都进录制器（时间戳在接收线程内当场打，才准确）；
          - UI：只转发 selected / connect / clear 等低频事件；
          - 未识别地址在录制时只提示一次，避免日志框每秒追加几百行拖死界面。
        """
        if self.recorder.recording:
            self.recorder.handle(address, args, self.player.position)
            kind = classify(address)
            if kind == "opacity":
                return  # 高频推送，界面不需要逐条处理
            if kind is None:
                with self._unrec_lock:
                    if address in self._unrec_seen:
                        return
                    self._unrec_seen.add(address)
            self.oscReceived.emit(address, args)
            return

        if address.endswith("/selected"):
            self.oscReceived.emit(address, args)
        elif address.endswith("/connect") and args and args[0]:
            self.oscReceived.emit(address, args)

    def _handle_osc_message(self, address: str, args: list) -> None:
        if self.recorder.recording:
            self._log_recorded_message(address, args)
        if address.endswith("/selected"):
            self._update_selection_label()
        elif address.endswith("/connect") and args and args[0]:
            if not self.recorder.recording:
                self._log(f"Arena 反馈：{address} 已触发")

    def _log_recorded_message(self, address: str, args: list) -> None:
        """录制时把收到的 OSC 消息打到日志，便于确认 Arena 实际推送的地址。

        用 MIDI 设备触发列时，Arena 回推的地址可能不是 /composition/columns/N/connect
        （例如图层组内列、或走了别的输入路径）。把未识别的地址显示出来，就能对照
        补全录制规则，而不是猜。opacity 推送频繁，不逐条记录以免刷屏。
        """
        kind = classify(address)
        if kind in ("clip", "column", "clear", "disconnectall"):
            self._log(f"录制·收录：{event_name(address)}  {address} {format_args(args)}")
        elif kind is None:
            self._log(f"录制·未识别：{address} {format_args(args)}")

    # ------------------------------------------------------------------ 录制
    def _toggle_recording(self) -> None:
        if self.recorder.recording:
            cues = self.recorder.stop()
            self.opacity_interp.muted = False
            self.opacity_interp.reset()
            self.record_btn.setText("● 录制操作")
            self.record_btn.setObjectName("Ghost")
            self.record_btn.style().unpolish(self.record_btn)
            self.record_btn.style().polish(self.record_btn)
            self._write_record_diag(cues, "recording_stopped")
            if not cues:
                self._log("录制结束：未捕捉到 Arena 操作（请确认在 Arena 中触发了片段/图层/透明度）")
                self.status_label.setText("录制结束，没有新 Cue")
                return
            self.project.cues.extend(cues)
            self._refresh_cue_table()
            self._select_cue_row(cues[0])
            self._log(f"录制结束：生成 {len(cues)} 个 Cue，共 {sum(len(c.actions) for c in cues)} 条动作")
            self.status_label.setText(f"已生成 {len(cues)} 个 Cue，可在列表中继续编辑")
            # 录完立刻自动存一份：手工保存可能因为目录权限失败，录到的成果不能丢
            self._auto_save_project()
            return

        if self.player.duration <= 0:
            QMessageBox.information(self, "录制操作", "请先打开歌曲，再在播放过程中录制 Arena 操作。")
            return
        if not self.listener.is_active:
            # 录制依赖 Arena 的 OSC Output 推送，监听未开时自动尝试开启
            self.listen_enable_box.setChecked(True)
            if not self.listener.is_active:
                QMessageBox.warning(
                    self, "录制操作",
                    "录制需要接收 Arena 的操作反馈，但 OSC 监听启动失败。\n"
                    f"{self.listener.last_error}",
                )
                return
        self.recorder.start()
        with self._unrec_lock:
            self._unrec_seen = set()
        # 录制期间暂停透明度回放：否则自己发出的透明度会被 Arena 回推，
        # 再被当成"用户操作"录进 Cue，录出来的曲线其实是上一版回放值。
        self.opacity_interp.muted = True
        self.opacity_interp.reset()
        self.record_btn.setText("■ 停止并生成 Cue（已录 0）")
        self.record_btn.setObjectName("Danger")
        self.record_btn.style().unpolish(self.record_btn)
        self.record_btn.style().polish(self.record_btn)
        self._log("开始录制 Arena 操作：在 Arena 中触发 Clip / 清层 / 触发列 / 调透明度都会被记录")
        self._log("录制期间已暂停透明度回放（避免把上一版回放值当成你的操作录进 Cue）")
        # 一进入录制就落盘一次：能立刻确认"是否真的在录"，不必等到停止
        self._write_record_diag(None, "recording_started")
        self.status_label.setText("录制中 · 在 Arena 里的操作将按播放时间生成 Cue")

    def _update_selection_label(self) -> None:
        clip = self.listener.clip
        layer = self.listener.layer
        layer_num = clip[0] if clip else layer
        if clip:
            text = f"Arena 选中 Clip：图层 {clip[0]} · 第 {clip[1]} 列"
        else:
            parts = []
            if layer:
                parts.append(f"图层 {layer}")
            if self.listener.column:
                parts.append(f"第 {self.listener.column} 列")
            text = " · ".join(parts) if parts else "尚未收到 Arena 选中消息"
        # 图层不透明度：取当前选中图层的最新推送值（Arena 按 0-100 整数反馈）
        if layer_num is not None:
            pct = self.listener.layer_opacities.get(layer_num)
            if pct is not None:
                text += f"　图层不透明度 {pct}%"
        # 内容没变就不重绘（opacity 推送频繁，避免无谓刷新）
        if text != self._selection_text:
            self._selection_text = text
            self.selected_clip_label.setText(text)

    def _on_ltc_level(self, value: int) -> None:
        amplitude = value / 100.0
        self.project.ltc_amplitude = amplitude
        self.ltc.set_amplitude(amplitude)
        self.ltc_level_value.setText(f"{value}%")

    def _apply_ltc_settings(self, *_args) -> None:
        if self._loading:
            return
        enabled = self.ltc_enable_box.isChecked()
        device = self.ltc_device_combo.currentData()
        channel = self.ltc_channel_spin.value() - 1
        amplitude = self.ltc_level_slider.value() / 100.0
        rate = self.ltc_rate_combo.currentData() or 48000
        stream_device = None if device in (None, -1) else device

        self.project.ltc_enabled = enabled
        self.project.ltc_device_name = (
            self.ltc_device_combo.currentText() if device is not None else ""
        )
        self.project.ltc_sample_rate = int(rate)
        self.project.ltc_channel = channel
        self.project.ltc_amplitude = amplitude
        self.ltc_level_value.setText(f"{self.ltc_level_slider.value()}%")

        if enabled and device is None:
            self.ltc.close()  # 未选设备：释放可能仍占用的设备
            self.ltc_status_label.setText("请先选择 LTC 输出设备（建议使用虚拟声卡）")
            self._set_badge(self.ltc_badge, False, "LTC")
            return

        was_playing = self.player.is_playing
        position = self.player.position
        self.ltc.configure(
            enabled=enabled,
            device=stream_device if enabled else None,
            sample_rate=int(rate),
            channel=channel,
            amplitude=amplitude,
            fps=self.project.fps,
        )
        if enabled and self.ltc.last_error:
            self.ltc_status_label.setText(f"打开失败：{self.ltc.last_error}")
            self._set_badge(self.ltc_badge, False, "LTC")
            return
        if enabled:
            self.ltc_status_label.setText(
                f"已输出到 {self.ltc_device_combo.currentText()} · {rate} Hz · 声道 {channel + 1}"
                "（播放时占用，停止后释放）"
            )
            if was_playing:
                self.ltc.start(position)
        else:
            self.ltc_status_label.setText("未启用")
        self._set_badge(self.ltc_badge, enabled and not self.ltc.last_error, "LTC")

    def _on_link_toggled(self, checked: bool) -> None:
        self.project.link_enabled = bool(checked)
        if checked:
            self.link.start(self.bpm_spin.value())
            if self.link.wait_ready(2.5) and self.link.ready:
                self.link.set_playing(self.player.is_playing)
                self.link_status_label.setText("已连接到 Ableton Link 网络")
                self._set_badge(self.link_badge, True, "LINK")
                # 启用后立即把当前 BPM 同步给 Arena（后续随 Link 变化持续同步）
                self._last_arena_bpm = 0.0
                self._sync_bpm_to_arena(self.bpm_spin.value())
            else:
                self.link_status_label.setText(f"Link 启动失败：{self.link.error or '超时'}")
                self._set_badge(self.link_badge, False, "LINK")
        else:
            self.link.close()
            self._last_arena_bpm = 0.0
            self.link_status_label.setText("未启用")
            self._set_badge(self.link_badge, False, "LINK")

    def _on_bpm_changed(self, value: float) -> None:
        self.project.bpm = float(value)
        if self.project.link_enabled:
            self.link.set_tempo(value)
            self._sync_bpm_to_arena(value)

    def _sync_bpm_to_arena(self, bpm: float) -> None:
        """把 BPM 推送给 Arena（仅 Ableton Link 启用时）。

        只在数值真正变化时发送，避免每 0.5s 轮询都重复推同一条 OSC。
        """
        bpm = round(float(bpm), 3)
        if abs(bpm - self._last_arena_bpm) < 0.005:
            return
        first = self._last_arena_bpm <= 0.0
        self._last_arena_bpm = bpm
        if self.osc.send("/composition/tempocontroller/tempo", [bpm]) and first:
            self._log(f"BPM 已同步到 Arena：{bpm:.2f}")

    def _on_fps_changed(self, text: str) -> None:
        if self._loading:
            return
        fps = normalize_frame_rate(text)
        self.project.fps = fps
        self._tc_encoder = LtcEncoder(fps)
        self.ltc.set_fps(fps)
        self._refresh_cue_table()
        self._update_transport_labels(self.player.position)

    def _on_volume(self, value: int) -> None:
        self.player.set_gain(value / 100.0)
        self.project.gain = value / 100.0

    def _on_song_device_changed(self, _index: int) -> None:
        device = self.device_combo.currentData()
        was_playing = self.player.is_playing
        position = self.player.position
        self.player.set_device(device if device is not None else default_output_device())
        self.settings.setValue("song_device", self.device_combo.currentText())
        if was_playing:
            self.player.seek(position)
            self.player.play()
        self.status_label.setText(f"音频输出：{self.device_combo.currentText()}")

    # ================================================================== 传输
    def _toggle_play(self) -> None:
        if self.player.duration <= 0:
            self._open_song_dialog()
            return
        if self.player.is_playing:
            self._pause()
        else:
            try:
                self.player.play()
            except Exception as exc:
                # 设备被独占 / 断开等情况：给出可读提示，而不是未捕获异常
                self._log(f"播放失败：{exc}")
                QMessageBox.warning(self, "无法开始播放", str(exc))
                self._update_buttons()
                return
            if self.player.is_playing:
                self.runner.reset(self.player.position)
                self.opacity_interp.reset()
                # 一播放就显示诊断路径并立即写一次（仅开发者选项启用时）
                if self._dev_mode:
                    self._log(f"[诊断] 文件路径: {os.path.join(self._default_dir(), 'opacity_diag.json')}")
                    self._flush_diag()
                if self.project.ltc_enabled:
                    if not self.ltc.start(self.player.position):
                        self._log(f"LTC 输出打开失败：{self.ltc.last_error}")
                if self.project.link_enabled:
                    self.link.set_playing(True)
            if self.player.last_notice:
                self._log(self.player.last_notice)
                self.status_label.setText(self.player.last_notice)
        self._update_buttons()

    def _pause(self) -> None:
        self.player.pause()
        self.ltc.pause()
        if self.project.link_enabled:
            self.link.set_playing(False)
        self._log_tick_stats()
        self._flush_diag()  # 手动暂停也保存诊断
        self._update_buttons()

    def _stop(self) -> None:
        self.player.stop()
        self.ltc.stop()
        self.runner.reset(0.0)
        self.opacity_interp.reset()
        self._log_tick_stats()
        self._flush_diag()  # 手动停止也保存诊断
        if self.project.link_enabled:
            self.link.set_playing(False)
        self._update_buttons()
        self._update_transport_labels(0.0)
        self.waveform.set_position(0.0)

    def _seek(self, seconds: float) -> None:
        if self.player.duration <= 0:
            return
        position = max(0.0, min(seconds, self.player.duration))
        self.player.seek(position)
        if self.project.ltc_enabled and self.player.is_playing:
            self.ltc.seek(position)
        self.runner.reset(position)
        self.opacity_interp.reset()
        self._update_transport_labels(position)
        self.waveform.set_position(position)

    def _update_buttons(self) -> None:
        playing = self.player.is_playing
        self.play_btn.setText("❚❚  暂停" if playing else "▶  播放")
        self._sync_tc_style()

    def _sync_tc_style(self) -> None:
        active = self.player.is_playing or self.player.position > 0
        wanted = "Timecode" if active else "TimecodeIdle"
        if self.tc_label.objectName() != wanted:
            self.tc_label.setObjectName(wanted)
            self.tc_label.style().unpolish(self.tc_label)
            self.tc_label.style().polish(self.tc_label)

    def _update_transport_labels(self, position: float) -> None:
        tc = self._tc_encoder.format_timecode(position)
        fps = self._tc_encoder.fps
        frame = int(position * fps)
        if self.tc_label.text() != tc:
            self.tc_label.setText(tc)
        self.tc_info.setText(f"FRAME {frame:06d} · {self._tc_encoder.fps_name} fps")
        duration_tc = self._tc_encoder.format_timecode(self.player.duration)
        self.duration_label.setText(f"总时长 {duration_tc}")
        self._sync_tc_style()

    # ------------------------------------------------------------------ 定时
    def _tick(self) -> None:
        if self.player.finished_flag:
            self.player.finished_flag = False
            self._on_playback_finished()

        now = time.monotonic()
        if self.project.link_enabled and now - self._last_link_poll > 0.5:
            self._last_link_poll = now
            self._poll_link()

        # Arena 信息（选中 Clip / 图层不透明度）按 ~4Hz 刷新：
        # opacity 推送不经过 UI 信号，若逐条刷新会拖慢界面，这里限频更新。
        if self.listener.is_active and now - self._last_sel_refresh > 0.25:
            self._last_sel_refresh = now
            self._update_selection_label()

        # 空闲时不做任何重绘：16ms 定时器只在播放/录制时需要，
        # 否则窗口停在那里也会 60Hz 空转（实测 5 分钟烧掉 190+ 秒 CPU）。
        if not self.player.is_playing and not self.recorder.recording:
            return

        position = self.player.position
        if self.player.is_playing:
            if self._last_tick_at:
                self._tick_gaps.append(now - self._last_tick_at)
                if len(self._tick_gaps) > 4000:
                    del self._tick_gaps[:2000]
            self._last_tick_at = now
            try:
                # 同步触发偏移（毫秒→秒）：正数提前、负数滞后，补偿 Arena/声卡延迟
                self.runner.offset = self.project.trigger_offset_ms / 1000.0
                for cue in self.runner.tick(position):
                    self._fire_cue(cue)
                # 透明度渐变：逐帧插值发送（平滑、且保证终点归 0），不逐条写日志以免刷屏
                for address, value in self.opacity_interp.tick(position):
                    self.osc.send(address, [round(value, 4)])
                    if self._dev_mode:
                        self._diag.append({"t": round(position, 4), "addr": address, "v": round(value, 5), "wall": round(time.monotonic(), 4)})
                self._diag_counter += 1
                if self._diag_counter >= 60:
                    # 1 秒落一次盘即可；每 15 帧写一次（最多 8000 条）会把 UI 线程拖出抖动
                    self._diag_counter = 0
                    self._flush_diag()
            except Exception as exc:
                # 回放循环异常不能静默吞掉（否则诊断永远不写、问题难以定位）
                if not getattr(self, "_tick_err_logged", False):
                    self._tick_err_logged = True
                    self._log(f"[诊断] 回放循环异常: {type(exc).__name__}: {exc}")

        # 位置没变就不重绘（暂停/录制中等场景）
        if position != self._ui_position:
            self._ui_position = position
            self._update_transport_labels(position)
            self.waveform.set_position(position)

        # 录制中每 250ms 更新一次计数（高频 OSC 下不能逐条刷按钮文字）
        if self.recorder.recording and now - self._last_record_label > 0.25:
            self._last_record_label = now
            self.record_btn.setText(f"■ 停止并生成 Cue（已录 {self.recorder.count}）")
        if self.project.tc_broadcast and self.player.is_playing and now - self._last_broadcast > 0.05:
            self._last_broadcast = now
            self.osc.send(self.project.tc_address, [round(position, 3)])

    def _poll_link(self) -> None:
        if not self.link.ready:
            return
        info = self.link.snapshot()
        tempo = float(info["tempo"])
        # 其它 Link 应用改了 BPM：拉回本程序界面，并同步推给 Arena
        if abs(tempo - float(self.project.bpm)) > 0.005:
            self.project.bpm = tempo
            self.bpm_spin.blockSignals(True)
            self.bpm_spin.setValue(tempo)
            self.bpm_spin.blockSignals(False)
        self._sync_bpm_to_arena(tempo)
        self.link_status_label.setText(
            f"BPM {info['tempo']:.2f} · Beat {info['beat']:.2f} · Phase {info['phase']:.2f} · "
            f"节点 {int(info['peers'])}"
        )

    def _on_playback_finished(self) -> None:
        self.ltc.pause()
        self.player.close()  # 播完释放输出设备，避免虚拟声卡被长期占用
        if self.project.link_enabled:
            self.link.set_playing(False)
        self._update_buttons()
        self._log("播放结束")
        self._log_tick_stats()
        self._flush_diag()

    def _log_tick_stats(self) -> None:
        """回放结束时打印 tick 间隔统计：平均/P95/最差间隔与 >50ms 的次数。

        透明度回放的发送频率直接等于 tick 频率，这张表就是"回放是否流畅"的客观指标。
        """
        gaps = self._tick_gaps
        self._tick_gaps = []
        self._last_tick_at = 0.0
        if not gaps or not self._dev_mode:
            return
        ordered = sorted(gaps)
        n = len(ordered)
        avg = sum(ordered) / n * 1000.0
        p95 = ordered[min(n - 1, int(n * 0.95))] * 1000.0
        worst = ordered[-1] * 1000.0
        slow = sum(1 for g in ordered if g > 0.05)
        self._log(
            f"[回放统计] tick {n} 次 · 平均 {avg:.1f}ms · P95 {p95:.1f}ms · "
            f"最差 {worst:.1f}ms · 超过 50ms {slow} 次"
        )

    def _flush_diag(self) -> None:
        """把最近实际发送的透明度值落盘，便于回传定位真实环境问题。

        写盘放到后台线程：回放时每秒序列化几千条记录足以让 UI 线程抖一下，
        而透明度发送正是靠 UI 线程的定时器，不能被诊断代码拖慢。
        后台线程里不碰任何 Qt 控件，只把结果记到 _diag_paths / _diag_errors。
        """
        if not self._dev_mode:
            return
        try:
            self._diag = self._diag[-20000:]
            snapshot = self._diag[-4000:]
            dirs = self._diag_dirs()
        except Exception as exc:
            self._log(f"[诊断] opacity_diag.json 路径解析失败: {type(exc).__name__}: {exc}")
            return

        def _write() -> None:
            for folder in dirs:
                try:
                    os.makedirs(folder, exist_ok=True)
                    path = os.path.join(folder, "opacity_diag.json")
                    with open(path, "w", encoding="utf-8") as fh:
                        json.dump(snapshot, fh)
                    self._diag_paths = [path]
                    return
                except Exception:
                    continue
            self._diag_errors = getattr(self, "_diag_errors", 0) + 1

        threading.Thread(target=_write, daemon=True).start()

    def _diag_dirs(self) -> list[str]:
        """诊断文件的落盘目录（按优先级）：歌曲目录、%LOCALAPPDATA%\\LTCPlayer、程序目录。

        任何一个目录不可写都不影响其它目录，避免"文件没生成"却查不到原因。
        """
        dirs: list[str] = []
        try:
            song_dir = self._default_dir()
            if song_dir:
                dirs.append(song_dir)
        except Exception:
            pass
        local = os.environ.get("LOCALAPPDATA")
        if local:
            dirs.append(os.path.join(local, "LTCPlayer"))
        try:
            dirs.append(os.path.dirname(os.path.abspath(sys.executable)))
        except Exception:
            pass
        unique: list[str] = []
        for d in dirs:
            d = os.path.normpath(d)
            if d and d not in unique:
                unique.append(d)
        return unique

    def _write_diag_json(self, name: str, payload: dict) -> list[str]:
        """把诊断 JSON 写到所有可写目录，返回成功写入的路径列表（不做任何 UI 操作）。"""
        written: list[str] = []
        for folder in self._diag_dirs():
            try:
                os.makedirs(folder, exist_ok=True)
                path = os.path.join(folder, name)
                with open(path, "w", encoding="utf-8") as fh:
                    json.dump(payload, fh, ensure_ascii=False, indent=1)
                written.append(path)
            except Exception:
                continue
        return written

    def _write_record_diag(self, cues, stage: str) -> None:
        """把录制的透明度原始事件落盘：录制开始时一次、停止时一次。

        录制开始就写，是为了确认"是否真的进入了录制状态"；停止时写则包含
        完整的帧数、帧间隔、首末值与生成的 Cue。
        """
        if not self._dev_mode:
            return
        try:
            raw = list(self.recorder.raw_opacity)
            by_addr: dict[str, list] = {}
            for when, address, value in raw:
                by_addr.setdefault(address, []).append((when, value))
            summary = {}
            for address, points in by_addr.items():
                times = [p[0] for p in points]
                values = [p[1] for p in points]
                gaps = [round((b - a) * 1000.0, 1) for a, b in zip(times, times[1:])]
                gaps_sorted = sorted(gaps)
                summary[address] = {
                    "raw_count": len(points),
                    "span_s": round(times[-1] - times[0], 3),
                    "first_value": values[0],
                    "last_value": values[-1],
                    "min_value": min(values),
                    "max_value": max(values),
                    "gap_median_ms": gaps_sorted[len(gaps_sorted) // 2] if gaps_sorted else None,
                    "gap_max_ms": gaps_sorted[-1] if gaps_sorted else None,
                }
            payload = {
                "stage": stage,
                "recorded_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "fps": self.project.fps,
                "raw_total": len(raw),
                "per_address": summary,
                "cues": [
                    {"t": round(c.time, 3), "name": c.name, "addr": c.actions[0].address,
                     "v": c.actions[0].args[0] if c.actions else None}
                    for c in (cues or []) if c.actions
                ],
                "raw": [[round(w, 3), a, round(v, 5)] for w, a, v in raw],
            }
            written = self._write_diag_json("record_diag.json", payload)
            if written:
                self._log(f"[诊断] record_diag.json（{stage}）已写入：{' | '.join(written)}")
            else:
                self._log(
                    "[诊断] record_diag.json 写入失败：所有目录都不可写（"
                    + "、".join(self._diag_dirs()) + "）"
                )
        except Exception as exc:
            self._log(f"[诊断] record_diag.json 生成失败: {type(exc).__name__}: {exc}")

    def _on_trigger_offset_changed(self) -> None:
        self.project.trigger_offset_ms = float(self.trigger_offset_spin.value())
        self.runner.offset = self.project.trigger_offset_ms / 1000.0

    # ================================================================== Cue
    def _fire_cue(self, cue: Cue) -> None:
        if not cue.enabled:
            return
        actions = cue.actions
        sent = self.osc.send_cue(actions)
        tc = self._tc_encoder.format_timecode(cue.time)
        name = cue.name or cue.cue_id
        pos = self.player.position
        # 偏差 = 实际播放头 - 计划时间：正值=触发时已滞后（晚了），负值=提前
        drift_ms = (pos - cue.time) * 1000.0
        sign = "+" if drift_ms >= 0 else ""
        self._log(
            f"[{tc}] 触发 {name} · OSC {sent}/{len(actions)} · "
            f"偏差 {sign}{drift_ms:.0f}ms（播放头 {pos:.3f} vs 计划 {cue.time:.3f}）"
        )
        if self._dev_mode:
            self._diag.append({"cue": name, "plan": round(cue.time, 4), "pos": round(pos, 4), "wall": round(time.monotonic(), 4), "sent": sent})
        self.status_label.setText(f"已触发 Cue：{name}")
        # 回放触发时自动选中该行，直观看到当前播放到哪一条 Cue
        self._highlight_running_cue(cue)

    def _highlight_running_cue(self, cue: Cue) -> None:
        """在 Cue 表格中选中正在触发的行，并保证它滚动可见（不改变其它数据）。"""
        for row in range(self.cue_table.rowCount()):
            item = self.cue_table.item(row, 0)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) == cue.cue_id:
                if self.cue_table.currentRow() != row or not self.cue_table.selectionModel().isRowSelected(row, self.cue_table.rootIndex()):
                    self.cue_table.selectRow(row)
                self.cue_table.scrollToItem(item, QAbstractItemView.ScrollHint.EnsureVisible)
                return

    def _refresh_cue_table(self) -> None:
        # 工程数据始终保持时间码升序，表格、波形与触发顺序一致
        self.project.cues.sort(key=lambda c: c.time)
        self.cue_table.setRowCount(0)
        for cue in self.project.cues:
            row = self.cue_table.rowCount()
            self.cue_table.insertRow(row)
            tc_item = QTableWidgetItem(self._tc_encoder.format_timecode(cue.time))
            tc_item.setData(Qt.ItemDataRole.UserRole, cue.cue_id)
            name_item = QTableWidgetItem(cue.name or "（未命名）")
            actions_item = QTableWidgetItem("  ".join(a.address for a in cue.actions))
            state_item = QTableWidgetItem("启用" if cue.enabled else "禁用")
            if not cue.enabled:
                for item in (tc_item, name_item, actions_item, state_item):
                    item.setForeground(Qt.GlobalColor.darkGray)
            self.cue_table.setItem(row, 0, tc_item)
            self.cue_table.setItem(row, 1, name_item)
            self.cue_table.setItem(row, 2, actions_item)
            self.cue_table.setItem(row, 3, state_item)
        self.waveform.set_cues(self.project.cues)
        # 普通操作（clip/列/清层/全停）按点触发；透明度交给插值器逐帧发送
        trigger_cues = [c for c in self.project.cues if classify(c.actions[0].address) != "opacity"]
        self.runner.set_cues(trigger_cues)
        self.opacity_interp.set_cues(self.project.cues)

    def _selected_cue(self) -> Cue | None:
        row = self.cue_table.currentRow()
        if row < 0:
            return None
        item = self.cue_table.item(row, 0)
        if item is None:
            return None
        cue_id = item.data(Qt.ItemDataRole.UserRole)
        for cue in self.project.cues:
            if cue.cue_id == cue_id:
                return cue
        return None

    def _add_cue_at(self, when: float) -> None:
        dialog = CueDialog(None, self.project.fps, when, self, listener=self.listener)
        if dialog.exec() == CueDialog.DialogCode.Accepted:
            cue = dialog.build_cue()
            self.project.cues.append(cue)
            self._refresh_cue_table()
            self._log(f"新增 Cue {cue.name or cue.cue_id} @ {self._tc_encoder.format_timecode(cue.time)}")

    def _add_current_clip_cue(self) -> None:
        """一键在歌曲当前时间打点：直接取 Arena 当前选中的 Clip 生成 Cue，不弹对话框。"""
        clip = self.listener.clip
        if not clip:
            QMessageBox.information(
                self,
                "记录当前 Clip",
                "尚未收到 Arena 的选中 Clip 消息。\n"
                "请先在 Arena 里点选一个 Clip，并确认已开启 OSC 监听，再点此按钮。",
            )
            return
        layer, column = clip
        address = f"/composition/layers/{layer}/clips/{column}/connect"
        cue = Cue(
            time=self.player.position,
            name=event_name(address),
            actions=[OscAction(address=address, args=[1])],
        )
        self.project.cues.append(cue)
        self._refresh_cue_table()
        self._select_cue_row(cue)
        self._log(
            f"记录当前 Clip：{cue.name} @ {self._tc_encoder.format_timecode(cue.time)}"
        )

    def _edit_cue_by_id(self, cue_id: str) -> None:
        for cue in self.project.cues:
            if cue.cue_id == cue_id:
                self._edit_cue(cue)
                return

    def _edit_selected_cue(self) -> None:
        cue = self._selected_cue()
        if cue is not None:
            self._edit_cue(cue)

    def _edit_cue(self, cue: Cue) -> None:
        dialog = CueDialog(cue, self.project.fps, cue.time, self, listener=self.listener)
        if dialog.exec() == CueDialog.DialogCode.Accepted:
            updated = dialog.build_cue()
            index = self.project.cues.index(cue)
            self.project.cues[index] = updated
            self._refresh_cue_table()

    def _move_cue(self, cue_id: str, when: float) -> None:
        """拖动 Cue 标记时实时更新工程数据与表格时间列（不重排，避免跳动）。"""
        for cue in self.project.cues:
            if cue.cue_id == cue_id:
                cue.time = when
                break
        tc = self._tc_encoder.format_timecode(when)
        for row in range(self.cue_table.rowCount()):
            item = self.cue_table.item(row, 0)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) == cue_id:
                item.setText(tc)
                break
        self.status_label.setText(f"Cue 移动到 {tc}")

    def _on_cue_move_finished(self, cue_id: str) -> None:
        self._refresh_cue_table()
        for cue in self.project.cues:
            if cue.cue_id == cue_id:
                self._select_cue_row(cue)
                self._log(f"移动 Cue {cue.name or cue.cue_id} → {self._tc_encoder.format_timecode(cue.time)}")
                break

    def _selected_cue_ids(self) -> list:
        """返回所有选中行的 cue_id（支持 Ctrl 多选）。"""
        ids = []
        selection = self.cue_table.selectionModel()
        if selection is None:
            return ids
        for index in selection.selectedRows():
            item = self.cue_table.item(index.row(), 0)
            if item is not None:
                ids.append(item.data(Qt.ItemDataRole.UserRole))
        return ids

    def _delete_selected_cue(self) -> None:
        ids = self._selected_cue_ids()
        if not ids:
            return
        names = [c.name or c.cue_id for c in self.project.cues if c.cue_id in ids]
        if len(ids) == 1:
            text = f"确定删除「{names[0]}」？"
        else:
            preview = "、".join(names[:8]) + ("…" if len(names) > 8 else "")
            text = f"确定删除选中的 {len(ids)} 个 Cue？\n{preview}"
        if QMessageBox.question(self, "删除 Cue", text) != QMessageBox.StandardButton.Yes:
            return
        self.project.cues = [c for c in self.project.cues if c.cue_id not in ids]
        self._refresh_cue_table()
        self._log(f"删除 {len(ids)} 个 Cue：{'、'.join(names)}")

    def _select_cue_row(self, cue: Cue) -> None:
        for row in range(self.cue_table.rowCount()):
            item = self.cue_table.item(row, 0)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) == cue.cue_id:
                self.cue_table.selectRow(row)
                return

    # ================================================================== 文件
    def _open_song_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "打开歌曲", self._default_dir(),
            "音频文件 (*.wav *.mp3 *.flac *.ogg *.aif *.aiff *.m4a *.aac);;所有文件 (*.*)",
        )
        if path:
            self._load_song(path)

    def _load_song(self, path: str) -> None:
        try:
            self.player.load(path)
        except Exception as exc:
            QMessageBox.critical(self, "加载失败", str(exc))
            return
        self.ltc.stop()
        device = self.device_combo.currentData()
        self.player.set_device(device if device is not None else default_output_device())
        self.player.set_gain(self.volume_slider.value() / 100.0)
        self.project.audio_path = path
        self.waveform.set_audio(
            self.player.peaks_min,
            self.player.peaks_max,
            self.player.duration,
            self.player.bands_low,
            self.player.bands_mid,
            self.player.bands_high,
        )
        self.waveform.set_cues(self.project.cues)
        self._update_transport_labels(0.0)
        self._update_buttons()
        self.settings.setValue("last_dir", os.path.dirname(path))
        self.setWindowTitle(f"LTC Player · {os.path.basename(path)}")
        self.status_label.setText(f"已加载 {os.path.basename(path)} · {self.player.sample_rate} Hz · {self.player.duration:.2f}s")
        self._log(f"加载歌曲 {os.path.basename(path)}")

    def _open_project_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "打开工程", self._default_dir(), "LTC 工程 (*.ltcproj *.json)")
        if path:
            self._open_project(path)

    def _open_project(self, path: str) -> None:
        try:
            project = Project.load(path)
        except Exception as exc:
            QMessageBox.critical(self, "打开工程失败", str(exc))
            return
        self._loading = True
        self.project = project
        self._current_project_path = path
        self._tc_encoder = LtcEncoder(project.fps)
        self.fps_combo.setCurrentText(project.fps)
        self.osc_host_edit.setText(project.osc_host)
        self.osc_port_spin.setValue(project.osc_port)
        self.broadcast_box.setChecked(project.tc_broadcast)
        self.broadcast_edit.setText(project.tc_address)
        self.broadcast_edit.setEnabled(project.tc_broadcast)
        self.ltc_enable_box.setChecked(project.ltc_enabled)
        self._select_ltc_device(project.ltc_device_name)
        idx = self.ltc_rate_combo.findData(project.ltc_sample_rate)
        self.ltc_rate_combo.setCurrentIndex(max(0, idx))
        self.ltc_channel_spin.setValue(project.ltc_channel + 1)
        self.ltc_level_slider.setValue(int(project.ltc_amplitude * 100))
        self.link_enable_box.setChecked(project.link_enabled)
        self.bpm_spin.setValue(project.bpm)
        self.volume_slider.setValue(int(project.gain * 100))
        self.trigger_offset_spin.setValue(project.trigger_offset_ms)
        self._loading = False

        self._apply_osc_settings()
        self._apply_ltc_settings()
        if project.link_enabled:
            self._on_link_toggled(True)
        self._refresh_cue_table()

        if project.audio_path and os.path.exists(project.audio_path):
            self._load_song(project.audio_path)
        else:
            self.player.close()
            self._update_transport_labels(0.0)
            self.waveform.set_audio(self.player.peaks_min, self.player.peaks_max, 0.0)
            self.status_label.setText("工程已载入，但歌曲文件缺失")
        self.setWindowTitle(f"LTC Player · {os.path.basename(path)}")
        self._log(f"打开工程 {os.path.basename(path)}")

    def _save_project(self) -> None:
        path = self._current_project_path
        if not path:
            path, _ = QFileDialog.getSaveFileName(self, "保存工程", self._default_dir(), "LTC 工程 (*.ltcproj)")
            if not path:
                return
            if not os.path.splitext(path)[1]:
                path += ".ltcproj"
        self.project.fps = self.fps_combo.currentText()
        self._apply_osc_settings()
        written = self._save_project_to(path)
        if not written:
            reason = getattr(self, "_last_save_error", "")
            QMessageBox.critical(
                self, "保存失败",
                f"无法写入：{path}\n{reason}\n"
                "已尝试的目录：\n" + "\n".join(self._diag_dirs()),
            )
            return
        if written[0] != path:
            reason = getattr(self, "_last_save_error", "")
            QMessageBox.information(
                self, "已换目录保存",
                f"原路径无法写入：{path}\n原因：{reason}\n已改存到：{written[0]}",
            )
        self._current_project_path = written[0]
        self.status_label.setText(f"工程已保存：{written[0]}")
        self._log(f"保存工程 {written[0]}")

    def _atomic_save_project(self, path: str) -> None:
        """先写同目录临时文件再 os.replace，避免半截文件，也能绕过部分"目标被占用"的失败。"""
        folder = os.path.dirname(path) or "."
        os.makedirs(folder, exist_ok=True)
        tmp = os.path.join(folder, f".{os.path.basename(path)}.tmp")
        self.project.save(tmp)
        try:
            os.replace(tmp, path)
        except Exception:
            try:
                os.remove(tmp)
            except Exception:
                pass
            raise

    def _save_project_to(self, path: str) -> list[str]:
        """保存工程；原路径写不进去时自动换到可写目录（权限问题很常见）。

        返回实际写成功的位置列表，空列表表示全部失败。
        """
        self._last_save_error = ""
        written: list[str] = []
        errors: list[str] = []
        for attempt in (path, path):  # 第二次重试：偶发的占用/杀软扫描锁
            try:
                self._atomic_save_project(path)
                written.append(path)
                break
            except Exception as exc:
                errors.append(f"{type(exc).__name__}: {exc}")
                time.sleep(0.15)
        if not written:
            self._last_save_error = errors[-1] if errors else "未知错误"
            self._log(f"[保存] {path} 写入失败（已重试）：{self._last_save_error}")
        if written:
            return written
        base = os.path.basename(path) or "project.ltcproj"
        for folder in self._diag_dirs():
            try:
                alt = os.path.join(folder, base)
                self._atomic_save_project(alt)
                written.append(alt)
            except Exception:
                continue
        return written

    def _auto_save_project(self) -> None:
        """录制结束后自动保存一份工程，避免"保存失败/忘记保存"丢掉整场录制。"""
        try:
            for folder in self._diag_dirs():
                try:
                    path = os.path.join(folder, "autosave.ltcproj")
                    self._atomic_save_project(path)
                    self._log(f"[自动保存] 工程已自动保存：{path}")
                    return
                except Exception:
                    continue
            self._log("[自动保存] 所有目录都写不进去，工程未自动保存")
        except Exception as exc:
            self._log(f"[自动保存] 失败：{type(exc).__name__}: {exc}")

    def _probe_write_dirs(self) -> None:
        """启动时对每个候选目录做一次真实写入，把结果落盘。

        用途：排查"某台机器上工程保存失败"——能直接看到哪个目录不可写、报的什么错。
        """
        report = {"when": time.strftime("%Y-%m-%d %H:%M:%S"), "dirs": {}}
        # 记录当前进程的完整性级别：Low/Medium/High 决定了能写哪些目录，
        # 是排查"保存没权限"最关键的一条信息。
        try:
            out = subprocess.run(
                ["whoami", "/groups"], capture_output=True, text=True, timeout=5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).stdout
            label = next((ln.strip() for ln in out.splitlines() if "Mandatory" in ln), "")
            report["integrity"] = label or "unknown"
        except Exception as exc:
            report["integrity"] = f"err: {type(exc).__name__}: {exc}"
        try:
            report["user"] = subprocess.run(
                ["whoami"], capture_output=True, text=True, timeout=5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).stdout.strip()
        except Exception:
            pass
        report["exe"] = sys.executable
        report["cwd"] = os.getcwd()
        for folder in self._diag_dirs():
            info = {"path": folder}
            try:
                os.makedirs(folder, exist_ok=True)
                probe = os.path.join(folder, "__ltc_write_probe.tmp")
                with open(probe, "w", encoding="utf-8") as fh:
                    fh.write("ok")
                os.remove(probe)
                info["write"] = "ok"
                info["makedirs"] = "ok"
            except Exception as exc:
                info["write"] = f"{type(exc).__name__}: {exc}"
            report["dirs"][folder] = info
        self._write_diag_json("write_probe.json", report)
        bad = [d for d, i in report["dirs"].items() if i.get("write") != "ok"]
        if bad:
            self._log("[诊断] 以下目录不可写：" + " | ".join(bad))

    def _default_dir(self) -> str:
        return self.settings.value("last_dir", "", type=str) or os.path.expanduser("~")

    # ================================================================== 其它
    def _log(self, text: str) -> None:
        self.log_view.appendPlainText(f"{time.strftime('%H:%M:%S')}  {text}")

    def _load_settings(self) -> None:
        geometry = self.settings.value("geometry")
        if geometry:
            self.restoreGeometry(geometry)
        else:
            self.showMaximized()
        # 恢复开发者选项（默认关闭）：关闭状态不产生任何诊断日志/文件
        self.dev_mode_box.blockSignals(True)
        self.dev_mode_box.setChecked(self.settings.value("dev_mode", False, type=bool))
        self.dev_mode_box.blockSignals(False)
        self._dev_mode = self.dev_mode_box.isChecked()

    def _on_dev_mode_toggled(self, checked: bool) -> None:
        self._dev_mode = bool(checked)
        self.settings.setValue("dev_mode", self._dev_mode)
        self.settings.sync()
        if self._dev_mode:
            self._log("开发者选项：已启用，将输出诊断日志与 JSON 文件")
            self._probe_write_dirs()
        else:
            self._diag.clear()
            self._log("开发者选项：已关闭，不再输出诊断信息")

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        for url in event.mimeData().urls():
            path = url.toLocalFile()
            ext = os.path.splitext(path)[1].lower()
            if ext in AUDIO_EXTENSIONS:
                self._load_song(path)
                break
            if ext in (".ltcproj", ".json"):
                self._open_project(path)
                break

    def closeEvent(self, event) -> None:
        self.settings.setValue("geometry", self.saveGeometry())
        self._timer.stop()
        self.listener.stop()
        self.player.close()
        self.ltc.close()
        self.link.close()
        super().closeEvent(event)
