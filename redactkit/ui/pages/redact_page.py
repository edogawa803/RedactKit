from __future__ import annotations

import os
import subprocess
from pathlib import Path

from PySide6.QtCore import QMimeData, Qt, Signal
from PySide6.QtGui import QColor, QDesktopServices, QDragEnterEvent, QDropEvent
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QMenu, QProgressBar, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ...core.pipeline import FileTask, collect_files_from_paths, compute_output_path
from ...core.schemas import load_presets
from ..theme import ACCENT, DANGER, SUCCESS, TEXT, TEXT_MUTED, TEXT_SEC, WARN

STATUS_COLORS = {
    "待处理": TEXT_SEC, "处理中": ACCENT, "已完成": SUCCESS,
    "失败": DANGER, "已取消": WARN, "识别中": ACCENT, "待复核": WARN, "导出中": ACCENT,
}


def fmt_size(num: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if num < 1024:
            return f"{num:.0f} {unit}" if unit == "B" else f"{num:.1f} {unit}"
        num /= 1024
    return f"{num:.1f} TB"


class DropBanner(QFrame):
    paths_dropped = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setMinimumHeight(78)
        self._apply_style(False)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(20, 14, 20, 14)

        icon = QLabel("⇪")
        icon.setStyleSheet(f"font-size: 30px; color: {ACCENT}; font-weight: 700; background: transparent; border: none;")
        lay.addWidget(icon)

        text_col = QVBoxLayout()
        text_col.setSpacing(3)
        self.title = QLabel("拖拽文件或整个文件夹到此处")
        self.title.setStyleSheet(f"font-size: 14px; font-weight: 600; color: {TEXT}; background: transparent; border: none;")
        sub = QLabel("支持 PDF（含扫描件）、Word(.docx)、Excel(.xlsx)、图片、TXT / CSV 等  ·  默认本地离线处理，开启外部 AI 时会明确提示外传")
        sub.setObjectName("mutedLabel")
        sub.setStyleSheet("background: transparent; border: none;")
        text_col.addWidget(self.title)
        text_col.addWidget(sub)
        lay.addLayout(text_col, 1)

        self.btn_files = QPushButton("＋ 添加文件")
        self.btn_folders = QPushButton("＋ 添加文件夹")
        self.btn_folders.setObjectName("ghostBtn")
        lay.addWidget(self.btn_files)
        lay.addWidget(self.btn_folders)

    def _apply_style(self, active: bool):
        border = f"1.5px dashed {ACCENT}" if active else "1.5px dashed #2F3A57"
        bg = "rgba(77, 107, 254, 0.09)" if active else "#10141E"
        self.setStyleSheet(f"DropBanner {{ background-color: {bg}; border: {border}; border-radius: 10px; }}")

    def dragEnterEvent(self, event: QDragEnterEvent):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self._apply_style(True)

    def dragLeaveEvent(self, event):
        self._apply_style(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent):
        self._apply_style(False)
        urls = event.mimeData().urls()
        paths = [u.toLocalFile() for u in urls if u.isLocalFile()]
        if paths:
            self.paths_dropped.emit(paths)
        event.acceptProposedAction()


class RedactPage(QWidget):
    start_requested = Signal()
    stop_requested = Signal()
    preset_changed = Signal(str)
    review_requested = Signal()
    retry_failed_requested = Signal()

    def __init__(self, main_window):
        super().__init__(main_window)
        self.mw = main_window
        self.tasks: list[FileTask] = []
        self.table_items_view: list[FileTask] = []
        self.is_running = False
        self._build_ui()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 22)
        root.setSpacing(14)

        # Header
        header = QHBoxLayout()
        title_col = QVBoxLayout()
        t = QLabel("批量脱敏")
        t.setObjectName("pageTitle")
        s = QLabel("批量识别敏感信息并输出到指定文件夹，原始文件保持不变")
        s.setObjectName("pageSub")
        title_col.addWidget(t)
        title_col.addWidget(s)
        header.addLayout(title_col)
        header.addStretch(1)

        preset_lbl = QLabel("预设方案")
        preset_lbl.setObjectName("mutedLabel")
        self.preset_combo = QComboBox()
        for p in load_presets():
            self.preset_combo.addItem(p["name"], p["id"])
        self.preset_combo.addItem("自定义方案", "custom")
        self.preset_combo.setMinimumWidth(130)
        self.preset_combo.currentIndexChanged.connect(self._on_preset_combo)

        mode_lbl = QLabel("替换方式")
        mode_lbl.setObjectName("mutedLabel")
        self.mode_combo = QComboBox()
        for key, label in [("blackbox", "黑框覆盖（默认）"), ("smart", "标签编号 [姓名一]"), ("mask", "部分掩码 张*"), ("structured", "结构化标签"), ("custom", "自定义模板")]:
            self.mode_combo.addItem(label, key)
        self.mode_combo.currentIndexChanged.connect(self._on_mode_combo)

        header.addWidget(preset_lbl)
        header.addWidget(self.preset_combo)
        header.addSpacing(10)
        header.addWidget(mode_lbl)
        header.addWidget(self.mode_combo)

        wf_lbl = QLabel("流程")
        wf_lbl.setObjectName("mutedLabel")
        self.workflow_combo = QComboBox()
        self.workflow_combo.addItem("一键直接脱敏", "direct")
        self.workflow_combo.addItem("先识别复核再导出", "review")
        self.workflow_combo.setMinimumWidth(145)
        self.workflow_combo.currentIndexChanged.connect(self._on_workflow_changed)
        header.addSpacing(10)
        header.addWidget(wf_lbl)
        header.addWidget(self.workflow_combo)
        root.addLayout(header)

        # Stat cards
        stats_row = QHBoxLayout()
        stats_row.setSpacing(12)
        from ..widgets import StatCard
        self.card_total = StatCard("文件队列", "0", ACCENT)
        self.card_done = StatCard("已完成", "0", SUCCESS)
        self.card_hits = StatCard("脱敏命中", "0", "#9B6BFF")
        self.card_seals = StatCard("印章区域", "0", WARN)
        for c in (self.card_total, self.card_done, self.card_hits, self.card_seals):
            stats_row.addWidget(c, 1)
        root.addLayout(stats_row)

        self.mode_banner = QLabel("当前识别模式：本地离线引擎")
        self.mode_banner.setWordWrap(True)
        self.mode_banner.setStyleSheet(
            "background-color: rgba(77, 107, 254, 0.10); border: 1px solid rgba(77, 107, 254, 0.35);"
            " color: #B9C8FF; border-radius: 7px; padding: 8px 12px; font-size: 12px;"
        )
        root.addWidget(self.mode_banner)

        # Drop banner
        self.drop = DropBanner()
        self.drop.paths_dropped.connect(self.add_paths)
        self.drop.btn_files.clicked.connect(self._browse_files)
        self.drop.btn_folders.clicked.connect(self._browse_folder)
        root.addWidget(self.drop)

        # Toolbar above table
        tool = QHBoxLayout()
        self.btn_remove = QPushButton("移除选中")
        self.btn_clear = QPushButton("清空列表")
        self.btn_clear.setObjectName("ghostBtn")
        self.btn_remove.setObjectName("ghostBtn")
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("搜索文件名…")
        self.filter_edit.setFixedWidth(200)
        self.filter_edit.textChanged.connect(self._apply_filter)
        tool.addWidget(self.btn_remove)
        tool.addWidget(self.btn_clear)
        self.btn_retry_failed = QPushButton("重跑失败项")
        self.btn_retry_failed.setObjectName("ghostBtn")
        self.btn_retry_failed.clicked.connect(self.retry_failed_requested.emit)
        tool.addWidget(self.btn_retry_failed)
        tool.addStretch(1)
        tool.addWidget(self.filter_edit)
        self.btn_remove.clicked.connect(self.remove_selected)
        self.btn_clear.clicked.connect(self.clear_tasks)
        root.addLayout(tool)

        # Table
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["文件名", "大小", "类型", "状态", "命中", "耗时", "输出位置"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._on_context_menu)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for i in (1, 2, 3, 4, 5):
            hdr.setSectionResizeMode(i, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        self.table.setMinimumHeight(200)
        root.addWidget(self.table, 1)

        # Output settings card
        out_card = QFrame()
        out_card.setObjectName("card")
        out_lay = QVBoxLayout(out_card)
        out_lay.setContentsMargins(16, 12, 16, 12)
        out_lay.setSpacing(10)

        row1 = QHBoxLayout()
        l1 = QLabel("输出目录")
        l1.setObjectName("cardTitle")
        self.output_edit = QLineEdit()
        self.output_edit.setPlaceholderText("选择脱敏后文件的保存文件夹…")
        self.output_edit.textChanged.connect(self._refresh_output_preview)
        btn_browse = QPushButton("浏览…")
        btn_open = QPushButton("打开目录")
        btn_open.setObjectName("ghostBtn")
        btn_browse.clicked.connect(self._choose_output)
        btn_open.clicked.connect(self.open_output_dir)
        row1.addWidget(l1)
        row1.addWidget(self.output_edit, 1)
        row1.addWidget(btn_browse)
        row1.addWidget(btn_open)
        out_lay.addLayout(row1)

        row2 = QHBoxLayout()
        row2.addWidget(QLabel("文件命名"))
        self.naming_combo = QComboBox()
        self.naming_combo.addItem("原名后加后缀（推荐）", "suffix")
        self.naming_combo.addItem("保留原文件名", "original")
        self.naming_combo.currentIndexChanged.connect(self._refresh_output_preview)
        row2.addWidget(self.naming_combo)
        row2.addWidget(QLabel("后缀"))
        self.suffix_edit = QLineEdit("_脱敏")
        self.suffix_edit.setFixedWidth(90)
        self.suffix_edit.textChanged.connect(self._refresh_output_preview)
        row2.addWidget(self.suffix_edit)
        self.chk_structure = QCheckBox("保留子目录结构")
        self.chk_structure.setChecked(True)
        self.chk_report = QCheckBox("生成 CSV 脱敏报告")
        self.chk_report.setChecked(False)
        row2.addSpacing(10)
        row2.addWidget(self.chk_structure)
        row2.addWidget(self.chk_report)
        row2.addStretch(1)
        # 命名后缀、子目录与报告选项默认折叠收纳，主界面只保留输出目录一行
        naming_box = QWidget()
        nb_lay = QVBoxLayout(naming_box)
        nb_lay.setContentsMargins(0, 2, 0, 2)
        nb_lay.addLayout(row2)
        from ..widgets import CollapsibleCard
        out_adv = CollapsibleCard(
            "文件命名与报告选项",
            naming_box,
            hint="默认原名后加 _脱敏 · 保留子目录 · 默认不生成 CSV 报告",
            expanded=False,
        )
        out_adv.setStyleSheet("QFrame#card { background: transparent; border: none; }")
        out_lay.addWidget(out_adv)
        root.addWidget(out_card)

        # Bottom run bar
        run_row = QHBoxLayout()
        run_row.setSpacing(14)
        prog_col = QVBoxLayout()
        prog_col.setSpacing(5)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setValue(0)
        self.progress.setFixedHeight(7)
        self.status_label = QLabel("就绪 — 添加文件后即可开始批量脱敏")
        self.status_label.setObjectName("mutedLabel")
        prog_col.addWidget(self.progress)
        prog_col.addWidget(self.status_label)
        run_row.addLayout(prog_col, 1)

        self.btn_review = QPushButton("复核与导出")
        self.btn_review.setMinimumHeight(40)
        self.btn_review.clicked.connect(self.review_requested.emit)
        run_row.addWidget(self.btn_review)

        self.btn_run = QPushButton("开始识别复核")
        self.btn_run.setObjectName("primaryBtn")
        self.btn_run.setMinimumHeight(40)
        self.btn_run.setMinimumWidth(170)
        self.btn_run.clicked.connect(self._on_run_clicked)
        run_row.addWidget(self.btn_run)
        root.addLayout(run_row)

    # ---- settings sync ----
    def load_from_settings(self, s: dict):
        self.output_edit.blockSignals(True)
        self.output_edit.setText(s.get("output_dir", ""))
        self.output_edit.blockSignals(False)

        idx = self.naming_combo.findData(s.get("naming_mode", "suffix"))
        self.naming_combo.setCurrentIndex(max(0, idx))
        self.suffix_edit.blockSignals(True)
        self.suffix_edit.setText(s.get("suffix_text", "_脱敏"))
        self.suffix_edit.blockSignals(False)
        self.chk_structure.setChecked(s.get("keep_structure", True))
        self.chk_report.setChecked(s.get("write_report", False))

        pidx = self.preset_combo.findData(s.get("preset_id", "general"))
        self.preset_combo.blockSignals(True)
        self.preset_combo.setCurrentIndex(max(0, pidx))
        self.preset_combo.blockSignals(False)

        midx = self.mode_combo.findData(s.get("replacement_mode", "blackbox"))
        self.mode_combo.blockSignals(True)
        self.mode_combo.setCurrentIndex(max(0, midx))
        self.mode_combo.blockSignals(False)
        widx = self.workflow_combo.findData(s.get("workflow_mode", "review"))
        self.workflow_combo.blockSignals(True)
        self.workflow_combo.setCurrentIndex(max(0, widx))
        self.workflow_combo.blockSignals(False)
        self._update_run_button_text()
        self._refresh_output_preview()

    def save_to_settings(self, s: dict):
        s["output_dir"] = self.output_edit.text().strip() or s.get("output_dir", "")
        s["naming_mode"] = self.naming_combo.currentData()
        s["suffix_text"] = self.suffix_edit.text()
        s["keep_structure"] = self.chk_structure.isChecked()
        s["write_report"] = self.chk_report.isChecked()
        if self.preset_combo.currentData() != "custom":
            s["preset_id"] = self.preset_combo.currentData()
        s["replacement_mode"] = self.mode_combo.currentData()
        s["workflow_mode"] = self.workflow_combo.currentData()

    def _on_preset_combo(self, index: int):
        pid = self.preset_combo.itemData(index)
        if pid == "custom":
            return
        for p in load_presets():
            if p["id"] == pid:
                s = self.mw.settings
                s["preset_id"] = pid
                s["entity_types"] = list(p["types"])
                s["redact_seals"] = bool(p.get("visual_seal", False))
                self.mw.rules_page.load_from_settings(s)
                self.mw.engine_page.load_from_settings(s)
                self.mw.save_settings()
                self.mw.log(f"已应用预设方案：{p['name']}（{len(p['types'])} 个识别项）")
                break

    def _on_mode_combo(self, index: int):
        mode = self.mode_combo.itemData(index)
        if mode and hasattr(self.mw, "rules_page"):
            self.mw.settings["replacement_mode"] = mode
            self.mw.rules_page.load_from_settings(self.mw.settings)
            self.mw.save_settings()

    def sync_preset_from_rules(self, s: dict):
        pidx = self.preset_combo.findData("custom")
        self.preset_combo.blockSignals(True)
        self.preset_combo.setCurrentIndex(max(0, pidx))
        self.preset_combo.blockSignals(False)
        midx = self.mode_combo.findData(s.get("replacement_mode", "blackbox"))
        self.mode_combo.blockSignals(True)
        self.mode_combo.setCurrentIndex(max(0, midx))
        self.mode_combo.blockSignals(False)

    # ---- task list ops ----
    def _browse_files(self):
        files, _ = QFileDialog.getOpenFileNames(
            self, "选择要脱敏的文件", "",
            "支持的文件 (*.pdf *.docx *.xlsx *.txt *.md *.csv *.tsv *.json *.log *.xml *.html *.yaml *.yml *.png *.jpg *.jpeg *.bmp *.webp *.tif *.tiff);;所有文件 (*)",
        )
        if files:
            self.add_paths(files)

    def _browse_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "选择包含待脱敏文件的文件夹（将递归扫描）")
        if folder:
            self.add_paths([folder])

    def add_paths(self, paths: list[str]):
        keep = self.chk_structure.isChecked()
        incoming = collect_files_from_paths(paths, keep_structure=True)
        existing = {str(t.src).lower() for t in self.tasks}
        added = 0
        added_tasks = []
        for t in incoming:
            if str(t.src).lower() in existing:
                continue
            t.rel_dir = Path() if (not keep and t.rel_dir != Path()) else t.rel_dir
            self.tasks.append(t)
            existing.add(str(t.src).lower())
            added_tasks.append(t)
            added += 1
        self._rebuild_table()
        if added_tasks and hasattr(self.mw, "on_tasks_added"):
            self.mw.on_tasks_added(added_tasks)
        if added:
            self.mw.log(f"已添加 {added} 个文件到队列，当前共 {len(self.tasks)} 个文件")
            self.status_label.setText(f"已就绪：队列中共 {len(self.tasks)} 个文件，点击“开始批量脱敏”运行")

    def remove_selected(self):
        if self.is_running:
            return
        rows = sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)
        removed_paths = []
        for r in rows:
            if 0 <= r < len(self.table_items_view):
                t = self.table_items_view[r]
                if t in self.tasks:
                    self.tasks.remove(t)
                    removed_paths.append(str(t.src))
        if removed_paths and hasattr(self.mw, "on_tasks_removed"):
            self.mw.on_tasks_removed(removed_paths)
        self._rebuild_table()

    def clear_tasks(self):
        if self.is_running:
            return
        self.tasks.clear()
        self.table.setRowCount(0)
        self.table_items_view = []
        if hasattr(self.mw, "on_queue_cleared"):
            self.mw.on_queue_cleared()
        self._update_stats()
        self.progress.setValue(0)
        self.status_label.setText("就绪 — 添加文件后即可开始批量脱敏")

    def _apply_filter(self):
        kw = self.filter_edit.text().strip().lower()
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            hide = bool(kw and item and kw not in item.text().lower() and kw not in str(item.data(Qt.ItemDataRole.UserRole)).lower())
            self.table.setRowHidden(row, hide)

    def _rebuild_table(self):
        self.table.setRowCount(0)
        self.table_items_view: list[FileTask] = []
        for t in self.tasks:
            self._append_row(t)
        self._apply_filter()
        self._update_stats()

    def _append_row(self, t: FileTask):
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table_items_view.append(t)
        try:
            size = fmt_size(t.src.stat().st_size)
        except OSError:
            size = "-"
        vals = [t.src.name, size, t.src.suffix.lower().lstrip(".").upper(), t.status, str(t.hits) if t.status != "待处理" else "—", f"{t.elapsed:.2f}s" if t.status == "已完成" else "—", str(t.out_path.parent if t.out_path else "")]
        for col, val in enumerate(vals):
            item = QTableWidgetItem(val)
            item.setData(Qt.ItemDataRole.UserRole, str(t.src))
            item.setToolTip(str(t.src) if col == 0 else (str(t.out_path) if col == 6 and t.out_path else val))
            if col == 0:
                item.setForeground(QColor(TEXT))
            elif col in (1, 2, 4, 5):
                item.setForeground(QColor(TEXT_SEC))
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            if col == 3:
                item.setForeground(QColor(STATUS_COLORS.get(t.status, TEXT_SEC)))
            self.table.setItem(row, col, item)

    def refresh_task_row(self, task: FileTask):
        for row, t in enumerate(getattr(self, "table_items_view", [])):
            if t is task:
                for col, val in enumerate([
                    t.src.name, self.table.item(row, 1).text(), t.src.suffix.lower().lstrip(".").upper(),
                    t.status, str(t.hits) if t.status != "待处理" else "—",
                    f"{t.elapsed:.2f}s" if t.status != "待处理" else "—",
                    str(t.out_path.parent) if t.out_path else "",
                ]):
                    it = self.table.item(row, col)
                    if it:
                        it.setText(val)
                        if col == 3:
                            it.setForeground(QColor(STATUS_COLORS.get(t.status, TEXT_SEC)))
                        if col == 6 and t.out_path:
                            it.setToolTip(str(t.out_path))
                break
        self._update_stats()

    def _update_stats(self):
        done = sum(1 for t in self.tasks if t.status == "已完成")
        hits = sum(t.hits for t in self.tasks)
        seals = sum(t.seals for t in self.tasks)
        self.card_total.set_value(len(self.tasks), f"共 {len(self.tasks)} 个文件待处理")
        self.card_done.set_value(done, f"{max(0, len(self.tasks) - done)} 个未完成")
        self.card_hits.set_value(hits, "文字/实体脱敏处数")
        self.card_seals.set_value(seals, "OCR 图像中印章遮盖")

    def _refresh_output_preview(self):
        for row, t in enumerate(getattr(self, "table_items_view", [])):
            if t.status == "待处理":
                preview_dir = compute_output_path(t, {"output_dir": self.output_edit.text(), "naming_mode": self.naming_combo.currentData(), "suffix_text": self.suffix_edit.text(), "keep_structure": self.chk_structure.isChecked()}).parent
                it = self.table.item(row, 6)
                if it:
                    it.setText(str(preview_dir))
                    it.setToolTip(str(preview_dir))

    def _choose_output(self):
        d = QFileDialog.getExistingDirectory(self, "选择输出文件夹", self.output_edit.text())
        if d:
            self.output_edit.setText(d)

    def open_output_dir(self):
        path = self.output_edit.text().strip()
        if not path:
            return
        Path(path).mkdir(parents=True, exist_ok=True)
        os.startfile(path) if hasattr(os, "startfile") else QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def _on_context_menu(self, pos):
        menu = QMenu(self)
        act_remove = menu.addAction("移除选中文件")
        act_clear_done = menu.addAction("清除已完成的记录")
        menu.addSeparator()
        act_open_out = menu.addAction("打开选中文件的输出目录")
        act_open_src = menu.addAction("打开源文件所在位置")
        chosen = menu.exec(self.table.viewport().mapToGlobal(pos))
        if chosen == act_remove:
            self.remove_selected()
        elif chosen == act_clear_done and not self.is_running:
            self.tasks = [t for t in self.tasks if t.status != "已完成"]
            self._rebuild_table()
        elif chosen == act_open_out:
            for i in self.table.selectedIndexes():
                t = self.table_items_view[i.row()]
                d = (t.out_path.parent if t.out_path else Path(self.output_edit.text()))
                Path(d).mkdir(parents=True, exist_ok=True)
                os.startfile(str(d))
                break
        elif chosen == act_open_src:
            for i in self.table.selectedIndexes():
                t = self.table_items_view[i.row()]
                if os.path.exists(t.src.parent):
                    os.startfile(str(t.src.parent))
                break

    def _on_run_clicked(self):
        if self.is_running:
            self.stop_requested.emit()
        else:
            self.start_requested.emit()

    def set_mode_banner(self, text: str, level: str = "info"):
        colors = {
            "ok": ("rgba(59, 167, 118, 0.12)", "rgba(59, 167, 118, 0.5)", "#6EE7B7"),
            "warn": ("rgba(210, 153, 34, 0.13)", "rgba(210, 153, 34, 0.55)", "#FCD34D"),
            "err": ("rgba(229, 83, 75, 0.12)", "rgba(229, 83, 75, 0.5)", "#FCA5A5"),
            "info": ("rgba(77, 107, 254, 0.10)", "rgba(77, 107, 254, 0.35)", "#B9C8FF"),
        }
        bg, border, fg = colors.get(level, colors["info"])
        self.mode_banner.setStyleSheet(f"background-color: {bg}; border: 1px solid {border}; color: {fg}; border-radius: 7px; padding: 8px 12px; font-size: 12px;")
        self.mode_banner.setText(text)

    def _on_workflow_changed(self, _idx=None):
        self._update_run_button_text()

    def _update_run_button_text(self):
        if self.is_running:
            return
        is_review = self.workflow_combo.currentData() == "review"
        self.btn_run.setText("开始识别复核" if is_review else "开始批量脱敏")
        self.btn_review.setEnabled(True)

    def set_running(self, running: bool):
        self.is_running = running
        self.btn_run.setEnabled(True)
        self.btn_run.setText("停止任务" if running else "")
        if not running:
            self._update_run_button_text()
        self.btn_run.setObjectName("dangerBtn" if running else "primaryBtn")
        self.btn_run.style().unpolish(self.btn_run)
        self.btn_run.style().polish(self.btn_run)
        self.btn_remove.setDisabled(running)
        self.btn_clear.setDisabled(running)
        self.btn_retry_failed.setDisabled(running)
        self.btn_review.setDisabled(running)
        self.preset_combo.setDisabled(running)
        self.workflow_combo.setDisabled(running)
