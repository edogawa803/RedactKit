from __future__ import annotations

import html
from pathlib import Path

import cv2
import fitz
import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QPushButton, QScrollArea, QSplitter,
    QStackedWidget, QTableWidget, QTableWidgetItem, QTextBrowser, QVBoxLayout, QWidget,
    QHeaderView,
)

from ..core.handlers.docx_handler import _all_runs, iter_all_paragraphs
from ..core.handlers.text_handler import read_text_with_encoding
from ..core.plan_engine import (
    PDF_SCAN_DPI, add_word_to_plan, apply_offset_reps, build_text_preview,
    draw_pdf_label_or_bar, plan_stats,
)
from ..core.schemas import type_label
from .theme import ACCENT, DANGER, SUCCESS, TEXT, TEXT_SEC


def _np_to_pixmap(bgr: np.ndarray) -> QPixmap:
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    h, w = rgb.shape[:2]
    qimg = QImage(rgb.data, w, h, rgb.strides[0], QImage.Format.Format_RGB888).copy()
    return QPixmap.fromImage(qimg)


def _fit_pixmap(pm: QPixmap, target_w: int = 560) -> QPixmap:
    if pm.width() > target_w or pm.height() > 520:
        return pm.scaled(target_w, 520, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    return pm


class ReviewDialog(QDialog):
    export_requested = Signal()

    def __init__(self, main_window, tasks, settings: dict, parent=None):
        super().__init__(parent or main_window)
        self.mw = main_window
        self.tasks = [t for t in tasks if t.plan is not None]
        self.settings = settings
        self.current_task = None
        self.current_page = 0
        self._highlight_key: str | None = None
        self._cache: dict = {}
        self._pdf_doc = None
        self._img_bgr = None
        self._loading_table = False
        self.revision = 0

        self.setWindowTitle("小海脱敏助手 · 识别结果复核与原文对照")
        self.resize(1440, 900)
        self._build_ui()
        self._load_file_list()

    def _build_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(10)

        top = QHBoxLayout()
        tcol = QVBoxLayout()
        t = QLabel("复核识别结果（确认无误后再导出）")
        t.setStyleSheet(f"font-size: 18px; font-weight: 700; color: {TEXT};")
        s = QLabel("勾选/取消敏感项，或直接修改“替换为”列文字；左侧预览高亮显示命中位置。修改会自动保存为草稿，导出时不再重复调用 AI。")
        s.setObjectName("mutedLabel")
        s.setWordWrap(True)
        tcol.addWidget(t)
        tcol.addWidget(s)
        top.addLayout(tcol, 1)
        lay.addLayout(top)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left: file list
        left = QFrame()
        left.setObjectName("card")
        ll = QVBoxLayout(left)
        ll.setContentsMargins(12, 12, 12, 12)
        ll.addWidget(QLabel("待导出文件（仅含已识别文件）"))
        self.file_list = QListWidget()
        self.file_list.currentRowChanged.connect(self._on_file_selected)
        ll.addWidget(self.file_list, 1)
        self.left_hint = QLabel("提示：点击文件切换复核")
        self.left_hint.setObjectName("mutedLabel")
        self.left_hint.setWordWrap(True)
        ll.addWidget(self.left_hint)
        left.setMinimumWidth(250)
        left.setMaximumWidth(320)
        splitter.addWidget(left)

        # Right: entity table + preview
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(8)

        ent_card = QFrame()
        ent_card.setObjectName("card")
        el = QVBoxLayout(ent_card)
        el.setContentsMargins(12, 10, 12, 10)
        el.setSpacing(7)

        et_top = QHBoxLayout()
        et_lbl = QLabel("识别实体清单")
        et_lbl.setObjectName("cardTitle")
        self.btn_all = QPushButton("全部勾选")
        self.btn_all.setObjectName("ghostBtn")
        self.btn_none = QPushButton("全部取消")
        self.btn_none.setObjectName("ghostBtn")
        self.btn_all.clicked.connect(lambda: self._set_all_entities(True))
        self.btn_none.clicked.connect(lambda: self._set_all_entities(False))
        et_top.addWidget(et_lbl)
        et_top.addSpacing(10)
        et_top.addWidget(self.btn_all)
        et_top.addWidget(self.btn_none)
        et_top.addStretch(1)
        el.addLayout(et_top)

        self.entity_table = QTableWidget(0, 5)
        self.entity_table.setHorizontalHeaderLabels(["启用", "类型", "原文内容", "次数", "替换为（双击可编辑）"])
        hdr = self.entity_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.entity_table.verticalHeader().setVisible(False)
        self.entity_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.entity_table.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked | QAbstractItemView.EditTrigger.EditKeyPressed)
        self.entity_table.setMaximumHeight(215)
        self.entity_table.itemChanged.connect(self._on_entity_item_changed)
        self.entity_table.currentCellChanged.connect(self._on_entity_row_selected)
        el.addWidget(self.entity_table)

        # Manual add row
        add_row = QHBoxLayout()
        add_row.addWidget(QLabel("补漏词"))
        self.add_word_edit = QLineEdit()
        self.add_word_edit.setPlaceholderText("输入漏掉的敏感词（如漏掉的人名）")
        self.add_rep_edit = QLineEdit()
        self.add_rep_edit.setPlaceholderText("自定义替换词（留空用模板）")
        self.add_rep_edit.setFixedWidth(190)
        self.btn_add_word = QPushButton("添加并自动定位")
        self.btn_add_word.clicked.connect(self._add_manual_word)
        self.add_feedback = QLabel("")
        self.add_feedback.setObjectName("mutedLabel")
        add_row.addWidget(self.add_word_edit, 1)
        add_row.addWidget(self.add_rep_edit)
        add_row.addWidget(self.btn_add_word)
        add_row.addWidget(self.add_feedback)
        el.addLayout(add_row)
        rl.addWidget(ent_card)

        # Preview area
        prev_frame = QFrame()
        prev_frame.setObjectName("card")
        pl = QVBoxLayout(prev_frame)
        pl.setContentsMargins(12, 10, 12, 10)
        pl.setSpacing(8)

        pnav = QHBoxLayout()
        self.page_nav_label = QLabel("对照预览")
        self.page_nav_label.setObjectName("cardTitle")
        self.btn_prev = QPushButton("上一页")
        self.btn_prev.setObjectName("ghostBtn")
        self.btn_next = QPushButton("下一页")
        self.btn_next.setObjectName("ghostBtn")
        self.page_info = QLabel("第 1 / 1 页")
        self.page_info.setObjectName("monoLabel")
        self.btn_prev.clicked.connect(lambda: self._change_page(-1))
        self.btn_next.clicked.connect(lambda: self._change_page(1))
        pnav.addWidget(self.page_nav_label)
        pnav.addStretch(1)
        pnav.addWidget(self.btn_prev)
        pnav.addWidget(self.page_info)
        pnav.addWidget(self.btn_next)
        pl.addLayout(pnav)

        self.preview_stack = QStackedWidget()

        # text preview page
        tp = QWidget()
        tplay = QHBoxLayout(tp)
        tplay.setContentsMargins(0, 0, 0, 0)
        tplay.setSpacing(10)
        lcol = QVBoxLayout()
        lcol.addWidget(QLabel("原文（深色红底高亮 = 当前已勾选的命中位置）"))
        self.orig_txt = QTextBrowser()
        lcol.addWidget(self.orig_txt)
        rcol = QVBoxLayout()
        rcol.addWidget(QLabel("脱敏后效果预览"))
        self.red_txt = QTextBrowser()
        rcol.addWidget(self.red_txt)
        tplay.addLayout(lcol, 1)
        tplay.addLayout(rcol, 1)
        self.preview_stack.addWidget(tp)

        # image preview page
        ip = QWidget()
        iplay = QHBoxLayout(ip)
        iplay.setContentsMargins(0, 0, 0, 0)
        iplay.setSpacing(10)
        ilcol = QVBoxLayout()
        ilcol.addWidget(QLabel("原图预览（红框线标出当前选中实体）"))
        self.orig_img_lbl = QLabel("无预览")
        self.orig_img_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.orig_img_lbl.setStyleSheet("background-color: #0A0D13; border: 1px solid #232B3D; border-radius: 6px;")
        is1 = QScrollArea()
        is1.setWidgetResizable(True)
        is1.setWidget(self.orig_img_lbl)
        is1.viewport().setStyleSheet("background-color: #0A0D13;")
        ilcol.addWidget(is1)
        ircol = QVBoxLayout()
        ircol.addWidget(QLabel("脱敏后效果预览"))
        self.red_img_lbl = QLabel("无预览")
        self.red_img_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.red_img_lbl.setStyleSheet("background-color: #0A0D13; border: 1px solid #232B3D; border-radius: 6px;")
        is2 = QScrollArea()
        is2.setWidgetResizable(True)
        is2.setWidget(self.red_img_lbl)
        is2.viewport().setStyleSheet("background-color: #0A0D13;")
        ircol.addWidget(is2)
        iplay.addLayout(ilcol, 1)
        iplay.addLayout(ircol, 1)
        self.preview_stack.addWidget(ip)

        pl.addWidget(self.preview_stack, 1)
        rl.addWidget(prev_frame, 1)
        splitter.addWidget(right)
        splitter.setSizes([280, 1120])
        lay.addWidget(splitter, 1)

        # bottom bar
        bot = QHBoxLayout()
        self.out_lbl = QLabel(f"输出目录：{self.settings.get('output_dir', '')}")
        self.out_lbl.setObjectName("monoLabel")
        bot.addWidget(self.out_lbl, 1)

        self.btn_change_out = QPushButton("更改输出目录")
        self.btn_change_out.setObjectName("ghostBtn")
        self.btn_change_out.clicked.connect(self._change_out_dir)
        bot.addWidget(self.btn_change_out)

        self.btn_export = QPushButton("确认并导出到指定文件夹")
        self.btn_export.setObjectName("primaryBtn")
        self.btn_export.clicked.connect(self._on_export_clicked)
        bot.addWidget(self.btn_export)

        self.btn_close = QPushButton("关闭")
        self.btn_close.setObjectName("ghostBtn")
        self.btn_close.clicked.connect(self.close)
        bot.addWidget(self.btn_close)
        lay.addLayout(bot)

    # ---- file & entity loading ----
    def _load_file_list(self):
        self.file_list.blockSignals(True)
        self.file_list.clear()
        for t in self.tasks:
            item = QListWidgetItem(f"{t.src.name}\n{t.status} · 命中 {t.hits} 处")
            item.setToolTip(str(t.src))
            self.file_list.addItem(item)
        self.file_list.blockSignals(False)
        if self.tasks:
            self.file_list.setCurrentRow(0)
        else:
            self.out_lbl.setText("当前没有已完成识别的文件，请先执行“开始识别复核”")

    def _on_file_selected(self, row: int):
        if row < 0 or row >= len(self.tasks):
            self.current_task = None
            return
        self._close_pdf()
        self.current_task = self.tasks[row]
        self.current_page = 0
        self._highlight_key = None
        self._cache = {}
        self._img_bgr = None
        self._prepare_cache()
        self._reload_entity_table()

    def _prepare_cache(self):
        t = self.current_task
        plan = t.plan or {}
        kind = plan.get("kind")
        if kind in ("text", "docx", "xlsx"):
            self._cache["units_text"] = self._extract_preview_units(t, plan)
        elif kind == "pdf":
            self._pdf_doc = fitz.open(str(t.src))
        elif kind == "image":
            raw = t.src.read_bytes()
            self._img_bgr = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_COLOR)

    def _extract_preview_units(self, t, plan) -> list[tuple[str, list[dict], str]]:
        kind = plan.get("kind")
        out = []
        if kind == "text":
            txt, _ = read_text_with_encoding(t.src)
            out.append(("全文", plan.get("matches", []), txt))
        elif kind == "docx":
            from docx import Document
            doc = Document(str(t.src))
            paras = iter_all_paragraphs(doc)
            texts = ["".join(r.text for r in _all_runs(p)) for p in paras]
            for u in plan.get("units", []):
                idx = u["p_idx"]
                if idx < len(texts):
                    out.append((f"段落 {idx + 1}", u["matches"], texts[idx]))
        elif kind == "xlsx":
            from openpyxl import load_workbook
            wb = load_workbook(str(t.src))
            for u in plan.get("units", []):
                cell = wb.worksheets[u["sheet"]][u["coord"]]
                val = cell.comment.text if (u["comment"] and cell.comment) else (str(cell.value or ""))
                tag = "批注" if u["comment"] else "单元格"
                out.append((f"{tag} {u['coord']}", u["matches"], val))
        return out

    def _reload_entity_table(self):
        self._loading_table = True
        self.entity_table.setRowCount(0)
        t = self.current_task
        if not t or not t.plan:
            self._loading_table = False
            return
        emap = {e["key"]: e for e in t.plan["entities"]}
        for row, e in enumerate(t.plan["entities"]):
            self.entity_table.insertRow(row)
            chk = QCheckBox()
            chk.setChecked(bool(e.get("enabled", True)))
            chk.stateChanged.connect(lambda state, k=e["key"]: self._on_entity_check(k, state))
            self.entity_table.setCellWidget(row, 0, chk)

            t_item = QTableWidgetItem(type_label(e["type_id"]))
            t_item.setFlags(t_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            t_item.setData(Qt.ItemDataRole.UserRole, e["key"])
            self.entity_table.setItem(row, 1, t_item)

            txt_item = QTableWidgetItem(e["text"])
            txt_item.setToolTip(e["text"])
            if e.get("is_visual"):
                txt_item.setFlags(txt_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.entity_table.setItem(row, 2, txt_item)

            c_item = QTableWidgetItem(str(e.get("count", 0)))
            c_item.setFlags(c_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            c_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.entity_table.setItem(row, 3, c_item)

            r_item = QTableWidgetItem("（区域遮盖）" if e.get("is_visual") else str(e.get("rep", "")))
            r_item.setData(Qt.ItemDataRole.UserRole, e["key"])
            if e.get("is_visual"):
                r_item.setFlags(r_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.entity_table.setItem(row, 4, r_item)

        self._loading_table = False
        self._refresh_preview()

    def _save_table_to_plan(self):
        if not self.current_task or not self.current_task.plan:
            return
        t = self.current_task
        emap = {e["key"]: e for e in t.plan["entities"]}
        for row in range(self.entity_table.rowCount()):
            ti = self.entity_table.item(row, 1)
            ri = self.entity_table.item(row, 4)
            w = self.entity_table.cellWidget(row, 0)
            if not ti:
                continue
            key = ti.data(Qt.ItemDataRole.UserRole)
            if key not in emap:
                continue
            ent = emap[key]
            ent["enabled"] = bool(w.isChecked()) if w else True
            if not ent.get("is_visual") and ri:
                ent["rep"] = ri.text()
        st = plan_stats(t.plan, self.settings)
        t.hits = st["hits"]
        t.by_type = st["by_type"]
        t.seals = st["seals"]
        # 持久化到 SQLite 与主窗口内存表
        self.mw.on_review_plan_updated(t)
        enabled_n = sum(1 for e in t.plan["entities"] if e.get("enabled", True))
        self.left_hint.setText(f"已自动保存草稿\n当前启用 {enabled_n}/{len(t.plan['entities'])} 项实体")

    def _on_entity_item_changed(self, item: QTableWidgetItem):
        if self._loading_table or not item or item.column() != 4:
            return
        self.revision += 1
        self._save_table_to_plan()
        self._refresh_preview_images_only()

    def _on_entity_check(self, key: str, state: int):
        if self._loading_table:
            return
        self.revision += 1
        self._save_table_to_plan()
        self._refresh_preview_images_only()

    def _on_entity_row_selected(self, current: QTableWidgetItem, previous):
        if current is None:
            self._highlight_key = None
        else:
            row = current.row()
            ti = self.entity_table.item(row, 1)
            self._highlight_key = ti.data(Qt.ItemDataRole.UserRole) if ti else None
        self._refresh_preview_images_only()

    def _set_all_entities(self, checked: bool):
        if not self.current_task or not self.current_task.plan:
            return
        for e in self.current_task.plan["entities"]:
            e["enabled"] = checked
        self.revision += 1
        self._reload_entity_table()
        self._save_table_to_plan()

    def _add_manual_word(self):
        t = self.current_task
        if not t or not t.plan:
            return
        word = self.add_word_edit.text().strip()
        if not word:
            self.add_feedback.setText("请输入要补充的词")
            return
        rep = self.add_rep_edit.text().strip()
        before_count = sum(e.get("count", 0) for e in t.plan["entities"] if e["key"] == f"MANUAL:{word}")
        add_word_to_plan(t.plan, word, "补充词", rep, t.src)
        self.revision += 1
        self._reload_entity_table()
        self._save_table_to_plan()
        # 选中新加的行
        for r in range(self.entity_table.rowCount()):
            ti = self.entity_table.item(r, 1)
            if ti and ti.data(Qt.ItemDataRole.UserRole) == f"MANUAL:{word}":
                self.entity_table.selectRow(r)
                break
        new_e = next((e for e in t.plan["entities"] if e["key"] == f"MANUAL:{word}"), None)
        cnt = new_e.get("count", 0) if new_e else 0
        self.add_feedback.setText(f"已定位 {cnt} 处" if cnt > 0 else "未找到出现位置（0处）")
        self.add_feedback.setStyleSheet(f"color: {SUCCESS if cnt > 0 else DANGER};")
        self.add_word_edit.clear()

    # ---- preview rendering ----
    def _page_count(self) -> int:
        t = self.current_task
        if not t or not t.plan:
            return 1
        if t.plan.get("kind") == "pdf":
            return max(1, len(t.plan.get("pages", [])))
        return 1

    def _change_page(self, delta: int):
        n = self._page_count()
        self.current_page = max(0, min(n - 1, self.current_page + delta))
        self._refresh_preview_images_only()

    def _refresh_preview(self):
        t = self.current_task
        if not t or not t.plan:
            return
        kind = t.plan.get("kind")
        n = self._page_count()
        self.page_info.setText(f"第 {self.current_page + 1} / {n} 页")
        has_pages = kind == "pdf"
        self.btn_prev.setVisible(has_pages)
        self.btn_next.setVisible(has_pages)
        self.page_info.setVisible(has_pages)

        if kind in ("text", "docx", "xlsx"):
            self.preview_stack.setCurrentIndex(0)
            emap = {e["key"]: e for e in t.plan["entities"]}
            html_parts = []
            red_parts = []
            for title, mrecs, txt in getattr(self, "_cache", {}).get("units_text", []):
                orig_html, red_txt = build_text_preview(txt, mrecs, emap)
                html_parts.append(f'<div style="margin-bottom:10px;"><b style="color:#8FA4FF;">[{html.escape(title)}]</b><br>{orig_html}</div>')
                red_parts.append(f'<div style="margin-bottom:10px;"><b style="color:#8FA4FF;">[{html.escape(title)}]</b><br>{html.escape(red_txt).replace(chr(10), "<br>")}</div>')
            self.orig_txt.setHtml("".join(html_parts) or "（无识别命中内容）")
            self.red_txt.setHtml("".join(red_parts) or "（无内容）")
        else:
            self.preview_stack.setCurrentIndex(1)
            self._refresh_preview_images_only()

    def _refresh_preview_images_only(self):
        t = self.current_task
        if not t or not t.plan or t.plan.get("kind") in ("text", "docx", "xlsx"):
            return
        kind = t.plan["kind"]
        if kind == "image":
            base = self._img_bgr
            if base is None:
                return
            emap = {e["key"]: e for e in t.plan["entities"]}
            orig = base.copy()
            if self._highlight_key:
                for b in t.plan.get("boxes", []):
                    if b["key"] == self._highlight_key:
                        x0, y0, x1, y1 = b["box"]
                        cv2.rectangle(orig, (x0, y0), (x1, y1), (40, 60, 255), 3)
            red = self._draw_image_redacted(base, [b for b in t.plan["boxes"] if emap.get(b["key"], {}).get("enabled", True)])
            self.orig_img_lbl.setPixmap(_fit_pixmap(_np_to_pixmap(orig), 620))
            self.red_img_lbl.setPixmap(_fit_pixmap(_np_to_pixmap(red), 620))

        elif kind == "pdf" and self._pdf_doc is not None:
            pages = t.plan.get("pages", [])
            if not pages or self.current_page >= len(pages):
                return
            entry = pages[self.current_page]
            page_idx = entry["page"]
            emap = {e["key"]: e for e in t.plan["entities"]}
            if entry.get("scanned"):
                cache_key = f"px_{page_idx}"
                if cache_key not in self._cache:
                    pix = self._pdf_doc[page_idx].get_pixmap(dpi=PDF_SCAN_DPI, alpha=False)
                    arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
                    self._cache[cache_key] = arr[:, :, :3][:, :, ::-1].copy()
                base = self._cache[cache_key]
                orig = base.copy()
                if self._highlight_key:
                    for b in entry.get("boxes", []):
                        if b["key"] == self._highlight_key:
                            x0, y0, x1, y1 = b["box"]
                            cv2.rectangle(orig, (x0, y0), (x1, y1), (40, 60, 255), 3)
                active = [b for b in entry.get("boxes", []) if emap.get(b["key"], {}).get("enabled", True)]
                red = self._draw_image_redacted(base, active)
                self.orig_img_lbl.setPixmap(_fit_pixmap(_np_to_pixmap(orig), 620))
                self.red_img_lbl.setPixmap(_fit_pixmap(_np_to_pixmap(red), 620))
            else:
                dpi = 140
                scale = dpi / 72.0
                pix_o = self._pdf_doc[page_idx].get_pixmap(dpi=dpi, alpha=False)
                orig_arr = np.frombuffer(pix_o.samples, dtype=np.uint8).reshape(pix_o.height, pix_o.width, pix_o.n)[:, :, ::-1].copy()
                if self._highlight_key:
                    for r in entry.get("rects", []):
                        if r["key"] == self._highlight_key:
                            x0, y0, x1, y1 = [int(v * scale) for v in r["box"]]
                            cv2.rectangle(orig_arr, (x0, y0), (x1, y1), (40, 60, 255), 3)
                # 内存临时副本做 MuPDF 物理遮盖后渲染
                tmp = fitz.open()
                tmp.insert_pdf(self._pdf_doc, from_page=page_idx, to_page=page_idx)
                p = tmp[0]
                active = [r for r in entry.get("rects", []) if emap.get(r["key"], {}).get("enabled", True)]
                for r in active:
                    p.add_redact_annot(fitz.Rect(r["box"]), fill=(1, 1, 1))
                if active:
                    p.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE)
                    for r in active:
                        rep = "" if r.get("is_visual") else str(emap[r["key"]]["rep"])
                        draw_pdf_label_or_bar(p, fitz.Rect(r["box"]), rep, self.settings.get("pdf_label_mode", True))
                pix_r = p.get_pixmap(dpi=dpi, alpha=False)
                red_arr = np.frombuffer(pix_r.samples, dtype=np.uint8).reshape(pix_r.height, pix_r.width, pix_r.n)[:, :, ::-1].copy()
                tmp.close()
                self.orig_img_lbl.setPixmap(_fit_pixmap(_np_to_pixmap(orig_arr), 620))
                self.red_img_lbl.setPixmap(_fit_pixmap(_np_to_pixmap(red_arr), 620))

    def _draw_image_redacted(self, base: np.ndarray, boxes: list[dict]) -> np.ndarray:
        from ..core.handlers.ocr_redact import draw_boxes_on_image
        return draw_boxes_on_image(base, boxes, self.settings)

    # ---- buttons ----
    def _change_out_dir(self):
        d = QFileDialog.getExistingDirectory(self, "选择脱敏结果输出目录", self.settings.get("output_dir", ""))
        if d:
            self.settings["output_dir"] = d
            self.mw.settings["output_dir"] = d
            self.mw.save_settings()
            self.out_lbl.setText(f"输出目录：{d}")
            self.mw.redact_page.output_edit.setText(d)

    def _on_export_clicked(self):
        self._save_table_to_plan()
        self.export_requested.emit()

    def set_export_running(self, running: bool):
        self.btn_export.setDisabled(running)
        self.btn_close.setDisabled(running)
        if running:
            self.btn_export.setText("正在导出到指定文件夹…")
        else:
            self.btn_export.setText("确认并导出到指定文件夹")

    def _close_pdf(self):
        if self._pdf_doc is not None:
            try:
                self._pdf_doc.close()
            except Exception:
                pass
            self._pdf_doc = None

    def closeEvent(self, event):
        self._save_table_to_plan()
        self._close_pdf()
        super().closeEvent(event)
