from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from ...core.settings import portable_root


class LogsPage(QWidget):
    def __init__(self, main_window):
        super().__init__(main_window)
        self.mw = main_window
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 22)
        lay.setSpacing(12)

        top = QHBoxLayout()
        tcol = QVBoxLayout()
        t = QLabel("运行日志")
        t.setObjectName("pageTitle")
        s = QLabel("记录每次脱敏的文件结果、耗时、命中统计与异常信息")
        s.setObjectName("pageSub")
        tcol.addWidget(t)
        tcol.addWidget(s)
        top.addLayout(tcol)
        top.addStretch(1)
        b_clear = QPushButton("清空日志")
        b_clear.setObjectName("ghostBtn")
        b_export = QPushButton("导出日志")
        b_export.setObjectName("ghostBtn")
        b_clear.clicked.connect(self.clear)
        b_export.clicked.connect(self.export_log)
        top.addWidget(b_clear)
        top.addWidget(b_export)
        lay.addLayout(top)

        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        font = QFont("Consolas")
        font.setPointSize(10)
        self.text.setFont(font)
        self.text.setStyleSheet("background-color: #0A0C11; border: 1px solid #1E2534; border-radius: 10px; color: #B7C2D8; padding: 10px;")
        lay.addWidget(self.text, 1)

        bot = QHBoxLayout()
        self.lbl_count = QLabel("0 条记录")
        self.lbl_count.setObjectName("mutedLabel")
        bot.addWidget(self.lbl_count)
        bot.addStretch(1)
        lay.addLayout(bot)
        self._count = 0

    def append_log(self, message: str, level: str = "INFO"):
        stamp = datetime.now().strftime("%H:%M:%S")
        self.text.appendPlainText(f"[{stamp}] [{level:<5}] {message}")
        self._count += 1
        self.lbl_count.setText(f"{self._count} 条记录")
        sb = self.text.verticalScrollBar()
        sb.setValue(sb.maximum())

    def clear(self):
        self.text.clear()
        self._count = 0
        self.lbl_count.setText("0 条记录")

    def export_log(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "导出日志", str(portable_root() / f"redactkit_log_{datetime.now():%Y%m%d_%H%M%S}.txt"),
            "文本文件 (*.txt)",
        )
        if path:
            Path(path).write_text(self.text.toPlainText(), encoding="utf-8")
