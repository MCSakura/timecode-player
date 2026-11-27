"""Cue 编辑对话框。"""

from __future__ import annotations

import copy
import uuid

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.ltc import LtcEncoder
from core.project import RESOLUME_PRESETS, Cue, OscAction, format_args, parse_args


class CueDialog(QDialog):
    def __init__(self, cue: Cue | None, fps: str, current_time: float, parent=None, listener=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("编辑 Cue" if cue else "新建 Cue")
        self.setMinimumWidth(660)
        self._fps = fps
        self._original = copy.deepcopy(cue) if cue else None
        self._listener = listener

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 14)
        layout.setSpacing(12)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        time_row = QWidget()
        time_layout = QHBoxLayout(time_row)
        time_layout.setContentsMargins(0, 0, 0, 0)
        self.time_spin = QDoubleSpinBox()
        self.time_spin.setRange(0.0, 359999.0)
        self.time_spin.setDecimals(3)
        self.time_spin.setSingleStep(0.5)
        self.time_spin.setSuffix(" 秒")
        self.time_spin.setValue(cue.time if cue else current_time)
        time_layout.addWidget(self.time_spin, 1)
        self.tc_label = QLabel()
        self.tc_label.setObjectName("TimecodeInfo")
        time_layout.addWidget(self.tc_label)
        take_btn = QPushButton("取当前位置")
        take_btn.setObjectName("Ghost")
        take_btn.clicked.connect(lambda: self.time_spin.setValue(current_time))
        time_layout.addWidget(take_btn)
        form.addRow("时间点", time_row)

        self.name_edit = QLineEdit(cue.name if cue else "")
        self.name_edit.setPlaceholderText("例如：副歌 / 切换场景 / 灯光爆发")
        form.addRow("名称", self.name_edit)

        self.enabled_box = QCheckBox("启用该 Cue")
        self.enabled_box.setChecked(cue.enabled if cue else True)
        form.addRow("", self.enabled_box)
        layout.addLayout(form)

        hint = QLabel(
            "动作通过 OSC 发送给 Resolume Arena（默认 127.0.0.1:7000）。"
            "地址中的数字按 Resolume 的习惯：layers/图层序号、clips/列序号，均从 1 开始。"
        )
        hint.setWordWrap(True)
        hint.setObjectName("AppSub")
        layout.addWidget(hint)

        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["OSC 地址", "参数（逗号分隔，可留空）"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setMinimumHeight(180)
        layout.addWidget(self.table, 1)

        tools = QHBoxLayout()
        add_btn = QPushButton("＋ 添加动作")
        add_btn.clicked.connect(self._add_row)
        del_btn = QPushButton("删除选中")
        del_btn.clicked.connect(self._remove_row)
        tools.addWidget(add_btn)
        tools.addWidget(del_btn)
        tools.addSpacing(12)
        self.preset_combo = QComboBox()
        for name, _address, _args in RESOLUME_PRESETS:
            self.preset_combo.addItem(name)
        tools.addWidget(self.preset_combo, 1)
        preset_btn = QPushButton("插入预设")
        preset_btn.clicked.connect(self._insert_preset)
        tools.addWidget(preset_btn)
        layout.addLayout(tools)

        # ---------------- Arena 反馈
        arena_row = QHBoxLayout()
        self.arena_label = QLabel("未监听 Arena 反馈")
        self.arena_label.setObjectName("AppSub")
        self.arena_label.setWordWrap(True)
        arena_row.addWidget(self.arena_label, 1)
        self.bind_arena_btn = QPushButton("绑定 Clip")
        self.bind_arena_btn.setObjectName("Ghost")
        self.bind_arena_btn.setToolTip("按当前选中的 Clip 生成 /composition/layers/N/clips/M/connect 动作")
        self.bind_arena_btn.clicked.connect(self._bind_arena_clip)
        arena_row.addWidget(self.bind_arena_btn)
        self.bind_clear_btn = QPushButton("绑定清层")
        self.bind_clear_btn.setObjectName("Ghost")
        self.bind_clear_btn.setToolTip("按当前选中的 Clip / 图层生成 /composition/layers/N/clear 动作")
        self.bind_clear_btn.clicked.connect(self._bind_arena_clear)
        arena_row.addWidget(self.bind_clear_btn)
        self.bind_column_btn = QPushButton("绑定列触发")
        self.bind_column_btn.setObjectName("Ghost")
        self.bind_column_btn.setToolTip("按当前选中的列生成 /composition/columns/M/connect 动作")
        self.bind_column_btn.clicked.connect(self._bind_arena_column)
        arena_row.addWidget(self.bind_column_btn)
        layout.addLayout(arena_row)

        # 第二行：图层透明度
        opacity_row = QHBoxLayout()
        opacity_label = QLabel("图层透明度")
        opacity_label.setObjectName("AppSub")
        opacity_row.addWidget(opacity_label)
        self.opacity_spin = QSpinBox()
        self.opacity_spin.setRange(0, 100)
        self.opacity_spin.setValue(100)
        self.opacity_spin.setSuffix(" %")
        self.opacity_spin.setFixedWidth(80)
        opacity_row.addWidget(self.opacity_spin)
        self.bind_opacity_btn = QPushButton("绑定透明度")
        self.bind_opacity_btn.setObjectName("Ghost")
        self.bind_opacity_btn.setToolTip("按当前选中的 Clip / 图层生成 /composition/layers/N/opacity 动作")
        self.bind_opacity_btn.clicked.connect(self._bind_arena_opacity)
        opacity_row.addWidget(self.bind_opacity_btn)
        opacity_row.addStretch(1)
        layout.addLayout(opacity_row)

        self._arena_timer = QTimer(self)
        self._arena_timer.setInterval(300)
        self._arena_timer.timeout.connect(self._refresh_arena)
        self._arena_timer.start()
        self._refresh_arena()

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("保存")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        for action in (cue.actions if cue else []):
            self._add_row(action.address, format_args(action.args))
        if cue is None:
            self._add_row("/composition/layers/1/clips/1/connect", "1")

        self.time_spin.valueChanged.connect(self._refresh_tc)
        self._refresh_tc()

    # ------------------------------------------------------------------ 内部
    def _refresh_tc(self) -> None:
        encoder = LtcEncoder(self._fps)
        self.tc_label.setText(encoder.format_timecode(self.time_spin.value()))

    def _add_row(self, address: str = "/composition/layers/1/clips/1/connect", args: str = "1") -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table.setItem(row, 0, QTableWidgetItem(address))
        self.table.setItem(row, 1, QTableWidgetItem(args))
        self.table.setCurrentCell(row, 0)

    def _remove_row(self) -> None:
        row = self.table.currentRow()
        if row >= 0:
            self.table.removeRow(row)

    def _insert_preset(self) -> None:
        index = self.preset_combo.currentIndex()
        if index < 0:
            return
        _name, address, args = RESOLUME_PRESETS[index]
        self._add_row(address, args)

    # ------------------------------------------------------------------ Arena 反馈
    def _current_layer(self) -> int | None:
        listener = self._listener
        if listener is None:
            return None
        if listener.clip:
            return listener.clip[0]
        return listener.layer

    def _refresh_arena(self) -> None:
        listener = self._listener
        if listener is None or not listener.is_active:
            self.arena_label.setText("未监听 Arena 反馈（请在侧栏启用 OSC 监听）")
            self.bind_arena_btn.setEnabled(False)
            self.bind_clear_btn.setEnabled(False)
            self.bind_column_btn.setEnabled(False)
            self.bind_opacity_btn.setEnabled(False)
            return
        clip = listener.clip
        has_layer = bool(clip or listener.layer)
        has_column = bool(clip or listener.column)
        self.bind_clear_btn.setEnabled(has_layer)
        self.bind_opacity_btn.setEnabled(has_layer)
        self.bind_column_btn.setEnabled(has_column)
        if clip:
            self.arena_label.setText(f"Arena 选中：图层 {clip[0]} · 第 {clip[1]} 列")
            self.bind_arena_btn.setEnabled(True)
        else:
            parts = []
            if listener.layer:
                parts.append(f"图层 {listener.layer}")
            if listener.column:
                parts.append(f"第 {listener.column} 列")
            suffix = " · ".join(parts) if parts else "尚未收到选中消息"
            self.arena_label.setText(f"监听中 · {suffix}（在 Arena 中点选 Clip 后可绑定）")
            self.bind_arena_btn.setEnabled(False)
        # 自动把 Arena 推送的实际透明度填入 SpinBox
        # 优先级：当前选中 Clip 的 clip_opacity > 当前选中图层的 layer_opacity
        listener = self._listener
        if listener is not None:
            layer = self._current_layer()
            if listener.clip and listener.clip in listener.clip_opacities:
                self.opacity_spin.setValue(listener.clip_opacities[listener.clip])
            elif layer is not None and layer in listener.layer_opacities:
                self.opacity_spin.setValue(listener.layer_opacities[layer])

    def _bind_arena_clip(self) -> None:
        listener = self._listener
        if listener is None or not listener.clip:
            return
        layer, column = listener.clip
        self._add_unique_row(f"/composition/layers/{layer}/clips/{column}/connect", "1")

    def _bind_arena_clear(self) -> None:
        listener = self._listener
        if listener is None:
            return
        layer = listener.clip[0] if listener.clip else listener.layer
        if not layer:
            return
        self._add_unique_row(f"/composition/layers/{layer}/clear", "1")

    def _bind_arena_column(self) -> None:
        listener = self._listener
        if listener is None:
            return
        column = listener.clip[1] if listener.clip else listener.column
        if not column:
            return
        self._add_unique_row(f"/composition/columns/{column}/connect", "1")

    def _bind_arena_opacity(self) -> None:
        listener = self._listener
        if listener is None:
            return
        layer = listener.clip[0] if listener.clip else listener.layer
        if not layer:
            return
        address = f"/composition/layers/{layer}/opacity"
        value = str(self.opacity_spin.value())
        # 同地址已存在则更新参数值（透明度每次绑定都是具体值，不同值应覆盖）
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is not None and item.text().strip() == address:
                self.table.item(row, 1).setText(value)
                self.table.setCurrentCell(row, 0)
                return
        self._add_row(address, value)

    def _add_unique_row(self, address: str, args: str) -> None:
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is not None and item.text().strip() == address:
                self.table.setCurrentCell(row, 0)
                return
        self._add_row(address, args)

    # ------------------------------------------------------------------ 结果
    def build_cue(self) -> Cue:
        cue = Cue(
            time=float(self.time_spin.value()),
            name=self.name_edit.text().strip(),
            enabled=self.enabled_box.isChecked(),
            cue_id=self._original.cue_id if self._original else uuid.uuid4().hex[:8],
        )
        actions = []
        for row in range(self.table.rowCount()):
            address_item = self.table.item(row, 0)
            args_item = self.table.item(row, 1)
            address = address_item.text().strip() if address_item else ""
            if not address:
                continue
            args_text = args_item.text().strip() if args_item else ""
            actions.append(OscAction(address=address, args=parse_args(args_text)))
        cue.actions = actions
        return cue

    def accept(self) -> None:
        cue = self.build_cue()
        if cue.time < 0:
            QMessageBox.warning(self, "提示", "时间点不能为负数")
            return
        if not cue.actions:
            QMessageBox.warning(self, "提示", "至少需要一个 OSC 动作")
            return
        for action in cue.actions:
            if not action.address.startswith("/"):
                QMessageBox.warning(self, "提示", f"OSC 地址必须以 / 开头：{action.address}")
                return
        super().accept()
