from __future__ import annotations

import threading

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QScrollArea, QSpinBox, QVBoxLayout, QWidget,
)

from ...core.ai_client import AI_PROVIDERS, AIClient, clean_api_key, key_diagnosis, load_api_key, save_api_key
from ...core.has_client import HaSClient
from ...core.schemas import is_local_or_private_url
from ...core.settings import ai_config_signature, portable_root
from ..widgets import CollapsibleCard
from ..theme import ACCENT, DANGER, SUCCESS, TEXT, TEXT_SEC, WARN


class EnginePage(QWidget):
    has_test_result = Signal(bool, str)
    ai_async_result = Signal(str, bool, object)
    ai_verified_changed = Signal(bool, str, str)
    auto_selected_result = Signal(bool, str, str, str)

    def __init__(self, main_window):
        super().__init__(main_window)
        self.mw = main_window
        self._loading_key = False
        self.has_test_result.connect(self._on_has_result)
        self.ai_async_result.connect(self._on_ai_async_result)
        self.auto_selected_result.connect(self._on_auto_selected)
        self._connect_flow_active = False
        self._last_test_sig = ""
        self._test_gen = 0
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
        t = QLabel("接入 AI")
        t.setObjectName("pageTitle")
        s = QLabel("填入大模型 API 后一键接入：由 AI 驱动敏感信息识别，本地规则与离线 OCR 作为补充兜底")
        s.setObjectName("pageSub")
        tcol.addWidget(t)
        tcol.addWidget(s)
        header.addLayout(tcol)
        header.addStretch(1)
        b_save = QPushButton("保存并一键接入 AI")
        b_save.setObjectName("primaryBtn")
        b_save.clicked.connect(self._connect_ai)
        header.addWidget(b_save)
        outer.addLayout(header)

        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.setSpacing(12)

        # ---- AI API Card（接入 AI 主流程） ----
        c_ai, l_ai = self._card("接入 AI 大模型（Kimi / DeepSeek / GPT / 内网兼容接口）")

        self.ai_link_banner = QLabel("○ 当前未接入 AI，正在使用本地离线规则 + OCR")
        self.ai_link_banner.setWordWrap(True)
        self.ai_link_banner.setStyleSheet(self._banner_style("neutral"))
        l_ai.addWidget(self.ai_link_banner)

        prow = QHBoxLayout()
        step1 = QLabel("第 1 步 · 选服务商")
        step1.setStyleSheet(f"color: {ACCENT}; font-weight: 700;")
        prow.addWidget(step1)
        self.ai_provider = QComboBox()
        for pid, info in AI_PROVIDERS.items():
            self.ai_provider.addItem(info["name"], pid)
        self.ai_provider.currentIndexChanged.connect(self._on_provider_changed)
        prow.addWidget(self.ai_provider, 1)
        self.btn_reset_models = QPushButton("恢复预设默认模型")
        self.btn_reset_models.setObjectName("ghostBtn")
        self.btn_reset_models.clicked.connect(self._restore_default_models)
        prow.addWidget(self.btn_reset_models)
        l_ai.addLayout(prow)

        self.ai_hint_label = QLabel()
        self.ai_hint_label.setObjectName("mutedLabel")
        self.ai_hint_label.setWordWrap(True)
        l_ai.addWidget(self.ai_hint_label)

        step2_lbl = QLabel("第 2 步 · 填 API Key（模型已按服务商自动配好默认值，可改）")
        step2_lbl.setStyleSheet(f"color: {ACCENT}; font-weight: 700; margin-top: 6px;")
        l_ai.addWidget(step2_lbl)

        url_row = QHBoxLayout()
        url_row.addWidget(QLabel("Base URL"))
        self.ai_base_url = QLineEdit()
        self.ai_base_url.textChanged.connect(self._update_privacy_label)
        self.ai_base_url.textChanged.connect(self._toggle_key_page_btn)
        self.ai_base_url.textChanged.connect(lambda: self._mark_unverified("接口地址已修改，需重新验证"))
        url_row.addWidget(self.ai_base_url, 1)
        l_ai.addLayout(url_row)

        key_row = QHBoxLayout()
        key_row.addWidget(QLabel("API Key"))
        self.ai_api_key = QLineEdit()
        self.ai_api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.ai_api_key.setPlaceholderText("本机 Ollama / 内网免 Key 服务可留空；云端服务填写平台 Key")
        self.ai_api_key.textChanged.connect(lambda: self._mark_unverified("API Key 已修改，需重新验证"))
        self.ai_show_key = QPushButton("显示")
        self.ai_show_key.setObjectName("ghostBtn")
        self.ai_show_key.setCheckable(True)
        self.ai_show_key.toggled.connect(lambda on: self.ai_api_key.setEchoMode(QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password))
        self.ai_open_key_page = QPushButton("申请 Key")
        self.ai_open_key_page.setObjectName("ghostBtn")
        self.ai_open_key_page.clicked.connect(self._open_key_page)
        key_row.addWidget(self.ai_api_key, 1)
        key_row.addWidget(self.ai_show_key)
        key_row.addWidget(self.ai_open_key_page)
        l_ai.addLayout(key_row)

        key_note = QLabel("Key 保存在 Windows 凭据管理器，不写入 config\\settings.json，也不会被上传到代码仓库。修改 URL / Key / 模型后状态会自动变为“待验证”，请重新测试或保存。")
        key_note.setObjectName("mutedLabel")
        key_note.setStyleSheet("font-size: 11px; color: #7A859D;")
        key_note.setWordWrap(True)
        l_ai.addWidget(key_note)

        model_row = QHBoxLayout()
        model_row.addWidget(QLabel("文本模型"))
        self.ai_model = QComboBox()
        self.ai_model.setEditable(True)
        self.ai_model.currentTextChanged.connect(lambda _: self._mark_unverified("文本模型已修改"))
        model_row.addWidget(self.ai_model, 1)
        model_row.addWidget(QLabel("视觉模型"))
        self.ai_vision_model = QComboBox()
        self.ai_vision_model.setEditable(True)
        self.ai_vision_model.setPlaceholderText("默认已按服务商配好支持图像输入的模型")
        self.ai_vision_model.currentTextChanged.connect(lambda _: self._mark_unverified("视觉模型已修改"))
        model_row.addWidget(self.ai_vision_model, 1)
        l_ai.addLayout(model_row)

        btn_row = QHBoxLayout()
        self.btn_fetch_models = QPushButton("拉取模型列表")
        self.btn_fetch_models.setObjectName("ghostBtn")
        self.btn_fetch_models.clicked.connect(self._fetch_models)
        self.btn_test_ai = QPushButton("测试文本模型")
        self.btn_test_ai.setObjectName("ghostBtn")
        self.btn_test_ai.clicked.connect(lambda: self._test_ai(target="text"))
        self.btn_test_vision = QPushButton("测试视觉模型")
        self.btn_test_vision.setObjectName("ghostBtn")
        self.btn_test_vision.clicked.connect(lambda: self._test_ai(target="vision"))
        self.ai_status = QLabel("未测试")
        self.ai_status.setObjectName("mutedLabel")
        self.ai_status.setWordWrap(True)
        btn_row.addWidget(self.btn_fetch_models)
        btn_row.addWidget(self.btn_test_ai)
        btn_row.addWidget(self.btn_test_vision)
        btn_row.addWidget(self.ai_status, 1)
        l_ai.addLayout(btn_row)

        # 第 3 步：一键接入
        step3_row = QHBoxLayout()
        step3_row.setSpacing(12)
        step3_lbl = QLabel("第 3 步 ·")
        step3_lbl.setStyleSheet(f"color: {ACCENT}; font-weight: 700;")
        step3_row.addWidget(step3_lbl)
        self.btn_connect_ai = QPushButton("一键接入 AI（自动选最快模型）")
        self.btn_connect_ai.setObjectName("primaryBtn")
        self.btn_connect_ai.setMinimumHeight(44)
        self.btn_connect_ai.setStyleSheet("font-size: 14px; font-weight: 700; padding: 10px 24px;")
        self.btn_connect_ai.clicked.connect(self._connect_ai)
        step3_row.addWidget(self.btn_connect_ai)

        self.btn_local_only = QPushButton("切换为纯本地离线模式")
        self.btn_local_only.setObjectName("ghostBtn")
        self.btn_local_only.setMinimumHeight(44)
        self.btn_local_only.clicked.connect(self._use_local_only)
        step3_row.addWidget(self.btn_local_only)
        step3_row.addStretch(1)
        l_ai.addLayout(step3_row)

        step3_note = QLabel("点「一键接入 AI」后软件自动读取你的 Key 能用的模型并挑选最快的，自动测试连接并开启 AI 文本脱敏（本地规则辅助兜底）。")
        step3_note.setObjectName("mutedLabel")
        step3_note.setWordWrap(True)
        step3_note.setStyleSheet("font-size: 11px; color: #8A95AC;")
        l_ai.addWidget(step3_note)

        # 主界面只保留一个必要可选项：是否同时识别图片里的视觉目标；其余全部收进折叠高级区
        self.chk_use_ai_text = QCheckBox("启用 AI 文本语义识别")
        self.chk_use_ai_text.setVisible(False)  # 由「一键接入 AI」与服务商配置直接控制，减少客户勾选项
        self.chk_use_ai_text.toggled.connect(self._on_ai_toggle)

        self.chk_use_ai_vision = QCheckBox("同时启用 AI 视觉目标识别（识别人脸、手写签名等，需视觉模型支持，按量计费）")
        self.chk_use_ai_vision.toggled.connect(self._on_ai_toggle)
        l_ai.addWidget(self.chk_use_ai_vision)

        self.ai_privacy_label = QLabel()
        self.ai_privacy_label.setWordWrap(True)
        l_ai.addWidget(self.ai_privacy_label)
        lay.addWidget(c_ai)

        # ---- 默认折叠的高级参数与本地选项 ----
        adv_widget = QWidget()
        adv_w_lay = QVBoxLayout(adv_widget)
        adv_w_lay.setContentsMargins(4, 4, 4, 4)
        adv_w_lay.setSpacing(12)

        adv_ai_card, aai = self._card("AI 高级参数")
        self.chk_ai_vision_all_pdf = QCheckBox("AI 视觉同时处理所有 PDF 页面（默认仅图片与扫描页，开启会增加费用）")
        self.chk_ai_use_proxy = QCheckBox("访问 API 走系统代理")
        self.chk_ai_consent = QCheckBox("我知晓并同意向所配置的 AI API 发送未脱敏原文文本/图片")
        aai.addWidget(self.chk_ai_vision_all_pdf)
        r_t2 = QHBoxLayout()
        r_t2.addWidget(self.chk_ai_use_proxy)
        r_t2.addWidget(self.chk_ai_consent)
        r_t2.addStretch(1)
        aai.addLayout(r_t2)

        vlabel_row = QHBoxLayout()
        vlabel_row.addWidget(QLabel("AI 视觉标签"))
        self.ai_vision_labels = QLineEdit("人脸,手写签名,身份证,银行卡,二维码")
        vlabel_row.addWidget(self.ai_vision_labels, 1)
        aai.addLayout(vlabel_row)

        adv_row = QHBoxLayout()
        adv_row.addWidget(QLabel("超时(秒)"))
        self.ai_timeout = QSpinBox()
        self.ai_timeout.setRange(10, 600)
        self.ai_timeout.setValue(60)
        adv_row.addWidget(self.ai_timeout)
        adv_row.addSpacing(16)
        adv_row.addWidget(QLabel("分块字数"))
        self.ai_chunk_chars = QSpinBox()
        self.ai_chunk_chars.setRange(500, 16000)
        self.ai_chunk_chars.setSingleStep(500)
        self.ai_chunk_chars.setValue(3000)
        adv_row.addWidget(self.ai_chunk_chars)
        adv_row.addStretch(1)
        aai.addLayout(adv_row)
        adv_w_lay.addWidget(adv_ai_card)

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
        adv_w_lay.addWidget(c1)

        # ---- OCR / Vision local Card（收入高级折叠面板） ----
        c2, l2 = self._card("本地扫描件与印章/视觉检测选项")
        self.chk_ocr = QCheckBox("启用 OCR 文字识别（已内置 PP-OCRv4 离线模型，无需联网）")
        self.chk_redact_seals = QCheckBox("红色印章检测与遮盖（OpenCV 颜色与轮廓检测，含骑缝章/边缘章）")
        self.chk_blue_seal = QCheckBox("同时检测蓝色印章")
        self.chk_red_ink = QCheckBox("红墨抑制二次识别（仅对有红墨的页面自动补检被公章压住的文字）")
        self.chk_face = QCheckBox("本地 YuNet 人脸检测遮盖（离线模型，CPU 运行）")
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
        adv_w_lay.addWidget(c2)

        self.collapsible_adv = CollapsibleCard(
            "高级设置与本地识别参数",
            adv_widget,
            hint="默认已配好：超时 60s、OCR 开启、印章检测开启；一般无需展开",
            expanded=False,
        )
        lay.addWidget(self.collapsible_adv)

        c3, l3 = self._card("使用说明与隐私提示")
        info = QLabel(
            f"• 配置保存位置：{portable_root() / 'config' / 'settings.json'}（随软件目录携带，不写注册表）\n"
            "• 原始文件只读不改：所有结果写入“输出目录”，同名冲突自动避让。\n"
            "• 纯本地模式完全离线：本地规则、OCR、红蓝印章、YuNet 人脸、二维码均在本地运行。\n"
            "• AI 接口若中途连接失败或鉴权报错，本批次会自动熔断剩余的 AI 请求，改用本地离线引擎把文件正常跑完，并在日志中注明原因。"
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

    # ---- banner styling ----
    @staticmethod
    def _banner_style(kind: str) -> str:
        styles = {
            "ok": ("rgba(59, 167, 118, 0.16)", "#3BA776", "#5EE3A5"),
            "err": ("rgba(229, 83, 75, 0.14)", "#E5534B", "#FF8A83"),
            "warn": ("rgba(210, 153, 34, 0.14)", "#D29922", "#F3C45E"),
            "run": ("rgba(77, 107, 254, 0.15)", "#4D6BFE", "#8FA4FF"),
            "neutral": ("#151B28", "#283248", "#98A2B8"),
        }
        bg, border, fg = styles.get(kind, styles["neutral"])
        return f"background-color: {bg}; border: 1px solid {border}; color: {fg}; border-radius: 8px; padding: 10px 14px; font-weight: 600; font-size: 13px;"

    def set_link_banner(self, kind: str, text: str):
        self.ai_link_banner.setStyleSheet(self._banner_style(kind))
        self.ai_link_banner.setText(text)

    def current_signature(self) -> str:
        return "|".join([
            str(self.ai_provider.currentData() or "custom"),
            self.ai_base_url.text().strip().rstrip("/"),
            self.ai_model.currentText().strip(),
            self.ai_vision_model.currentText().strip() or self.ai_model.currentText().strip(),
        ])

    def _mark_unverified(self, reason: str = ""):
        if getattr(self, "_loading", False):
            return
        s = self.mw.settings
        s["ai_verified"] = False
        s["ai_verified_sig"] = ""
        ai_on = self.chk_use_ai_text.isChecked() or self.chk_use_ai_vision.isChecked()
        if not ai_on:
            self.set_link_banner("neutral", "○ 当前未启用 AI 接口（开关未勾选），使用本地离线引擎")
        else:
            self.set_link_banner("warn", f"▲ AI 功能已勾选，但尚未验证连通（{reason or '请点击测试文本/测试视觉，或保存设置自动检测'}）")
        if hasattr(self.mw, "refresh_ai_status"):
            self.mw.refresh_ai_status()

    def _on_ai_toggle(self, checked: bool):
        if getattr(self, "_loading", False):
            return
        self.save_to_settings(self.mw.settings, skip_key_write=True)
        self._mark_unverified("已切换 AI 开关，正在自动检测…")
        if checked or self.chk_use_ai_text.isChecked() or self.chk_use_ai_vision.isChecked():
            self.save_api_key_current()
            QTimer.singleShot(250, self._auto_verify)
        else:
            self.set_link_banner("neutral", "○ 当前未启用 AI 接口（开关未勾选），使用本地离线引擎")

    def schedule_initial_check(self):
        """启动后自动验证已开启的 AI 配置，让打开软件就能看到“已接入/未连通”。"""
        if self.chk_use_ai_text.isChecked() or self.chk_use_ai_vision.isChecked():
            self.set_link_banner("run", "● 正在自动检测已配置的 AI 接口连通性…")
            QTimer.singleShot(600, self._auto_verify)

    def _auto_verify(self):
        if self._loading_key:
            return
        self.save_api_key_current()
        self._test_ai(target="auto")

    def _restore_default_models(self):
        pid = self.ai_provider.currentData() or "custom"
        info = AI_PROVIDERS.get(pid, AI_PROVIDERS["custom"])
        self.ai_base_url.setText(info["base_url"])
        self.ai_model.setCurrentText(info.get("default_model", ""))
        self.ai_vision_model.setCurrentText(info.get("default_vision", ""))
        self.mw.log(f"已恢复 {info['name']} 推荐默认模型：文本 {info.get('default_model')}，视觉 {info.get('default_vision')}")

    def _open_key_page(self):
        pid = self.ai_provider.currentData() or "custom"
        url = AI_PROVIDERS.get(pid, {}).get("key_page", "")
        if url:
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices
            QDesktopServices.openUrl(QUrl(url))
            self.mw.log(f"已在浏览器打开官方 API Key 管理页：{url}（请在此创建「开放平台 API Key」，而非 Kimi Code 会员订阅 Key）")

    def save_api_key_current(self):
        pid = self.ai_provider.currentData() or "custom"
        cleaned = clean_api_key(self.ai_api_key.text())
        if self.ai_api_key.text() != cleaned:
            self.ai_api_key.blockSignals(True)
            self.ai_api_key.setText(cleaned)
            self.ai_api_key.blockSignals(False)
        save_api_key(pid, cleaned)

    # ---- provider & AI handlers ----
    def _on_provider_changed(self, idx: int):
        pid = self.ai_provider.itemData(idx)
        info = AI_PROVIDERS.get(pid, AI_PROVIDERS["custom"])
        if not getattr(self, "_loading", False):
            self.ai_base_url.blockSignals(True)
            self.ai_base_url.setText(info["base_url"])
            self.ai_base_url.blockSignals(False)

            self.ai_model.blockSignals(True)
            self.ai_model.clear()
            self.ai_model.addItems(info["text_models"])
            self.ai_model.setCurrentText(info.get("default_model", info["text_models"][0] if info["text_models"] else ""))
            self.ai_model.blockSignals(False)

            self.ai_vision_model.blockSignals(True)
            self.ai_vision_model.clear()
            self.ai_vision_model.addItems(info["vision_models"])
            self.ai_vision_model.setCurrentText(info.get("default_vision", ""))
            self.ai_vision_model.blockSignals(False)

            self._loading_key = True
            self.ai_api_key.blockSignals(True)
            self.ai_api_key.setText(load_api_key(pid))
            self.ai_api_key.blockSignals(False)
            self._loading_key = False

        self.ai_hint_label.setText(info["hint"])
        self._update_privacy_label()
        self._toggle_key_page_btn()
        if not getattr(self, "_loading", False):
            self._mark_unverified("已切换服务商预设，默认模型已自动填好，请测试或保存后自动验证")

    def _toggle_key_page_btn(self, *_):
        if hasattr(self, "ai_open_key_page"):
            pid = self.ai_provider.currentData() or "custom"
            self.ai_open_key_page.setEnabled(bool(AI_PROVIDERS.get(pid, {}).get("key_page")))

    def _update_privacy_label(self):
        url = self.ai_base_url.text().strip()
        if is_local_or_private_url(url):
            self.ai_privacy_label.setText("● 隐私状态：当前为本地 / 局域网服务地址，原文文本与图片仅发送至该服务地址。")
            self.ai_privacy_label.setStyleSheet(f"color: {SUCCESS}; font-size: 12px;")
        else:
            self.ai_privacy_label.setText("▲ 云端外传提示：启用 AI 功能时，未脱敏的原文文本或页面图像会发送至该外部 API 地址。请勿用于涉密或禁止外传的案件卷宗。")
            self.ai_privacy_label.setStyleSheet(f"color: {WARN}; font-size: 12px; font-weight: 600;")

    def _save_key_only(self):
        self.save_api_key_current()
        self.mw.log("API Key 已安全写入 Windows 凭据管理器（未写入配置文件）")

    def _fetch_models(self):
        base = self.ai_base_url.text().strip()
        key = self.ai_api_key.text().strip()
        proxy = self.chk_ai_use_proxy.isChecked()
        timeout = self.ai_timeout.value()
        self.btn_fetch_models.setDisabled(True)
        self.ai_status.setText("正在拉取模型列表…")

        def _run():
            c = AIClient(base, key, timeout=timeout, use_proxy=proxy)
            ok, ids, msg = c.list_models()
            self.ai_async_result.emit("models", ok, (ids, msg))

        threading.Thread(target=_run, daemon=True).start()

    def _test_ai(self, target: str = "text"):
        self.save_api_key_current()
        base = self.ai_base_url.text().strip()
        key = clean_api_key(self.ai_api_key.text())
        t_model = self.ai_model.currentText().strip()
        v_model = (self.ai_vision_model.currentText().strip() or t_model)
        proxy = self.chk_ai_use_proxy.isChecked()
        want_text = self.chk_use_ai_text.isChecked()
        want_vision = self.chk_use_ai_vision.isChecked()
        timeout = min(45, self.ai_timeout.value()) if target == "auto" else self.ai_timeout.value()
        sig = self.current_signature()
        self._last_test_sig = sig
        self._test_gen += 1
        gen = self._test_gen

        self.btn_test_ai.setDisabled(True)
        self.btn_test_vision.setDisabled(True)
        self.ai_status.setText("正在检测…")

        label_prefix = {
            "text": f"正在测试文本模型 {t_model}…",
            "vision": f"正在测试视觉模型 {v_model}…",
            "auto": "正在自动检测 AI 文本/视觉接口…",
        }.get(target, "正在检测…")
        self.set_link_banner("run", f"● {label_prefix}")

        def _run():
            c = AIClient(base, key, model=t_model, timeout=timeout, max_retries=1, use_proxy=proxy)
            if target == "text":
                ok, msg = c.test_connection(model=t_model)
                self.ai_async_result.emit("test", ok, (gen, sig, msg, "text"))
            elif target == "vision":
                ok, msg = c.test_vision_connection(vision_model=v_model)
                self.ai_async_result.emit("test", ok, (gen, sig, msg, "vision"))
            else:
                # auto：按已勾选的类型分别测试；仅启用视觉时不测文本
                t_ok = None
                t_msg = ""
                v_ok = None
                v_msg = ""
                if want_text:
                    t_ok, t_msg = c.test_connection(model=t_model)
                if want_vision:
                    cv = AIClient(base, key, model=v_model, timeout=timeout, max_retries=1, use_proxy=proxy)
                    v_ok, v_msg = cv.test_vision_connection(vision_model=v_model)
                ok_all = (t_ok is not False) and (v_ok is not False) and (t_ok is True or v_ok is True)
                msgs = []
                if t_ok is not None:
                    msgs.append(f"文本[{t_model}]：{t_msg}")
                if v_ok is not None:
                    msgs.append(f"视觉[{v_model}]：{v_msg}")
                self.ai_async_result.emit("test", ok_all, (gen, sig, "；".join(msgs), "auto"))

        threading.Thread(target=_run, daemon=True).start()

    def _on_ai_async_result(self, op: str, ok: bool, payload):
        if op == "models":
            self.btn_fetch_models.setDisabled(False)
            ids, msg = payload
            self.ai_status.setText(msg)
            self.ai_status.setStyleSheet(f"color: {SUCCESS if ok else DANGER}; font-size: 12px;")
            if ok and ids:
                cur_t, cur_v = self.ai_model.currentText(), self.ai_vision_model.currentText()
                self.ai_model.blockSignals(True)
                self.ai_model.clear()
                self.ai_model.addItems(ids)
                self.ai_model.setCurrentText(cur_t if cur_t else ids[0])
                self.ai_model.blockSignals(False)
                self.ai_vision_model.blockSignals(True)
                self.ai_vision_model.clear()
                self.ai_vision_model.addItems(ids)
                self.ai_vision_model.setCurrentText(cur_v if cur_v else (ids[0] if ids else ""))
                self.ai_vision_model.blockSignals(False)
                self.mw.log(f"AI 模型列表拉取成功：{msg}")
        elif op == "test":
            self.btn_test_ai.setDisabled(False)
            self.btn_test_vision.setDisabled(False)
            self.btn_connect_ai.setDisabled(False)
            self.btn_connect_ai.setText("一键接入 AI（自动选最快模型）")
            gen, sig, msg, target_kind = payload
            if gen != self._test_gen:
                return  # 旧请求结果忽略
            self.ai_status.setText(msg)
            self.ai_status.setStyleSheet(f"color: {SUCCESS if ok else DANGER}; font-size: 12px;")

            pname = AI_PROVIDERS.get(self.ai_provider.currentData(), {}).get("name", self.ai_provider.currentData())
            from_connect = bool(self._connect_flow_active)
            self._connect_flow_active = False
            if ok:
                if from_connect:
                    self.set_link_banner("ok", f"✔ AI 已接入成功，已开启智能法律脱敏！\n自动为你选定的最快模型：{self.ai_model.currentText()}（本地规则与高速正则同步辅助识别）\n详情：{msg}\n即将自动返回「批量脱敏」页，直接拖入文件即可开始…")
                else:
                    self.set_link_banner("ok", f"● AI 已接入并验证连通！服务商：{pname}\n文本模型：{self.ai_model.currentText()}　｜　视觉模型：{self.ai_vision_model.currentText() or self.ai_model.currentText()}\n详情：{msg}")
                self.mw.settings["ai_verified"] = True
                self.mw.settings["ai_verified_sig"] = self.current_signature()
                self.mw.settings["ai_verified_note"] = msg
            else:
                self.set_link_banner("err", self._build_friendly_error(msg, pname))
                self.mw.settings["ai_verified"] = False
                self.mw.settings["ai_verified_sig"] = self.current_signature()
                self.mw.settings["ai_verified_note"] = msg
            self.mw.save_settings()
            if hasattr(self.mw, "refresh_ai_status"):
                self.mw.refresh_ai_status()
            self.ai_verified_changed.emit(ok, msg, self.current_signature())
            if ok and from_connect:
                QTimer.singleShot(1100, lambda: self.mw.switch_page(0))

    def _build_friendly_error(self, msg: str, pname: str) -> str:
        m = msg or ""
        key = clean_api_key(self.ai_api_key.text())
        base_url = self.ai_base_url.text().strip()
        if "401" in m or "Invalid Authentication" in m or "invalid_api_key" in m:
            lines = [
                f"✕ 已连上 {pname} 服务器，但鉴权未通过（HTTP 401：API Key 无效或与当前接口地址不匹配）",
                "· 软件请求已正常送达，问题出在 API Key 本身（还没轮到检查模型名，因此不是模型问题）。",
            ]
            kd = key_diagnosis(key, base_url)
            if kd:
                lines.append(kd)
            lines.append("建议排查：")
            lines.append(f"1. 点上方「获取 Key 页面」直达官方 API Key 管理页，重新创建一个【开放平台 API Key】再粘贴测试；")
            if "moonshot" in base_url:
                lines.append("2. 注意区分：Kimi Code 会员订阅页（kimi.com 订阅控制台）的 Key 与按量计费的开放平台 Key 是两套独立体系，不能混用。")
                lines.append("3. 也可切换服务商下拉框改用 DeepSeek（deepseek-flash，国内直连稳定、便宜）测试。")
            else:
                lines.append("2. 确认 Key 复制完整、没有过期或欠费，或点击「拉取模型列表」看是否能返回模型。")
            return "\n".join(lines)
        short = m if len(m) <= 320 else m[:320] + "…"
        return (
            f"✕ AI 接口未连通（未通过测试不影响软件运行，批量脱敏时会自动回退本地规则完成）\n"
            f"原因：{short}\n"
            f"建议：检查 Base URL 是否正确、模型名是否填对（点“恢复预设默认模型”可一键还原）、网络或代理是否可达。"
        )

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

    def _connect_ai(self):
        """一键接入：后台自动读取该 Key 可用模型列表 -> 自动挑选最快模型 -> 保存并测试文本连接。"""
        try:
            pid = self.ai_provider.currentData() or "custom"
            base = self.ai_base_url.text().strip()
            key = clean_api_key(self.ai_api_key.text())
            if not base:
                self.set_link_banner("warn", "请先填写 Base URL（选择服务商会自动填好）。")
                return
            proxy = self.chk_ai_use_proxy.isChecked()
            self.save_api_key_current()
            self.btn_connect_ai.setDisabled(True)
            self.btn_connect_ai.setText("正在自动选模型并接入…")
            self._connect_flow_active = True
            self.set_link_banner("run", "● 正在读取你这个 Key 实际可用的模型列表，并自动挑选最快非推理模型…")
            self.mw.log(f"开始一键接入 AI（{self.ai_provider.currentText()}）：自动匹配模型与连接测试")

            def _worker():
                try:
                    client = AIClient(base, key, timeout=25, use_proxy=proxy)
                    tm, vm, info = client.auto_select_models(pid)
                    self.auto_selected_result.emit(True, tm, vm, info)
                except Exception as exc:
                    self.auto_selected_result.emit(False, "", "", str(exc))

            threading.Thread(target=_worker, daemon=True).start()
        except Exception as exc:
            self.btn_connect_ai.setDisabled(False)
            self.btn_connect_ai.setText("一键接入 AI（自动选最快模型）")
            self._connect_flow_active = False
            self.set_link_banner("err", f"✕ 接入过程异常：{exc}")

    def _on_auto_selected(self, ok: bool, text_model: str, vision_model: str, info: str):
        if not ok:
            self.btn_connect_ai.setDisabled(False)
            self.btn_connect_ai.setText("一键接入 AI（自动选最快模型）")
            self._connect_flow_active = False
            self.set_link_banner("err", self._build_friendly_error(info, self.ai_provider.currentText()))
            return

        self.ai_model.blockSignals(True)
        self.ai_vision_model.blockSignals(True)
        if self.ai_model.findText(text_model) < 0:
            self.ai_model.addItem(text_model)
        self.ai_model.setCurrentText(text_model)
        if self.ai_vision_model.findText(vision_model) < 0:
            self.ai_vision_model.addItem(vision_model)
        self.ai_vision_model.setCurrentText(vision_model)
        self.ai_model.blockSignals(False)
        self.ai_vision_model.blockSignals(False)
        self.mw.log(f"自动选模完成：文本={text_model}，视觉={vision_model}（{info}）")

        self.chk_use_ai_text.setChecked(True)
        self.chk_rules.setChecked(True)
        s = self.mw.settings
        self.save_to_settings(s)
        s["ai_privacy_consent"] = True
        self.chk_ai_consent.setChecked(True)
        self.mw.save_settings()
        self.mw.refresh_ai_status()
        self.set_link_banner("run", f"● 已为你选定最快模型 {text_model}，正在发送测试请求确认连通…")
        self._test_ai(target="text")

    def _use_local_only(self):
        self.chk_use_ai_text.setChecked(False)
        self.chk_use_ai_vision.setChecked(False)
        self.save_to_settings(self.mw.settings)
        self.mw.save_settings()
        self.set_link_banner("neutral", "○ 已切换为纯本地离线模式（规则 + PP-OCRv4 + 本地视觉检测，不调用任何外部 AI）")
        self.mw.log("已切换为纯本地离线脱敏模式")
        if hasattr(self.mw, "refresh_ai_status"):
            self.mw.refresh_ai_status()

    def _save(self):
        self._connect_ai()

    # ---- settings load / save ----
    def load_from_settings(self, s: dict):
        self._loading = True
        pidx = self.ai_provider.findData(s.get("ai_provider", "kimi"))
        self.ai_provider.setCurrentIndex(max(0, pidx))
        self._on_provider_changed(self.ai_provider.currentIndex())
        self._loading = False

        self.ai_base_url.blockSignals(True)
        self.ai_base_url.setText(s.get("ai_base_url", self.ai_base_url.text()))
        self.ai_base_url.blockSignals(False)
        pid = self.ai_provider.currentData() or "custom"
        self._loading_key = True
        self.ai_api_key.blockSignals(True)
        self.ai_api_key.setText(s.get("ai_api_key") or load_api_key(pid))
        self.ai_api_key.blockSignals(False)
        self._loading_key = False

        for combo, val in ((self.ai_model, s.get("ai_model", "")), (self.ai_vision_model, s.get("ai_vision_model", ""))):
            combo.blockSignals(True)
            if val and combo.findText(val) < 0:
                combo.addItem(val)
            combo.setCurrentText(val or "")
            combo.blockSignals(False)

        self.chk_use_ai_text.setChecked(bool(s.get("use_ai_text", False)))
        self.chk_use_ai_vision.setChecked(bool(s.get("use_ai_vision", False)))
        self.chk_ai_vision_all_pdf.setChecked(bool(s.get("ai_vision_all_pdf", False)))
        self.chk_ai_use_proxy.setChecked(bool(s.get("ai_use_proxy", False)))
        self.ai_timeout.setValue(int(s.get("ai_timeout", 60)))
        self.ai_chunk_chars.setValue(int(s.get("ai_chunk_chars", 3000)))
        labels = s.get("ai_vision_labels", ["人脸", "手写签名", "身份证", "银行卡", "二维码"])
        self.ai_vision_labels.setText("，".join(labels) if isinstance(labels, list) else str(labels))
        self.chk_ai_consent.setChecked(bool(s.get("ai_privacy_consent", False)))

        # 恢复已保存的验证状态展示
        from ...core.settings import ai_config_signature
        if s.get("ai_verified") and s.get("ai_verified_sig") == ai_config_signature(s) and self.current_signature() == s.get("ai_verified_sig"):
            pname = AI_PROVIDERS.get(pid, {}).get("name", pid)
            self.set_link_banner("ok", f"● AI 配置已验证连通（上次检测通过）\n服务商：{pname}　｜　文本模型：{s.get('ai_model')}　｜　视觉模型：{s.get('ai_vision_model') or s.get('ai_model')}\n启动后还会自动重新检测一次。")
        elif s.get("use_ai_text") or s.get("use_ai_vision"):
            self.set_link_banner("warn", "▲ AI 功能已勾选（尚未确认本次连通状态）— 软件将在启动后自动检测，也可点上方“测试文本模型”。")
        else:
            self.set_link_banner("neutral", "○ 当前未启用 AI 接口（开关未勾选），使用本地离线引擎")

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

    def save_to_settings(self, s: dict, skip_key_write: bool = False):
        s["ai_provider"] = self.ai_provider.currentData() or "custom"
        s["ai_base_url"] = self.ai_base_url.text().strip()
        s["ai_model"] = self.ai_model.currentText().strip()
        s["ai_vision_model"] = self.ai_vision_model.currentText().strip() or self.ai_model.currentText().strip()
        s["use_ai_text"] = self.chk_use_ai_text.isChecked()
        s["use_ai_vision"] = self.chk_use_ai_vision.isChecked()
        s["ai_vision_all_pdf"] = self.chk_ai_vision_all_pdf.isChecked()
        s["ai_use_proxy"] = self.chk_ai_use_proxy.isChecked()
        s["ai_timeout"] = self.ai_timeout.value()
        s["ai_chunk_chars"] = self.ai_chunk_chars.value()
        raw_labels = self.ai_vision_labels.text().replace("，", ",")
        s["ai_vision_labels"] = [l.strip() for l in raw_labels.split(",") if l.strip()]
        s["ai_privacy_consent"] = self.chk_ai_consent.isChecked()

        if not skip_key_write:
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
