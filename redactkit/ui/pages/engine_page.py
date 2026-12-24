from __future__ import annotations

import threading

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QScrollArea, QSpinBox, QVBoxLayout, QWidget,
)

from ...core.ai_client import AI_PROVIDERS, AIClient, load_api_key, save_api_key
from ...core.has_client import HaSClient
from ...core.schemas import is_local_or_private_url
from ...core.settings import portable_root
from ..theme import DANGER, SUCCESS, TEXT_SEC, WARN


class EnginePage(QWidget):
    has_test_result = Signal(bool, str)
    ai_async_result = Signal(str, bool, object)

    def __init__(self, main_window):
        super().__init__(main_window)
        self.mw = main_window
        self._loading_key = False
        self.has_test_result.connect(self._on_has_result)
        self.ai_async_result.connect(self._on_ai_async_result)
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
        outer.setSpacing(12)

        header = QHBoxLayout()
        tcol = QVBoxLayout()
        t = QLabel("引擎与模型")
        t.setObjectName("pageTitle")
        s = QLabel("默认本地离线规则与 OCR；可选填入 Kimi / DeepSeek / GPT 或内网兼容 API 做 AI 语义与视觉识别")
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

        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.setSpacing(12)

        # ---- AI API Card ----
        c_ai, l_ai = self._card("AI 模型接口（OpenAI 兼容：Kimi / DeepSeek / GPT / 内网模型）")

        prow = QHBoxLayout()
        prow.addWidget(QLabel("服务商预设"))
        self.ai_provider = QComboBox()
        for pid, info in AI_PROVIDERS.items():
            self.ai_provider.addItem(info["name"], pid)
        self.ai_provider.currentIndexChanged.connect(self._on_provider_changed)
        prow.addWidget(self.ai_provider, 1)
        l_ai.addLayout(prow)

        self.ai_hint_label = QLabel()
        self.ai_hint_label.setObjectName("mutedLabel")
        self.ai_hint_label.setWordWrap(True)
        l_ai.addWidget(self.ai_hint_label)

        url_row = QHBoxLayout()
        url_row.addWidget(QLabel("Base URL"))
        self.ai_base_url = QLineEdit()
        self.ai_base_url.textChanged.connect(self._update_privacy_label)
        url_row.addWidget(self.ai_base_url, 1)
        l_ai.addLayout(url_row)

        key_row = QHBoxLayout()
        key_row.addWidget(QLabel("API Key"))
        self.ai_api_key = QLineEdit()
        self.ai_api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.ai_api_key.setPlaceholderText("本机 Ollama / 内网免 Key 服务可留空；云端服务填写平台 Key")
        self.ai_show_key = QPushButton("显示")
        self.ai_show_key.setObjectName("ghostBtn")
        self.ai_show_key.setCheckable(True)
        self.ai_show_key.toggled.connect(lambda on: self.ai_api_key.setEchoMode(QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password))
        self.ai_save_key = QPushButton("保存 Key")
        self.ai_save_key.clicked.connect(self._save_key_only)
        key_row.addWidget(self.ai_api_key, 1)
        key_row.addWidget(self.ai_show_key)
        key_row.addWidget(self.ai_save_key)
        l_ai.addLayout(key_row)

        key_note = QLabel("Key 保存在 Windows 凭据管理器（当前用户账户），不写入 config\\settings.json，也不会被上传到代码仓库。")
        key_note.setObjectName("mutedLabel")
        key_note.setStyleSheet("font-size: 11px; color: #7A859D;")
        l_ai.addWidget(key_note)

        model_row = QHBoxLayout()
        model_row.addWidget(QLabel("文本模型"))
        self.ai_model = QComboBox()
        self.ai_model.setEditable(True)
        model_row.addWidget(self.ai_model, 1)
        model_row.addWidget(QLabel("视觉模型"))
        self.ai_vision_model = QComboBox()
        self.ai_vision_model.setEditable(True)
        self.ai_vision_model.setPlaceholderText("可留空复用文本模型（需支持图像输入）")
        model_row.addWidget(self.ai_vision_model, 1)
        l_ai.addLayout(model_row)

        btn_row = QHBoxLayout()
        self.btn_fetch_models = QPushButton("拉取模型列表")
        self.btn_fetch_models.setObjectName("ghostBtn")
        self.btn_fetch_models.clicked.connect(self._fetch_models)
        self.btn_test_ai = QPushButton("测试 AI 文本连接")
        self.btn_test_ai.setObjectName("ghostBtn")
        self.btn_test_ai.clicked.connect(self._test_ai)
        self.ai_status = QLabel("未连接测试")
        self.ai_status.setObjectName("mutedLabel")
        self.ai_status.setWordWrap(True)
        btn_row.addWidget(self.btn_fetch_models)
        btn_row.addWidget(self.btn_test_ai)
        btn_row.addWidget(self.ai_status, 1)
        l_ai.addLayout(btn_row)

        toggles1 = QHBoxLayout()
        self.chk_use_ai_text = QCheckBox("启用 AI 文本语义 NER")
        self.chk_use_ai_vision = QCheckBox("启用 AI 视觉定位")
        toggles1.addWidget(self.chk_use_ai_text)
        toggles1.addWidget(self.chk_use_ai_vision)
        toggles1.addStretch(1)
        l_ai.addLayout(toggles1)

        toggles2 = QHBoxLayout()
        self.chk_ai_vision_all_pdf = QCheckBox("AI 视觉同时处理所有 PDF 页面（默认仅图片与扫描页，开启会增加费用）")
        self.chk_ai_use_proxy = QCheckBox("访问 API 走系统代理")
        toggles2.addWidget(self.chk_ai_vision_all_pdf)
        toggles2.addWidget(self.chk_ai_use_proxy)
        toggles2.addStretch(1)
        l_ai.addLayout(toggles2)

        vlabel_row = QHBoxLayout()
        vlabel_row.addWidget(QLabel("AI 视觉目标标签"))
        self.ai_vision_labels = QLineEdit("人脸,手写签名,身份证,银行卡,二维码")
        self.ai_vision_labels.setPlaceholderText("用逗号分隔，可填任意自定义视觉类别，如：印章,手写签名,屏幕")
        vlabel_row.addWidget(self.ai_vision_labels, 1)
        l_ai.addLayout(vlabel_row)

        adv_row = QHBoxLayout()
        adv_row.addWidget(QLabel("请求超时(秒)"))
        self.ai_timeout = QSpinBox()
        self.ai_timeout.setRange(10, 600)
        self.ai_timeout.setValue(60)
        adv_row.addWidget(self.ai_timeout)
        adv_row.addSpacing(16)
        adv_row.addWidget(QLabel("文本分块字数"))
        self.ai_chunk_chars = QSpinBox()
        self.ai_chunk_chars.setRange(500, 16000)
        self.ai_chunk_chars.setSingleStep(500)
        self.ai_chunk_chars.setValue(3000)
        adv_row.addWidget(self.ai_chunk_chars)
        adv_row.addStretch(1)
        l_ai.addLayout(adv_row)

        self.ai_privacy_label = QLabel()
        self.ai_privacy_label.setWordWrap(True)
        l_ai.addWidget(self.ai_privacy_label)
        lay.addWidget(c_ai)

        # ---- Text NER local/HaS Card ----
        c1, l1 = self._card("本地 / 上游 HaS 文本识别引擎（与 AI API 可叠加）")
        self.chk_rules = QCheckBox("启用本地规则引擎（正则 + 姓氏上下文 + 机构后缀 + 敏感词库，离线零依赖）")
        self.chk_rules.setChecked(True)
        l1.addWidget(self.chk_rules)

        self.chk_has = QCheckBox("启用上游 HaS Text 服务（连接 RedactionEverything 的 HaS vLLM 接口）")
        l1.addWidget(self.chk_has)

        row = QHBoxLayout()
        row.addWidget(QLabel("HaS 地址"))
        self.has_url = QLineEdit("http://127.0.0.1:8080/v1")
        row.addWidget(self.has_url, 1)
        row.addWidget(QLabel("模型名"))
        self.has_model = QLineEdit("HaS_Text")
        self.has_model.setFixedWidth(130)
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
        lay.addWidget(c1)

        # ---- OCR / Vision local Card ----
        c2, l2 = self._card("扫描件、OCR 与本地视觉识别（全部离线内置）")
        self.chk_ocr = QCheckBox("启用 OCR 文字识别（已内置 PP-OCRv4 离线模型，无需联网）")
        self.chk_redact_seals = QCheckBox("红色印章检测与遮盖（OpenCV 颜色与轮廓检测，含骑缝章/边缘章）")
        self.chk_blue_seal = QCheckBox("同时检测蓝色印章")
        self.chk_red_ink = QCheckBox("红墨抑制二次识别（涂白印章红墨后补检被公章压住的文字，找回漏检印刷体）")
        self.chk_face = QCheckBox("本地 YuNet 人脸检测遮盖（离线模型，约 230KB，CPU 运行）")
        self.chk_qr = QCheckBox("二维码区域定位遮盖（OpenCV 内置检测）")

        l2.addWidget(self.chk_ocr)
        r_seals = QHBoxLayout()
        r_seals.addWidget(self.chk_redact_seals)
        r_seals.addWidget(self.chk_blue_seal)
        r_seals.addStretch(1)
        l2.addLayout(r_seals)
        l2.addWidget(self.chk_red_ink)
        r_other = QHBoxLayout()
        r_other.addWidget(self.chk_face)
        r_other.addWidget(self.chk_qr)
        r_other.addStretch(1)
        l2.addLayout(r_other)

        perf_row = QHBoxLayout()
        perf_row.addWidget(QLabel("并发识别线程数"))
        self.scan_concurrency = QComboBox()
        for n in (1, 2, 3, 4):
            self.scan_concurrency.addItem(f"{n}（{'稳定省内存' if n == 1 else ('推荐' if n == 2 else '较快/更占内存')}）", n)
        perf_row.addWidget(self.scan_concurrency)
        perf_row.addSpacing(20)
        perf_row.addWidget(QLabel("成品平铺水印"))
        self.watermark_edit = QLineEdit()
        self.watermark_edit.setPlaceholderText("可选：脱敏后 PDF/图片上的半透明水印，留空不加")
        perf_row.addWidget(self.watermark_edit, 1)
        l2.addLayout(perf_row)
        lay.addWidget(c2)

        # ---- Privacy & portable Card ----
        c3, l3 = self._card("隐私边界与绿色便携说明")
        info = QLabel(
            f"• 配置保存位置：{portable_root() / 'config' / 'settings.json'}（随软件目录携带，不写注册表）\n"
            "• 原始文件只读不改：所有结果写入“输出目录”，同名冲突自动避让。\n"
            "• 纯本地模式完全离线：本地规则、OCR、红蓝印章、YuNet 人脸、二维码均在本地运行。\n"
            "• 开启 AI API 时，相关文字或页面图像会发送至你配置的 Base URL 服务端，请自行确认材料保密等级。"
        )
        info.setObjectName("mutedLabel")
        info.setWordWrap(True)
        l3.addWidget(info)
        lay.addWidget(c3)
        lay.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.viewport().setStyleSheet("background-color: transparent;")
        scroll.setWidget(content)
        outer.addWidget(scroll, 1)

        self._on_provider_changed(0)
        self._update_privacy_label()

    # ---- provider & AI handlers ----
    def _on_provider_changed(self, idx: int):
        pid = self.ai_provider.itemData(idx)
        info = AI_PROVIDERS.get(pid, AI_PROVIDERS["custom"])
        if not getattr(self, "_loading", False):
            self.ai_base_url.setText(info["base_url"])
            self.ai_model.clear()
            self.ai_model.addItems(info["text_models"])
            if info["text_models"]:
                self.ai_model.setCurrentText(info["text_models"][0])
            self.ai_vision_model.clear()
            self.ai_vision_model.addItems(info["vision_models"])
            if info["vision_models"]:
                self.ai_vision_model.setCurrentText(info["vision_models"][0])
            self._loading_key = True
            self.ai_api_key.setText(load_api_key(pid))
            self._loading_key = False
        self.ai_hint_label.setText(info["hint"])
        self._update_privacy_label()

    def _update_privacy_label(self):
        url = self.ai_base_url.text().strip()
        if is_local_or_private_url(url):
            self.ai_privacy_label.setText("● 隐私状态：当前为本地 / 局域网服务地址，原文文本与图片仅发送至该服务地址。")
            self.ai_privacy_label.setStyleSheet(f"color: {SUCCESS}; font-size: 12px;")
        else:
            self.ai_privacy_label.setText("▲ 云端外传提示：启用 AI 功能时，未脱敏的原文文本或页面图像会发送至该外部 API 地址。请勿用于涉密或禁止外传的案件卷宗。")
            self.ai_privacy_label.setStyleSheet(f"color: {WARN}; font-size: 12px; font-weight: 600;")

    def _save_key_only(self):
        pid = self.ai_provider.currentData() or "custom"
        save_api_key(pid, self.ai_api_key.text())
        self.mw.log("API Key 已安全写入 Windows 凭据管理器（未写入配置文件）")

    def _fetch_models(self):
        base = self.ai_base_url.text().strip()
        key = self.ai_api_key.text().strip()
        proxy = self.ai_use_proxy.isChecked()
        timeout = self.ai_timeout.value()
        self.btn_fetch_models.setDisabled(True)
        self.ai_status.setText("正在拉取模型列表…")

        def _run():
            c = AIClient(base, key, timeout=timeout, use_proxy=proxy)
            ok, ids, msg = c.list_models()
            self.ai_async_result.emit("models", ok, (ids, msg))

        threading.Thread(target=_run, daemon=True).start()

    def _test_ai(self):
        self._save_key_only()
        base = self.ai_base_url.text().strip()
        key = self.ai_api_key.text().strip()
        model = self.ai_model.currentText().strip()
        proxy = self.ai_use_proxy.isChecked()
        timeout = self.ai_timeout.value()
        retries = 1
        self.btn_test_ai.setDisabled(True)
        self.ai_status.setText("正在测试 AI 对话接口…")

        def _run():
            c = AIClient(base, key, model=model, timeout=timeout, max_retries=retries, use_proxy=proxy)
            ok, msg = c.test_connection(model=model)
            self.ai_async_result.emit("test", ok, msg)

        threading.Thread(target=_run, daemon=True).start()

    def _on_ai_async_result(self, op: str, ok: bool, payload):
        if op == "models":
            self.btn_fetch_models.setDisabled(False)
            ids, msg = payload
            self.ai_status.setText(msg)
            self.ai_status.setStyleSheet(f"color: {SUCCESS if ok else DANGER}; font-size: 12px;")
            if ok and ids:
                cur_t, cur_v = self.ai_model.currentText(), self.ai_vision_model.currentText()
                self.ai_model.clear()
                self.ai_model.addItems(ids)
                self.ai_model.setCurrentText(cur_t if cur_t else ids[0])
                self.ai_vision_model.clear()
                self.ai_vision_model.addItems(ids)
                self.ai_vision_model.setCurrentText(cur_v if cur_v else (ids[0] if ids else ""))
                self.mw.log(f"AI 模型列表拉取成功：{msg}")
        elif op == "test":
            self.btn_test_ai.setDisabled(False)
            self.ai_status.setText(str(payload))
            self.ai_status.setStyleSheet(f"color: {SUCCESS if ok else DANGER}; font-size: 12px;")
            self.mw.log(f"AI 连接测试：{payload}", "INFO" if ok else "WARN")

    # ---- HaS ----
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

    def _save(self):
        self.save_to_settings(self.mw.settings)
        self.mw.save_settings()
        self._save_key_only()
        self.mw.log("引擎设置已保存")

    def load_from_settings(self, s: dict):
        self._loading = True
        pidx = self.ai_provider.findData(s.get("ai_provider", "kimi"))
        self.ai_provider.setCurrentIndex(max(0, pidx))
        self._loading = False
        # 先触发一次 provider 默认填充，再用保存值覆盖
        self._on_provider_changed(self.ai_provider.currentIndex())

        self.ai_base_url.setText(s.get("ai_base_url", self.ai_base_url.text()))
        pid = self.ai_provider.currentData() or "custom"
        self._loading_key = True
        self.ai_api_key.setText(s.get("ai_api_key") or load_api_key(pid))
        self._loading_key = False

        for combo, val in ((self.ai_model, s.get("ai_model", "")), (self.ai_vision_model, s.get("ai_vision_model", ""))):
            if val and combo.findText(val) < 0:
                combo.addItem(val)
            combo.setCurrentText(val or "")

        self.chk_use_ai_text.setChecked(bool(s.get("use_ai_text", False)))
        self.chk_use_ai_vision.setChecked(bool(s.get("use_ai_vision", False)))
        self.chk_ai_vision_all_pdf.setChecked(bool(s.get("ai_vision_all_pdf", False)))
        self.chk_ai_use_proxy.setChecked(bool(s.get("ai_use_proxy", False)))
        self.ai_timeout.setValue(int(s.get("ai_timeout", 60)))
        self.ai_chunk_chars.setValue(int(s.get("ai_chunk_chars", 3000)))
        labels = s.get("ai_vision_labels", ["人脸", "手写签名", "身份证", "银行卡", "二维码"])
        self.ai_vision_labels.setText("，".join(labels) if isinstance(labels, list) else str(labels))

        self.chk_rules.setChecked(s.get("use_rules", True))
        self.chk_has.setChecked(s.get("use_has", False))
        self.has_url.setText(s.get("has_base_url", "http://127.0.0.1:8080/v1"))
        self.has_model.setText(s.get("has_model", "HaS_Text"))
        self.chk_ocr.setChecked(s.get("ocr_enabled", True))
        self.chk_redact_seals.setChecked(s.get("redact_seals", True))
        self.chk_blue_seal.setChecked(s.get("blue_seal_enabled", True))
        self.chk_red_ink.setChecked(s.get("red_ink_suppress", True))
        self.chk_face.setChecked(s.get("face_detect_enabled", False))
        self.chk_qr.setChecked(s.get("qr_detect_enabled", False))
        cidx = self.scan_concurrency.findData(int(s.get("scan_concurrency", 2)))
        self.scan_concurrency.setCurrentIndex(max(0, cidx))
        self.watermark_edit.setText(s.get("watermark_text", ""))
        self._update_privacy_label()

    def save_to_settings(self, s: dict):
        s["ai_provider"] = self.ai_provider.currentData() or "custom"
        s["ai_base_url"] = self.ai_base_url.text().strip()
        s["ai_model"] = self.ai_model.currentText().strip()
        s["ai_vision_model"] = self.ai_vision_model.currentText().strip()
        s["use_ai_text"] = self.chk_use_ai_text.isChecked()
        s["use_ai_vision"] = self.chk_use_ai_vision.isChecked()
        s["ai_vision_all_pdf"] = self.chk_ai_vision_all_pdf.isChecked()
        s["ai_use_proxy"] = self.ai_use_proxy.isChecked()
        s["ai_timeout"] = self.ai_timeout.value()
        s["ai_chunk_chars"] = self.ai_chunk_chars.value()
        raw_labels = self.ai_vision_labels.text().replace("，", ",")
        s["ai_vision_labels"] = [l.strip() for l in raw_labels.split(",") if l.strip()]

        # Key 只进凭据管理器，写入 settings 字典前绝不落盘（SettingsStore.save 也会过滤）
        save_api_key(s["ai_provider"], self.ai_api_key.text())

        s["use_rules"] = self.chk_rules.isChecked()
        s["use_has"] = self.chk_has.isChecked()
        s["has_base_url"] = self.has_url.text().strip() or "http://127.0.0.1:8080/v1"
        s["has_model"] = self.has_model.text().strip() or "HaS_Text"
        s["ocr_enabled"] = self.chk_ocr.isChecked()
        s["redact_seals"] = self.chk_redact_seals.isChecked()
        s["blue_seal_enabled"] = self.chk_blue_seal.isChecked()
        s["red_ink_suppress"] = self.chk_red_ink.isChecked()
        s["face_detect_enabled"] = self.chk_face.isChecked()
        s["qr_detect_enabled"] = self.chk_qr.isChecked()
        s["scan_concurrency"] = int(self.scan_concurrency.currentData() or 2)
        s["watermark_text"] = self.watermark_edit.text().strip()
