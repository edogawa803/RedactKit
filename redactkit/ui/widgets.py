from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout


class StatCard(QFrame):
    def __init__(self, title: str, value: str = "0", accent: str = "#4D6BFE", parent=None):
        super().__init__(parent)
        self.setObjectName("statCard")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(6)
        top = QHBoxLayout()
        t = QLabel(title)
        t.setObjectName("mutedLabel")
        dot = QLabel("●")
        dot.setStyleSheet(f"color: {accent}; font-size: 10px;")
        top.addWidget(dot)
        top.addWidget(t)
        top.addStretch(1)
        self.num = QLabel(value)
        self.num.setObjectName("statNum")
        self.sub = QLabel("")
        self.sub.setObjectName("mutedLabel")
        lay.addLayout(top)
        lay.addWidget(self.num)
        lay.addWidget(self.sub)
        self.sub.setVisible(False)

    def set_value(self, value, sub: str = "") -> None:
        self.num.setText(str(value))
        self.sub.setText(sub)
        self.sub.setVisible(bool(sub))


class SwitchCheck(QFrame):
    """纯 QSS 复选框行封装，提供带说明文字的选择行。"""

    def __init__(self, title: str, desc: str = "", checked: bool = True, parent=None):
        super().__init__(parent)
        from PySide6.QtWidgets import QCheckBox
        self.checkbox = QCheckBox(title)
        self.checkbox.setChecked(checked)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 4, 0, 4)
        lay.setSpacing(2)
        lay.addWidget(self.checkbox)
        if desc:
            d = QLabel(desc)
            d.setObjectName("mutedLabel")
            d.setWordWrap(True)
            lay.addWidget(d, 0, Qt.AlignmentFlag.AlignLeft)
