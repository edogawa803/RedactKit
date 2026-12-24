from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QTextBrowser,
    QVBoxLayout,
)

from .. import __version__
from .theme import TEXT, TEXT_SEC


def _license_roots() -> list[Path]:
    roots = []
    if getattr(sys, "_MEIPASS", None):
        roots.append(Path(sys._MEIPASS) / "licenses")
        roots.append(Path(sys._MEIPASS))
    # exe 同级目录的 licenses 文件夹
    if getattr(sys, "frozen", False):
        roots.append(Path(sys.executable).resolve().parent / "licenses")
        roots.append(Path(sys.executable).resolve().parent)
    proj = Path(__file__).resolve().parents[2]
    roots.append(proj / "licenses")
    roots.append(proj)
    return roots


def read_license_doc(name: str) -> str:
    for root in _license_roots():
        p = root / name
        if p.is_file():
            try:
                return p.read_text(encoding="utf-8")
            except Exception:
                try:
                    return p.read_text(encoding="utf-8-sig")
                except Exception:
                    continue
    return f"未找到许可文件：{name}（完整文件已随安装包附在 licenses 目录下）"


OVERVIEW_HTML = """
<h2>小海脱敏助手 · 开源软件与模型许可证声明</h2>
<p>本软件本体基于开源协议发布与构建。我们严格遵守所集成第三方代码、预训练模型权重与外部 API 服务的各自许可证条款。</p>

<h3>一、随软件离线内置的模型权重及许可证（完全开源许可，可商用）</h3>
<table border="1" cellspacing="0" cellpadding="6" style="border-color:#2E374D;">
<tr><th>模型文件</th><th>用途</th><th>来源项目</th><th>许可证</th></tr>
<tr><td>ch_PP-OCRv4_det_infer.onnx / rec_infer.onnx / cls_infer.onnx</td><td>中文文字检测与识别（PP-OCRv4）</td><td>PaddleOCR / RapidOCR</td><td><b>Apache-2.0</b></td></tr>
<tr><td>face_detection_yunet_2023mar.onnx</td><td>本地人脸目标检测（YuNet）</td><td>opencv_zoo / Shiqi Yu</td><td><b>MIT License</b><br>Copyright (c) 2020 Shiqi Yu</td></tr>
</table>
<p>上述模型的许可证全文已附带在软件目录 <code>licenses/</code> 文件夹内，左侧列表也可直接点击查看原文。模型权重保持原始未修改状态分发；本软件在其之上编写独立应用代码。</p>

<h3>二、上游开源项目与核心代码库</h3>
<ul>
<li><b>DataInfra-RedactionEverything</b>：本软件的 Schema 标签体系、行业预设、替换策略与 HaS 提示词设计参考自该项目，遵循其 <b>MIT License</b>（Copyright (c) 2026 TracyWang95），原文见左侧许可文件。</li>
<li><b>PyMuPDF</b>：PDF 解析与脱敏，遵循 <b>AGPL-3.0</b>（Artifex 另售商业许可）。闭源商业分发需履行 AGPL 义务或采购商业许可。</li>
<li><b>Qt for Python / PySide6</b>：遵循 <b>LGPL-3.0</b>，采用动态链接方式，用户可自行替换 Qt 动态库。</li>
<li><b>RapidOCR / ONNX Runtime / OpenCV / python-docx / openpyxl / Pillow / regex</b>：分别遵循 Apache-2.0、MIT、Apache-2.0 等开源许可证。</li>
</ul>

<h3>三、外部 AI API 模型说明（软件不捆绑其权重，按各自平台条款使用）</h3>
<ul>
<li><b>Kimi（Moonshot 月之暗面）</b>：通过用户自行填写的 API Key 调用，使用行为须遵守月之暗面开放平台的《服务协议》与内容政策。</li>
<li><b>DeepSeek</b>：通过 API 调用，须遵守 DeepSeek 开放平台服务条款；开源模型权重另有各自模型许可。</li>
<li><b>OpenAI GPT</b>：通过 API 调用，须遵守 OpenAI 服务条款与使用政策。</li>
<li><b>HaS_Text_0209_0.6B</b>（若连接上游 HaS 服务）：模型权重为 <b>MIT 许可证</b>。</li>
</ul>
<p style="color:#D29922;"><b>隐私与合规提醒：</b>凡启用云端 AI API 的功能，未脱敏原文文本或图像会被发送至对应第三方服务器，请在使用前确认材料密级及所在单位合规要求。</p>
"""


class LicenseDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"开源协议与模型许可声明 · 小海脱敏助手 v{__version__}")
        self.resize(1080, 760)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(10)

        top = QLabel("明确遵从开源代码、模型权重与第三方 API 的许可证条款 · 点击左侧查看许可证全文")
        top.setObjectName("pageSub")
        lay.addWidget(top)

        body = QHBoxLayout()
        self.lst = QListWidget()
        self.lst.setFixedWidth(290)
        items = [
            ("许可总览与模型清单", "__OVERVIEW__"),
            ("本软件 MIT 许可证 (LICENSE)", "LICENSE"),
            ("上游 RedactionEverything MIT 许可", "MIT-DataInfra-RedactionEverything.txt"),
            ("PP-OCRv4 / PaddleOCR (Apache-2.0)", "Apache-2.0-PaddleOCR.txt"),
            ("RapidOCR (Apache-2.0)", "Apache-2.0-RapidOCR.txt"),
            ("YuNet 人脸模型 (MIT License)", "MIT-YuNet.txt"),
            ("第三方组件说明 (THIRD_PARTY_NOTICES)", "THIRD_PARTY_NOTICES.txt"),
        ]
        self._doc_names = []
        for label, fname in items:
            it = QListWidgetItem(label)
            self.lst.addItem(it)
            self._doc_names.append(fname)

        self.browser = QTextBrowser()
        self.browser.setOpenExternalLinks(True)
        body.addWidget(self.lst)
        body.addWidget(self.browser, 1)
        lay.addLayout(body, 1)

        self.lst.currentItemChanged.connect(self._on_item_changed)
        self.lst.setCurrentRow(0)

    def _on_item_changed(self, cur, prev):
        if not cur:
            return
        row = self.lst.row(cur)
        fname = self._doc_names[row] if 0 <= row < len(self._doc_names) else ""
        if fname == "__OVERVIEW__":
            self.browser.setHtml(OVERVIEW_HTML)
        else:
            text = read_license_doc(fname)
            import html
            self.browser.setHtml(f"<pre style='font-family:Consolas,monospace;font-size:12px;white-space:pre-wrap;color:#E8ECF4;'>{html.escape(text)}</pre>")
