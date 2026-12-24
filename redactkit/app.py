from __future__ import annotations

import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from . import APP_NAME
from .core.schemas import icon_path
from .ui.main_window import MainWindow
from .ui.theme import QSS


def asset_url(name: str) -> str:
    from pathlib import Path
    if getattr(sys, "_MEIPASS", None):
        p = Path(sys._MEIPASS) / "assets" / name
    else:
        p = Path(__file__).resolve().parents[1] / "assets" / name
    return p.as_posix()


def check_icon_url() -> str:
    return asset_url("check.png")


def _attach_console_for_cli() -> None:
    if getattr(sys, "frozen", False):
        import ctypes
        if ctypes.windll.kernel32.AttachConsole(-1):
            sys.stdout = open("CONOUT$", "w", encoding="utf-8", buffering=1)
            sys.stderr = open("CONOUT$", "w", encoding="utf-8", buffering=1)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    # CLI 无头模式（用于自动化测试与脚本调用）：python -m redactkit --cli 输入1 输入2 -o 输出目录 --preset legal
    if "--cli" in argv:
        _attach_console_for_cli()
        from .cli import run_cli
        return run_cli(argv)

    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(argv)
    app.setApplicationName(APP_NAME)
    if icon_path().exists():
        app.setWindowIcon(QIcon(str(icon_path())))
    app.setStyleSheet(QSS.replace("__CHECK_ICON__", check_icon_url()).replace("__DASH_ICON__", asset_url("dash.png")))

    win = MainWindow()
    win.show()
    return app.exec()
