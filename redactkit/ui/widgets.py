from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)

from .theme import ACCENT, TEXT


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


class CollapsibleCard(QFrame):
    """默认折叠的卡片，把高级/不常用选项收纳起来，界面保持简洁。"""

    def __init__(self, title: str, content: QWidget, hint: str = "", expanded: bool = False, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        self._title = title
        self._hint = hint
        self._expanded = expanded

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(8)

        self.header_btn = QPushButton()
        self.header_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.header_btn.setStyleSheet(
            "QPushButton { background: transparent; border: none; text-align: left; padding: 4px 2px; font-weight: 600; font-size: 13px; color: #E8ECF4; }"
            "QPushButton:hover { color: #8FA4FF; }"
        )
        self.header_btn.clicked.connect(self.toggle)
        lay.addWidget(self.header_btn)

        self.body = content
        self.body.setVisible(expanded)
        lay.addWidget(self.body)
        self._refresh_header()

    def _refresh_header(self):
        arrow = "▾" if self._expanded else "▸"
        hint_txt = f"　　（{self._hint}）" if self._hint else ""
        self.header_btn.setText(f"{arrow}  {self._title}{hint_txt}")

    def toggle(self):
        self.set_expanded(not self._expanded)

    def set_expanded(self, expanded: bool):
        self._expanded = bool(expanded)
        self.body.setVisible(self._expanded)
        self._refresh_header()


class StartupChoiceDialog(QDialog):
    """启动后优先询问是否接入 AI API。"""

    choice_made = Signal(str)  # 'ai' | 'local' | 'keep'

    def __init__(self, parent=None):
        super().__init__(parent)
        self.choice = "keep"
        self.setWindowTitle("小海脱敏助手 · 请选择识别模式")
        self.setModal(True)
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
        self.setMinimumWidth(540)
        # 自包含深色高对比样式：即使调用方未加载全局 QSS 也不会出现白底浅字
        self.setStyleSheet(
            "QDialog { background-color: #12161F; color: #E8ECF4; }"
            "QLabel { background-color: transparent; color: #D8DFEE; }"
            "QPushButton { background-color: #1E2638; color: #E8ECF4; border: 1px solid #34415E;"
            " border-radius: 7px; padding: 9px 16px; font-size: 13px; }"
            "QPushButton:hover { background-color: #2A3550; border-color: #4D6BFE; }"
            "QPushButton#primaryBtn { background-color: #4D6BFE; color: #FFFFFF; border-color: #4D6BFE; font-weight: 700; }"
            "QPushButton#primaryBtn:hover { background-color: #6482FF; }"
            "QPushButton#ghostBtn { background-color: transparent; color: #B4BED2; border-color: #2C374F; }"
            "QPushButton#ghostBtn:hover { background-color: #1A2233; color: #E8ECF4; }"
        )

        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 24)
        lay.setSpacing(14)

        badge = QLabel("欢迎使用小海脱敏助手")
        badge.setStyleSheet(f"color: {ACCENT}; font-size: 12px; font-weight: 700;")
        title = QLabel("是否接入 AI API 进行智能脱敏？")
        title.setStyleSheet(f"font-size: 20px; font-weight: 700; color: {TEXT};")
        desc = QLabel(
            "• 接入 AI API（推荐）：使用 Kimi / DeepSeek / GPT 等模型按语义识别当事人、机构、案号及自定义敏感信息，"
            "效果对齐 RedactionEverything 的 AI 识别思路；未脱敏原文会发送至你配置的 API 地址。\n\n"
            "• 纯本地离线模式：无需联网、不消耗 API 费用，使用内置本地规则 + PP-OCRv4 文字识别 + 印章检测完成脱敏，数据不出本机。"
        )
        desc.setWordWrap(True)
        desc.setStyleSheet("color: #B4BED2; font-size: 13px; line-height: 1.5;")

        lay.addWidget(badge)
        lay.addWidget(title)
        lay.addWidget(desc)
        lay.addSpacing(6)

        b_ai = QPushButton("立即接入 AI API（下一步粘贴 Key 即可）")
        b_ai.setObjectName("primaryBtn")
        b_ai.setMinimumHeight(44)
        b_ai.clicked.connect(lambda: self._pick("ai"))

        b_local = QPushButton("先使用纯本地离线模式")
        b_local.setMinimumHeight(40)
        b_local.clicked.connect(lambda: self._pick("local"))

        b_keep = QPushButton("保持当前已有设置直接进入")
        b_keep.setObjectName("ghostBtn")
        b_keep.clicked.connect(lambda: self._pick("keep"))

        lay.addWidget(b_ai)
        lay.addWidget(b_local)
        lay.addWidget(b_keep)

    def _pick(self, choice: str):
        self.choice = choice
        self.choice_made.emit(choice)
        self.accept()

    def closeEvent(self, event):
        # 直接点右上角关闭视同“保持当前设置”
        self.choice_made.emit("keep")
        super().closeEvent(event)
