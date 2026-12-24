from __future__ import annotations

import threading

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget,
)

from ...core.has_client import HaSClient
from ...core.settings import portable_root
from ..theme import DANGER, SUCCESS, TEXT_SEC


class EnginePage(QWidget):
    has_test_result = Signal(bool, str)

    def __init__(self, main_window):
        super().__init__(main_window)
        self.mw = main_window
        self.has_test_result.connect(self._on_has_result)
        self._build_ui()

    def _card(self, title: str) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(10)
        t = QLabel(title)
        t.setObjectName("cardTitle")
        lay.addWidget(t)
        return card, lay

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 24, 28, 22)
        outer.setSpacing(14)

        header = QHBoxLayout()
        tcol = QVBoxLayout()
        t = QLabel("引擎与模型")
        t.setObjectName("pageTitle")
        s = QLabel("开箱即用的本地规则 + OCR 引擎，可选对接 RedactionEverything 的 HaS Text 语义模型")
        s.setObjectName("pageSub")
        tcol.addWidget(t)
        tcol.addWidget(s)
        header.addLayout(tcol)
        header.addStretch(1)
        b_save = QPushButton("保存引擎设置")
        b_save.setObjectName("primaryBtn")
        b_save.clicked.connect(self._save)
        header.addWidget(b_save)
        outer.addLayout(header)

        # Card 1: text NER engines
        c1, l1 = self._card("1. 文本识别引擎")
        self.chk_rules = QCheckBox("启用本地规则引擎（正则 + 姓氏上下文 + 机构后缀 + 敏感词库，离线零依赖）")
        self.chk_rules.setChecked(True)
        l1.addWidget(self.chk_rules)

        self.chk_has = QCheckBox("启用 HaS Text 语义 NER（连接本地 / 内网 RedactionEverything 模型服务，识别语义类标签）")
        l1.addWidget(self.chk_has)

        row = QHBoxLayout()
        row.addWidget(QLabel("HaS 服务地址"))
        self.has_url = QLineEdit("http://127.0.0.1:8080/v1")
        row.addWidget(self.has_url, 1)
        row.addWidget(QLabel("模型名"))
        self.has_model = QLineEdit("HaS_Text")
        self.has_model.setFixedWidth(150)
        row.addWidget(self.has_model)
        l1.addLayout(row)

        hrow = QHBoxLayout()
        self.btn_test_has = QPushButton("测试 HaS 连接")
        self.btn_test_has.setObjectName("ghostBtn")
        self.btn_test_has.clicked.connect(self._test_has)
        self.has_status = QLabel("未测试")
        self.has_status.setObjectName("mutedLabel")
        hrow.addWidget(self.btn_test_has)
        hrow.addWidget(self.has_status, 1)
        l1.addLayout(hrow)

        tip = QLabel("说明：上游 HaS Text 默认通过 vLLM 部署在 8080 端口（OpenAI 兼容 /v1/chat/completions）。本软件使用与上游完全一致的提示词模板与 Schema 标签；未部署模型时保持本地规则引擎开启即可离线使用。")
        tip.setObjectName("mutedLabel")
        tip.setWordWrap(True)
        l1.addWidget(tip)
        outer.addWidget(c1)

        # Card 2: OCR & visual
        c2, l2 = self._card("2. 扫描件、图片与印章识别")
        self.chk_ocr = QCheckBox("启用 OCR 文字识别（内置 RapidOCR / PP-OCR ONNX 模型，无需联网下载）")
        self.chk_ocr.setChecked(True)
        self.chk_seal = QCheckBox("启用红色印章检测与遮盖（OpenCV 红色墨迹 + 轮廓检测，覆盖公章、骑缝章、边缘章）")
        self.chk_seal.setChecked(True)
        l2.addWidget(self.chk_ocr)
        l2.addWidget(self.chk_seal)

        wrow = QHBoxLayout()
        wrow.addWidget(QLabel("成品平铺水印"))
        self.watermark_edit = QLineEdit()
        self.watermark_edit.setPlaceholderText("可选：脱敏后 PDF/图片上叠加的半透明水印文字，留空不加")
        wrow.addWidget(self.watermark_edit, 1)
        l2.addLayout(wrow)
        outer.addWidget(c2)

        # Card 3: privacy & portability
        c3, l3 = self._card("3. 隐私边界与绿色便携说明")
        info = QLabel(
            f"• 配置保存位置：{portable_root() / 'config' / 'settings.json'}（随软件目录携带，不写注册表）\n"
            "• 原始文件只读不改：所有结果写入“输出目录”，同名冲突自动避让；文本型 PDF 使用 MuPDF 物理移除文本后清理对象。\n"
            "• 完全离线可用：本地规则、OCR 模型、印章检测全部在本机运行；仅当您主动开启并配置 HaS 服务地址时才会向内网/本机模型服务发送文本。\n"
            "• 自定义 Schema：规则页中任何软语义类型（如诉讼请求、诊断、主诉等）需配合 HaS NER 获得最佳召回。"
        )
        info.setObjectName("mutedLabel")
        info.setWordWrap(True)
        l3.addWidget(info)
        outer.addWidget(c3)
        outer.addStretch(1)

    def _save(self):
        self.save_to_settings(self.mw.settings)
        self.mw.save_settings()
        self.mw.log("引擎设置已保存")

    def _test_has(self):
        url = self.has_url.text().strip()
        model = self.has_model.text().strip() or "HaS_Text"
        self.btn_test_has.setDisabled(True)
        self.has_status.setText("正在连接…")

        def _run():
            client = HaSClient(url, model)
            ok, msg = client.health()
            self.has_test_result.emit(ok, msg)

        threading.Thread(target=_run, daemon=True).start()

    def _on_has_result(self, ok: bool, msg: str):
        self.btn_test_has.setDisabled(False)
        self.has_status.setText(msg)
        self.has_status.setStyleSheet(f"color: {SUCCESS if ok else DANGER};")
        self.mw.log(f"HaS 连接测试：{msg}", "INFO" if ok else "WARN")

    def load_from_settings(self, s: dict):
        self.chk_rules.setChecked(s.get("use_rules", True))
        self.chk_has.setChecked(s.get("use_has", False))
        self.has_url.setText(s.get("has_base_url", "http://127.0.0.1:8080/v1"))
        self.has_model.setText(s.get("has_model", "HaS_Text"))
        self.chk_ocr.setChecked(s.get("ocr_enabled", True))
        self.chk_seal.setChecked(s.get("redact_seals", True))
        self.watermark_edit.setText(s.get("watermark_text", ""))

    def save_to_settings(self, s: dict):
        s["use_rules"] = self.chk_rules.isChecked()
        s["use_has"] = self.chk_has.isChecked()
        s["has_base_url"] = self.has_url.text().strip() or "http://127.0.0.1:8080/v1"
        s["has_model"] = self.has_model.text().strip() or "HaS_Text"
        s["ocr_enabled"] = self.chk_ocr.isChecked()
        s["redact_seals"] = self.chk_seal.isChecked()
        s["watermark_text"] = self.watermark_edit.text().strip()
