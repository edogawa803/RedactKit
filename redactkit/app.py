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


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    # CLI 无头模式（用于自动化测试与脚本调用）：python -m redactkit --cli 输入1 输入2 -o 输出目录 --preset legal
    if "--cli" in argv:
        from .cli import run_cli
        return run_cli(argv)

    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(argv)
    app.setApplicationName(APP_NAME)
    if icon_path().exists():
        app.setWindowIcon(QIcon(str(icon_path())))

    # 显式深色 QPalette，彻底避免右键菜单、系统对话框出现“白底 + 浅灰字”看不清的问题
    from PySide6.QtGui import QColor, QPalette

    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor("#12161F"))
    pal.setColor(QPalette.ColorRole.WindowText, QColor("#E8ECF4"))
    pal.setColor(QPalette.ColorRole.Base, QColor("#0D1017"))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor("#171C27"))
    pal.setColor(QPalette.ColorRole.Text, QColor("#E8ECF4"))
    pal.setColor(QPalette.ColorRole.Button, QColor("#1E2536"))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor("#E8ECF4"))
    pal.setColor(QPalette.ColorRole.Highlight, QColor("#4D6BFE"))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#FFFFFF"))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor("#1C2333"))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor("#E8ECF4"))
    pal.setColor(QPalette.ColorRole.PlaceholderText, QColor("#7C869D"))
    for group in (QPalette.ColorGroup.Disabled,):
        pal.setColor(group, QPalette.ColorRole.WindowText, QColor("#646E85"))
        pal.setColor(group, QPalette.ColorRole.Text, QColor("#646E85"))
        pal.setColor(group, QPalette.ColorRole.ButtonText, QColor("#646E85"))
    app.setPalette(pal)

    app.setStyleSheet(QSS.replace("__CHECK_ICON__", check_icon_url()).replace("__DASH_ICON__", asset_url("dash.png")))

    win = MainWindow()
    win.show()
    return app.exec()
