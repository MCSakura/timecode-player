"""界面配色与样式表。"""

BG = "#0f1115"
PANEL = "#171a21"
PANEL_2 = "#1e222b"
BORDER = "#2b3140"
TEXT = "#e8ecf3"
MUTED = "#8b94a7"
ACCENT = "#2ee6c5"
ACCENT_DIM = "#1a8f7d"
WARN = "#ffb454"
DANGER = "#ff5f6d"

STYLE = f"""
QWidget {{
    color: {TEXT};
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 12px;
}}
QMainWindow, QWidget#Root {{
    background: {BG};
}}
QFrame#TopBar {{
    background: {PANEL};
    border-bottom: 1px solid {BORDER};
}}
QFrame#Panel {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 10px;
}}
QFrame#SidePanel {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 10px;
}}
QLabel#AppTitle {{
    font-size: 16px;
    font-weight: 700;
    letter-spacing: 3px;
    color: {ACCENT};
}}
QLabel#AppSub {{
    color: {MUTED};
    font-size: 11px;
}}
QLabel#SectionTitle {{
    color: {MUTED};
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 1px;
}}
QLabel#Timecode {{
    font-family: "Consolas", "Cascadia Mono", monospace;
    font-size: 62px;
    font-weight: 700;
    color: {ACCENT};
    letter-spacing: 2px;
}}
QLabel#TimecodeIdle {{
    font-family: "Consolas", "Cascadia Mono", monospace;
    font-size: 62px;
    font-weight: 700;
    color: #3d4b57;
    letter-spacing: 2px;
}}
QLabel#TimecodeInfo {{
    font-family: "Consolas", "Cascadia Mono", monospace;
    font-size: 12px;
    color: {MUTED};
}}
QPushButton {{
    background: {PANEL_2};
    border: 1px solid {BORDER};
    border-radius: 6px;
    padding: 6px 14px;
    color: {TEXT};
}}
QPushButton:hover {{
    background: #262b36;
    border-color: #3a4255;
}}
QPushButton:pressed {{
    background: #14171e;
}}
QPushButton:disabled {{
    color: #59606e;
    background: #15181e;
}}
QPushButton#Primary {{
    background: {ACCENT_DIM};
    border: 1px solid {ACCENT};
    color: #03110e;
    font-weight: 700;
    padding: 8px 22px;
}}
QPushButton#Primary:hover {{
    background: {ACCENT};
}}
QPushButton#Danger {{
    color: {DANGER};
    border-color: #5a2b33;
}}
QPushButton#Ghost {{
    background: transparent;
    border: 1px solid transparent;
    color: {MUTED};
}}
QPushButton#Ghost:hover {{
    color: {TEXT};
    background: #22262f;
}}
QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit {{
    background: {PANEL_2};
    border: 1px solid {BORDER};
    border-radius: 6px;
    padding: 5px 8px;
    selection-background-color: {ACCENT_DIM};
}}
QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QLineEdit:focus {{
    border-color: {ACCENT_DIM};
}}
QComboBox::drop-down {{
    border: none;
    width: 18px;
}}
QComboBox QAbstractItemView {{
    background: {PANEL_2};
    border: 1px solid {BORDER};
    selection-background-color: {ACCENT_DIM};
    outline: none;
}}
QCheckBox {{
    spacing: 8px;
}}
QCheckBox::indicator {{
    width: 15px;
    height: 15px;
    border-radius: 4px;
    border: 1px solid #3a4255;
    background: {PANEL_2};
}}
QCheckBox::indicator:checked {{
    background: {ACCENT_DIM};
    border-color: {ACCENT};
}}
QSlider::groove:horizontal {{
    height: 4px;
    background: #2a3040;
    border-radius: 2px;
}}
QSlider::sub-page:horizontal {{
    background: {ACCENT_DIM};
    border-radius: 2px;
}}
QSlider::handle:horizontal {{
    width: 12px;
    margin: -5px 0;
    border-radius: 6px;
    background: {ACCENT};
}}
QTableWidget {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 8px;
    gridline-color: #232833;
    outline: none;
}}
QTableWidget::item {{
    padding: 4px 6px;
}}
QTableWidget::item:selected {{
    background: #1c3b38;
    color: {TEXT};
}}
QHeaderView::section {{
    background: {PANEL_2};
    color: {MUTED};
    border: none;
    border-bottom: 1px solid {BORDER};
    padding: 6px;
    font-size: 11px;
    font-weight: 600;
}}
QPlainTextEdit {{
    background: #101319;
    border: 1px solid {BORDER};
    border-radius: 6px;
    color: {MUTED};
    font-family: "Consolas", monospace;
    font-size: 11px;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: #333a49;
    border-radius: 4px;
    min-height: 24px;
}}
QScrollBar::add-line, QScrollBar::sub-line {{
    height: 0;
}}
QStatusBar {{
    background: {PANEL};
    border-top: 1px solid {BORDER};
    color: {MUTED};
}}
QStatusBar::item {{
    border: none;
}}
QToolTip {{
    background: {PANEL_2};
    color: {TEXT};
    border: 1px solid {BORDER};
}}
QDialog {{
    background: {PANEL};
}}
QMessageBox {{
    background: {PANEL};
}}
QMenu {{
    background: {PANEL_2};
    border: 1px solid {BORDER};
}}
QMenu::item {{
    padding: 6px 20px;
}}
QMenu::item:selected {{
    background: #1c3b38;
}}
"""
