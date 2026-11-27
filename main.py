"""LTC Player 启动入口。"""

from __future__ import annotations

import os
import sys
import traceback

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CRASH_LOG = os.path.join(BASE_DIR, "crash.log")

if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)


def _dev_mode_enabled() -> bool:
    """读取「开发者选项」开关（与主界面共用同一份 QSettings）。"""
    try:
        from PySide6.QtCore import QSettings

        return QSettings("TraeCode", "LTCPlayer").value("dev_mode", False, type=bool)
    except Exception:
        return False


def _write_crash(text: str) -> None:
    """仅在开发者选项启用时落盘崩溃日志，日常使用不产生任何调试文件。"""
    if not _dev_mode_enabled():
        return
    try:
        with open(CRASH_LOG, "w", encoding="utf-8") as handle:
            handle.write(text)
    except Exception:
        pass


def _excepthook(exc_type, exc_value, exc_tb) -> None:
    text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
    _write_crash(text)
    sys.__excepthook__(exc_type, exc_value, exc_tb)
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox

        if QApplication.instance() is not None:
            QMessageBox.critical(None, "程序出错", text[-1800:])
    except Exception:
        pass


def _resource_path(rel: str) -> str:
    """打包态从 _MEIPASS 取资源，开发态从源码目录取。"""
    base = getattr(sys, "_MEIPASS", BASE_DIR)
    return os.path.join(base, rel)


def main() -> int:
    sys.excepthook = _excepthook

    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    from ui.main_window import MainWindow
    from ui.theme import STYLE

    app = QApplication(sys.argv)
    app.setApplicationName("LTC Player")
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)

    # 运行时窗口 / 任务栏图标（与 EXE 图标同源）
    icon_path = _resource_path("resources/app.ico")
    if os.path.exists(icon_path):
        app.setWindowIcon(QIcon(icon_path))

    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    try:
        code = main()
    except Exception:
        text = traceback.format_exc()
        _write_crash(text)
        if _dev_mode_enabled() and sys.stderr is not None:
            print(text, file=sys.stderr)
        code = 1
    sys.exit(code)
