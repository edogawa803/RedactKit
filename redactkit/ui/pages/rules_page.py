from __future__ import annotations

import re

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QRadioButton, QScrollArea, QTableWidget, QTableWidgetItem,
    QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget, QPlainTextEdit,
    QHeaderView,
)

from ...core.schemas import CATEGORIES, load_entity_types, load_presets
from ..theme import ACCENT, TEXT, TEXT_SEC


class RulesPage(QWidget):
    rules_modified = Signal()

    def __init__(self, main_window):
        super().__init__(main_window)
        self.mw = main_window
        self._loading = False
        self.et_data = load_entity_types()
        self._item_nodes: dict[str, QTreeWidgetItem] = {}
        self._cat_nodes: dict[str, QTreeWidgetItem] = {}
        self._radio_map = {}
        self._build_ui()

    def _card(self, title: str) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(9)
        t = QLabel(title)
        t.setObjectName("cardTitle")
        lay.addWidget(t)
        return card, lay

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 22)
        root.setSpacing(14)

        header = QHBoxLayout()
        tcol = QVBoxLayout()
        t = QLabel("识别规则与预设")
        t.setObjectName("pageTitle")
        s = QLabel("Schema 标签体系源自 RedactionEverything；本地规则离线可用，语义标签可开启 HaS NER")
        s.setObjectName("pageSub")
        tcol.addWidget(t)
        tcol.addWidget(s)
        header.addLayout(tcol)
        header.addStretch(1)
        self.btn_save = QPushButton("保存规则设置")
        self.btn_save.setObjectName("primaryBtn")
        self.btn_save.clicked.connect(self._on_save_clicked)
        header.addWidget(self.btn_save)
        root.addLayout(header)

        body = QHBoxLayout()
        body.setSpacing(14)

        # Left column
        left_widget = QWidget()
        left_col = QVBoxLayout(left_widget)
        left_col.setContentsMargins(0, 0, 0, 0)
        left_col.setSpacing(12)
        left_widget.setFixedWidth(330)

        preset_card, p_lay = self._card("行业预设（与上游一致）")
        self.preset_combo = QComboBox()
        for p in load_presets():
            self.preset_combo.addItem(p["name"], p["id"])
        self.preset_desc = QLabel()
        self.preset_desc.setObjectName("mutedLabel")
        self.preset_desc.setWordWrap(True)
        apply_btn = QPushButton("应用预设（覆盖当前勾选）")
        apply_btn.setObjectName("ghostBtn")
        apply_btn.clicked.connect(self._apply_selected_preset)
        self.preset_combo.currentIndexChanged.connect(self._update_preset_desc)
        self.chk_keep_all_names = QCheckBox("保留全部姓名与单位名称（自然人和法人不脱敏）")
        self.chk_keep_all_names.setToolTip("默认开启：所有自然人姓名、公司/律所/银行/机关等单位或机构名称一律保留；身份证号、电话、住址、账号、信用代码等仍正常脱敏。")
        p_lay.addWidget(self.preset_combo)
        p_lay.addWidget(self.preset_desc)
        p_lay.addWidget(apply_btn)
        p_lay.addWidget(self.chk_keep_all_names)
        left_col.addWidget(preset_card)

        mode_card, m_lay = self._card("文本脱敏替换策略")
        self.bg_group = QButtonGroup(self)
        modes = [
            ("blackbox", "黑框覆盖（推荐）", "PDF/图片涂纯黑框，文本用 ███ 黑块覆盖，最彻底干净"),
            ("smart", "智能编号", "如 [姓名一]、[电话二]，同一实体全文一致"),
            ("mask", "部分掩码", "如 张*、138****5678，保留部分首尾字符"),
            ("structured", "结构化标签", "如 <姓名[001]>、<身份证号[002]>"),
            ("custom", "自定义模板", "支持 {label} 和 {index} 占位变量"),
        ]
        for key, title, desc in modes:
            rb = QRadioButton(title)
            self.bg_group.addButton(rb)
            m_lay.addWidget(rb)
            self._radio_map[key] = rb
            d = QLabel("    " + desc)
            d.setObjectName("mutedLabel")
            d.setWordWrap(True)
            d.setStyleSheet("font-size: 11px; color: #7A849A;")
            m_lay.addWidget(d)
            m_lay.addSpacing(3)
        self._radio_map["blackbox"].setChecked(True)
        self.custom_tpl_edit = QLineEdit("【{label}】")
        self.custom_tpl_edit.setPlaceholderText("模板如 【{label}】")
        m_lay.addWidget(self.custom_tpl_edit)
        for rb in self._radio_map.values():
            rb.toggled.connect(self._toggle_custom_tpl)
        self.custom_tpl_edit.setVisible(False)
        left_col.addWidget(mode_card)

        img_card, i_lay = self._card("图像 / 扫描件遮盖")
        row = QHBoxLayout()
        row.addWidget(QLabel("文字遮盖"))
        self.img_method_combo = QComboBox()
        self.img_method_combo.addItem("纯色填充", "fill")
        self.img_method_combo.addItem("马赛克", "mosaic")
        self.img_method_combo.addItem("高斯模糊", "blur")
        row.addWidget(self.img_method_combo, 1)
        i_lay.addLayout(row)
        row2 = QHBoxLayout()
        row2.addWidget(QLabel("填充颜色"))
        self.img_color_combo = QComboBox()
        self.img_color_combo.addItem("纯黑 #000000", "#000000")
        self.img_color_combo.addItem("纯白 #FFFFFF", "#FFFFFF")
        row2.addWidget(self.img_color_combo, 1)
        i_lay.addLayout(row2)
        self.chk_pdf_label = QCheckBox("文本型 PDF 使用浅色底+标签样式")
        i_lay.addWidget(self.chk_pdf_label)
        from ..widgets import CollapsibleCard
        img_fold = CollapsibleCard("图像遮盖样式", img_card, hint="默认纯色填充", expanded=False)
        img_fold.setStyleSheet("QFrame#card { background: transparent; border: none; }")
        left_col.addWidget(img_fold)
        left_col.addStretch(1)

        left_scroll = QScrollArea()
        left_scroll.setWidgetResizable(True)
        left_scroll.setFrameShape(QFrame.Shape.NoFrame)
        left_scroll.setStyleSheet("QScrollArea { background-color: transparent; border: none; } QWidget#qt_scrollarea_viewport { background-color: transparent; }")
        left_widget.setStyleSheet("background-color: transparent;")
        left_scroll.setWidget(left_widget)
        left_scroll.viewport().setStyleSheet("background-color: transparent;")
        left_scroll.setFixedWidth(350)
        body.addWidget(left_scroll)

        # Right: tabs
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_schema_tab(), "识别范围（预设 / 勾选）")
        self.tabs.addTab(self._build_simple_supplement_tab(), "补充敏感词 / 指定替换")
        self.tabs.addTab(self._build_advanced_rules_tab(), "高级规则（正则 / 语义 / 模板）")
        body.addWidget(self.tabs, 1)
        root.addLayout(body, 1)

    def _build_schema_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        bar = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("搜索识别项名称、英文 ID 或说明…")
        self.search_edit.textChanged.connect(self._filter_tree)
        b_all = QPushButton("全选")
        b_none = QPushButton("清空")
        b_default = QPushButton("恢复默认")
        for b in (b_all, b_none, b_default):
            b.setObjectName("ghostBtn")
            bar.addWidget(b)
        bar.insertWidget(0, self.search_edit, 1)
        b_all.clicked.connect(lambda: self._set_all_checked(True))
        b_none.clicked.connect(lambda: self._set_all_checked(False))
        b_default.clicked.connect(self._check_defaults)
        lay.addLayout(bar)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(2)
        self.tree.setHeaderLabels(["识别类型（勾选启用）", "识别范围说明"])
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.tree.setColumnWidth(0, 250)

        by_cat: dict[str, list[tuple[str, dict]]] = {}
        for tid, cfg in self.et_data.items():
            by_cat.setdefault(cfg.get("category", "其他"), []).append((tid, cfg))

        for cat in CATEGORIES:
            items = by_cat.get(cat)
            if not items:
                continue
            cat_item = QTreeWidgetItem([f"{cat}（{len(items)}）", ""])
            cat_item.setFlags(cat_item.flags() | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsAutoTristate)
            cat_item.setCheckState(0, Qt.CheckState.Unchecked)
            self.tree.addTopLevelItem(cat_item)
            self._cat_nodes[cat] = cat_item
            for tid, cfg in items:
                label = f"{cfg['name']}  ({tid})"
                node = QTreeWidgetItem([label, (cfg.get("description") or "")[:70]])
                node.setFlags(node.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                node.setCheckState(0, Qt.CheckState.Checked if cfg.get("default_enabled") else Qt.CheckState.Unchecked)
                node.setToolTip(1, f"{cfg.get('description', '')}\n示例：{', '.join(cfg.get('examples', []))}")
                node.setData(0, Qt.ItemDataRole.UserRole, tid)
                node.setForeground(0, QColor(TEXT if node.checkState(0) == Qt.CheckState.Checked else "#7A849A"))
                cat_item.addChild(node)
                self._item_nodes[tid] = node
            cat_item.setExpanded(cat in ("基础身份", "联系方式", "账户财务"))

        self.tree.itemChanged.connect(self._on_item_changed)
        lay.addWidget(self.tree, 1)

        self.count_label = QLabel()
        self.count_label.setObjectName("mutedLabel")
        lay.addWidget(self.count_label)
        return w

    def _build_words_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(8)
        tip = QLabel("每行填写一个需要强制脱敏的词或短语（如特定当事人姓名、项目代号、商业秘密关键词）。\n字面精确匹配，优先级最高；即使不在上方 Schema 勾选列表中也会生效。")
        tip.setObjectName("mutedLabel")
        tip.setWordWrap(True)
        self.words_edit = QPlainTextEdit()
        self.words_edit.setPlaceholderText("例如：\n星辰机密计划\n内部代号甲")
        bar = QHBoxLayout()
        b_imp = QPushButton("从 txt 导入")
        b_exp = QPushButton("导出词库")
        b_clr = QPushButton("清空")
        for b in (b_imp, b_exp, b_clr):
            b.setObjectName("ghostBtn")
            bar.addWidget(b)
        bar.addStretch(1)
        b_imp.clicked.connect(self._import_words)
        b_exp.clicked.connect(self._export_words)
        b_clr.clicked.connect(self.words_edit.clear)
        lay.addWidget(tip)
        lay.addWidget(self.words_edit, 1)
        lay.addLayout(bar)
        return w

    def _build_regex_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(8)
        tip = QLabel("自定义正则：若正则包含捕获组 (…)，仅脱敏第 1 个捕获组内容（可将标签留在框外）；否则脱敏整个匹配。")
        tip.setObjectName("mutedLabel")
        tip.setWordWrap(True)
        self.regex_table = QTableWidget(0, 3)
        self.regex_table.setHorizontalHeaderLabels(["启用", "标签名称", "正则表达式"])
        self.regex_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.regex_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.regex_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        lay.addWidget(self.regex_table, 1)

        bar = QHBoxLayout()
        b_add = QPushButton("＋ 新增规则")
        b_del = QPushButton("删除选中行")
        b_del.setObjectName("ghostBtn")
        b_add.clicked.connect(lambda: self._add_regex_row("自定义标签", r"", True))
        b_del.clicked.connect(self._del_regex_row)
        bar.addWidget(b_add)
        bar.addWidget(b_del)
        bar.addStretch(1)
        lay.addLayout(bar)

        test_box = QFrame()
        test_box.setObjectName("card")
        tl = QVBoxLayout(test_box)
        tl.setContentsMargins(12, 10, 12, 10)
        t_lbl = QLabel("正则快速测试")
        t_lbl.setObjectName("cardTitle")
        tr = QHBoxLayout()
        self.test_input = QLineEdit()
        self.test_input.setPlaceholderText("输入一段测试文本…")
        b_test = QPushButton("运行测试")
        b_test.setObjectName("ghostBtn")
        b_test.clicked.connect(self._test_regexes)
        tr.addWidget(self.test_input, 1)
        tr.addWidget(b_test)
        self.test_result = QLabel("尚未运行测试")
        self.test_result.setObjectName("mutedLabel")
        self.test_result.setWordWrap(True)
        tl.addWidget(t_lbl)
        tl.addLayout(tr)
        tl.addWidget(self.test_result)
        lay.addWidget(test_box)
        return w

    def _build_simple_supplement_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(12)

        # 上半部分：最常见的补充敏感词
        top = QFrame()
        top.setObjectName("card")
        tl = QVBoxLayout(top)
        tl.setContentsMargins(14, 12, 14, 12)
        t1 = QLabel("1. 补充敏感词（最常用的补充脱敏方式：每行一个词，自动强制隐去）")
        t1.setObjectName("cardTitle")
        tip1 = QLabel("适合补充特定当事人小名/绰号、项目代号、内部编号前缀等。与上方识别范围叠加生效。")
        tip1.setObjectName("mutedLabel")
        self.words_edit = QPlainTextEdit()
        self.words_edit.setPlaceholderText("例如：\n星辰机密计划\n内部代号甲")
        wb = QHBoxLayout()
        b_imp = QPushButton("从 txt 导入")
        b_exp = QPushButton("导出词库")
        b_clr = QPushButton("清空")
        for b in (b_imp, b_exp, b_clr):
            b.setObjectName("ghostBtn")
        b_imp.clicked.connect(self._import_words)
        b_exp.clicked.connect(self._export_words)
        b_clr.clicked.connect(self.words_edit.clear)
        wb.addWidget(b_imp)
        wb.addWidget(b_exp)
        wb.addWidget(b_clr)
        wb.addStretch(1)
        tl.addWidget(t1)
        tl.addWidget(tip1)
        tl.addWidget(self.words_edit, 1)
        tl.addLayout(wb)
        lay.addWidget(top, 1)

        # 下半部分：指定替换映射
        bot = QFrame()
        bot.setObjectName("card")
        bl = QVBoxLayout(bot)
        bl.setContentsMargins(14, 12, 14, 12)
        t2 = QLabel("2. 指定固定替换（可选：把词 A 统一替换成指定文字 B）")
        t2.setObjectName("cardTitle")
        self.repl_map_table = QTableWidget(0, 2)
        self.repl_map_table.setHorizontalHeaderLabels(["原文中的敏感词（精确匹配）", "固定替换为"])
        self.repl_map_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.repl_map_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        rb = QHBoxLayout()
        b_add = QPushButton("＋ 添加一行")
        b_del = QPushButton("删除选中行")
        self._btn_del_pair = b_del
        b_del.setObjectName("ghostBtn")
        b_add.clicked.connect(lambda: self._add_pair_row("", ""))
        b_del.clicked.connect(self._del_table_row)
        rb.addWidget(b_add)
        rb.addWidget(b_del)
        rb.addStretch(1)
        bl.addWidget(t2)
        bl.addWidget(self.repl_map_table, 1)
        bl.addLayout(rb)
        lay.addWidget(bot, 1)
        return w

    def _build_advanced_rules_tab(self) -> QWidget:
        lay = QVBoxLayout()
        lay.setSpacing(10)

        # 高级语义标签卡片
        sem_card = QFrame()
        sem_card.setObjectName("card")
        sl = QVBoxLayout(sem_card)
        sl.setContentsMargins(12, 10, 12, 10)
        st = QLabel("自定义语义标签（告诉 AI / HaS 还要识别哪些抽象概念）")
        st.setObjectName("cardTitle")
        self.sem_table = QTableWidget(0, 3)
        self.sem_table.setHorizontalHeaderLabels(["启用", "标签名称（如：商业秘密密级）", "识别说明 / 判定标准"])
        self.sem_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.sem_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.sem_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.sem_table.setMinimumHeight(110)
        self.sem_table.setMaximumHeight(180)
        sb = QHBoxLayout()
        sb_add = QPushButton("＋ 添加语义标签")
        sb_del = QPushButton("删除选中行")
        sb_del.setObjectName("ghostBtn")
        sb_add.clicked.connect(self._add_sem_row_default)
        sb_del.clicked.connect(self._del_table_row)
        sb.addWidget(sb_add)
        sb.addWidget(sb_del)
        sb.addStretch(1)
        sl.addWidget(st)
        sl.addWidget(self.sem_table)
        sl.addLayout(sb)
        lay.addWidget(sem_card)

        # 正则与标签模板放入折叠面板，进一步减少默认视觉噪音
        from ..widgets import CollapsibleCard
        regex_wrap = self._build_regex_tab()
        tag_wrap = self._build_tag_tpl_tab()
        lay.addWidget(CollapsibleCard("自定义正则表达式（带超时保护）", regex_wrap, hint="按正则匹配敏感片段，默认折叠", expanded=False))
        lay.addWidget(CollapsibleCard("结构化标签模板自定义", tag_wrap, hint="修改 <姓名[001]> 这类输出格式，默认折叠", expanded=False))
        lay.addStretch(1)

        # 内部放进滚动区防止高度不够时挤压
        container = QWidget()
        cl = QVBoxLayout(container)
        cl.setContentsMargins(0, 0, 0, 0)
        while lay.count():
            item = lay.takeAt(0)
            if item.widget():
                cl.addWidget(item.widget())
        cl.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.viewport().setStyleSheet("background-color: transparent;")
        container.setStyleSheet("background-color: transparent;")
        scroll.setWidget(container)
        return scroll

    def _build_tag_tpl_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)
        tip = QLabel(
            "自定义结构化标签模板（仅对“结构化标签”替换方式生效）：每行写一条，格式为 类型ID = 模板。\n"
            "模板支持变量 {index}（三位序号）与 {label}（中文类型名）。示例：\n"
            "PERSON = <当事人[{index}]>\nPHONE = <联系方式-{index}>"
        )
        tip.setObjectName("mutedLabel")
        tip.setWordWrap(True)
        self.tag_tpl_edit = QPlainTextEdit()
        self.tag_tpl_edit.setPlaceholderText("PERSON = <当事人[{index}]>\nINSTITUTION_NAME = <涉案单位[{index}]>")
        bar = QHBoxLayout()
        b_fill = QPushButton("填入当前已勾选类型的默认模板供修改")
        b_fill.setObjectName("ghostBtn")
        b_clear = QPushButton("清空覆盖（恢复全部默认模板）")
        b_clear.setObjectName("ghostBtn")
        b_fill.clicked.connect(self._fill_default_tag_templates)
        b_clear.clicked.connect(self.tag_tpl_edit.clear)
        bar.addWidget(b_fill)
        bar.addWidget(b_clear)
        bar.addStretch(1)
        lay.addWidget(tip)
        lay.addWidget(self.tag_tpl_edit, 1)
        lay.addLayout(bar)
        return w

    def _add_pair_row(self, src: str, dst: str):
        r = self.repl_map_table.rowCount()
        self.repl_map_table.insertRow(r)
        self.repl_map_table.setItem(r, 0, QTableWidgetItem(src))
        self.repl_map_table.setItem(r, 1, QTableWidgetItem(dst))

    def _add_sem_row_default(self):
        self._add_sem_row(True, "", "")

    def _add_sem_row(self, enabled: bool, name: str, desc: str):
        r = self.sem_table.rowCount()
        self.sem_table.insertRow(r)
        chk = QCheckBox()
        chk.setChecked(enabled)
        self.sem_table.setCellWidget(r, 0, chk)
        self.sem_table.setItem(r, 1, QTableWidgetItem(name))
        self.sem_table.setItem(r, 2, QTableWidgetItem(desc))

    def _del_table_row(self):
        sender = self.sender()
        tbl = self.repl_map_table if sender is self._btn_del_pair else self.sem_table
        rows = sorted({i.row() for i in tbl.selectedIndexes()}, reverse=True)
        for r in rows:
            tbl.removeRow(r)

    def _fill_default_tag_templates(self):
        from ...core.schemas import tag_template
        lines = [f"{tid} = {tag_template(tid)}" for tid in sorted(self.et_data.keys()) if self._item_nodes.get(tid) and self._item_nodes[tid].checkState(0) == Qt.CheckState.Checked]
        self.tag_tpl_edit.setPlainText("\n".join(lines))

    # ---- logic ----
    def _update_preset_desc(self, idx):
        pid = self.preset_combo.itemData(idx)
        for p in load_presets():
            if p["id"] == pid:
                self.preset_desc.setText(f"{p['description']}（共 {len(p['types'])} 项）")
                return

    def _apply_selected_preset(self):
        pid = self.preset_combo.currentData()
        for p in load_presets():
            if p["id"] == pid:
                self._set_checked_types(set(p["types"]))
                self.mw.rules_modified_from_preset(p["id"], p["types"], bool(p.get("visual_seal", False)))
                self.rules_modified.emit()
                break

    def _on_item_changed(self, item: QTreeWidgetItem, col: int):
        if col == 0 and item.data(0, Qt.ItemDataRole.UserRole):
            checked = item.checkState(0) == Qt.CheckState.Checked
            item.setForeground(0, QColor(TEXT if checked else "#7A849A"))
        if self._loading or col != 0:
            return
        self.rules_modified.emit()
        self._refresh_count_label()

    def _toggle_custom_tpl(self, checked=None):
        self.custom_tpl_edit.setVisible(self._radio_map["custom"].isChecked())

    def _filter_tree(self, kw: str):
        kw = kw.strip().lower()
        for cat_item in self._cat_nodes.values():
            visible_children = 0
            for i in range(cat_item.childCount()):
                child = cat_item.child(i)
                match = (not kw) or (kw in child.text(0).lower()) or (kw in child.text(1).lower())
                child.setHidden(not match)
                visible_children += int(match)
            cat_item.setHidden(visible_children == 0)
        if kw:
            for cat_item in self._cat_nodes.values():
                if not cat_item.isHidden():
                    cat_item.setExpanded(True)

    def _set_all_checked(self, checked: bool):
        self._loading = True
        st = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        for node in self._item_nodes.values():
            node.setCheckState(0, st)
            node.setForeground(0, QColor(TEXT if checked else "#7A849A"))
        self._loading = False
        self.rules_modified.emit()
        self._refresh_count_label()

    def _set_checked_types(self, types: set[str]):
        self._loading = True
        for tid, node in self._item_nodes.items():
            checked = tid in types
            node.setCheckState(0, Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
            node.setForeground(0, QColor(TEXT if checked else "#7A849A"))
        self._loading = False
        self._refresh_count_label()

    def _check_defaults(self):
        defaults = {tid for tid, cfg in self.et_data.items() if cfg.get("default_enabled")}
        self._set_checked_types(defaults)
        self.rules_modified.emit()

    def _selected_types(self) -> list[str]:
        return [tid for tid, node in self._item_nodes.items() if node.checkState(0) == Qt.CheckState.Checked]

    def _refresh_count_label(self):
        self.count_label.setText(f"已启用 {len(self._selected_types())} / {len(self._item_nodes)} 个识别项")

    def _import_words(self):
        path, _ = QFileDialog.getOpenFileName(self, "导入敏感词库", "", "文本文件 (*.txt);;所有文件 (*)")
        if path:
            raw = open(path, "rb").read()
            for enc in ("utf-8-sig", "utf-8", "gb18030"):
                try:
                    text = raw.decode(enc)
                    break
                except UnicodeDecodeError:
                    continue
            else:
                text = raw.decode("utf-8", errors="ignore")
            existing = [l for l in self.words_edit.toPlainText().splitlines() if l.strip()]
            merged = list(dict.fromkeys(existing + [l.strip() for l in text.splitlines() if l.strip()]))
            self.words_edit.setPlainText("\n".join(merged))

    def _export_words(self):
        path, _ = QFileDialog.getSaveFileName(self, "导出敏感词库", "custom_words.txt", "文本文件 (*.txt)")
        if path:
            open(path, "w", encoding="utf-8-sig").write(self.words_edit.toPlainText())

    def _add_regex_row(self, label: str, pattern: str, enabled: bool):
        r = self.regex_table.rowCount()
        self.regex_table.insertRow(r)
        chk = QCheckBox()
        chk.setChecked(enabled)
        self.regex_table.setCellWidget(r, 0, chk)
        self.regex_table.setItem(r, 1, QTableWidgetItem(label))
        self.regex_table.setItem(r, 2, QTableWidgetItem(pattern))

    def _del_regex_row(self):
        rows = sorted({i.row() for i in self.regex_table.selectedIndexes()}, reverse=True)
        for r in rows:
            self.regex_table.removeRow(r)

    def _collect_regexes(self) -> list[dict]:
        out = []
        for r in range(self.regex_table.rowCount()):
            w = self.regex_table.cellWidget(r, 0)
            li = self.regex_table.item(r, 1)
            pi = self.regex_table.item(r, 2)
            out.append({
                "enabled": bool(w.isChecked()) if w else True,
                "label": li.text().strip() if li else "自定义",
                "pattern": pi.text().strip() if pi else "",
            })
        return out

    def _test_regexes(self):
        sample = self.test_input.text()
        findings = []
        for item in self._collect_regexes():
            if not item["enabled"] or not item["pattern"]:
                continue
            try:
                found = [m.group(1) if m.lastindex else m.group(0) for m in re.finditer(item["pattern"], sample)]
                if found:
                    findings.append(f"「{item['label']}」匹配 {len(found)} 处：{'、'.join(found[:8])}")
            except re.error as e:
                findings.append(f"「{item['label']}」正则语法错误：{e}")
        self.test_result.setText("\n".join(findings) if findings else "测试文本中未命中任何已启用的自定义正则")

    def _on_save_clicked(self):
        self.save_to_settings(self.mw.settings)
        self.mw.save_settings()
        self.mw.log("识别规则与替换策略已保存")

    def load_from_settings(self, s: dict):
        self._loading = True
        self._set_checked_types(set(s.get("entity_types", [])))
        self._loading = False
        self._refresh_count_label()

        mode = s.get("replacement_mode", "blackbox")
        rb = self._radio_map.get(mode, self._radio_map["blackbox"])
        rb.setChecked(True)
        self.custom_tpl_edit.setText(s.get("custom_template", "【{label}】"))
        self.custom_tpl_edit.setVisible(mode == "custom")

        idx = self.img_method_combo.findData(s.get("image_method", "fill"))
        self.img_method_combo.setCurrentIndex(max(0, idx))
        cidx = self.img_color_combo.findData(s.get("image_color", "#000000"))
        self.img_color_combo.setCurrentIndex(max(0, cidx))
        self.chk_pdf_label.setChecked(s.get("pdf_label_mode", True))
        self.chk_keep_all_names.setChecked(bool(s.get("keep_all_names", True)))

        self.words_edit.setPlainText("\n".join(s.get("custom_words", [])))

        self.regex_table.setRowCount(0)
        for item in s.get("custom_regexes", []):
            self._add_regex_row(item.get("label", "自定义"), item.get("pattern", ""), item.get("enabled", True))

        self.repl_map_table.setRowCount(0)
        for k, v in (s.get("custom_replacements") or {}).items():
            self._add_pair_row(str(k), str(v))

        self.sem_table.setRowCount(0)
        for c in (s.get("custom_entities") or []):
            self._add_sem_row(c.get("enabled", True), c.get("name", ""), c.get("description", ""))

        overrides = s.get("tag_template_overrides") or {}
        self.tag_tpl_edit.setPlainText("\n".join(f"{k} = {v}" for k, v in overrides.items()))

    def save_to_settings(self, s: dict):
        s["entity_types"] = self._selected_types()
        for key, rb in self._radio_map.items():
            if rb.isChecked():
                s["replacement_mode"] = key
                break
        s["custom_template"] = self.custom_tpl_edit.text().strip() or "【{label}】"
        s["image_method"] = self.img_method_combo.currentData()
        s["image_color"] = self.img_color_combo.currentData()
        s["pdf_label_mode"] = self.chk_pdf_label.isChecked()
        s["keep_all_names"] = self.chk_keep_all_names.isChecked()
        s["custom_words"] = list(dict.fromkeys(l.strip() for l in self.words_edit.toPlainText().splitlines() if l.strip()))
        s["custom_regexes"] = self._collect_regexes()

        repl_map = {}
        for r in range(self.repl_map_table.rowCount()):
            a = self.repl_map_table.item(r, 0)
            b = self.repl_map_table.item(r, 1)
            if a and a.text().strip():
                repl_map[a.text().strip()] = b.text() if b else ""
        s["custom_replacements"] = repl_map

        sems = []
        for r in range(self.sem_table.rowCount()):
            w = self.sem_table.cellWidget(r, 0)
            ni = self.sem_table.item(r, 1)
            di = self.sem_table.item(r, 2)
            name = ni.text().strip() if ni else ""
            if name:
                sems.append({"enabled": bool(w.isChecked()) if w else True, "name": name, "description": di.text().strip() if di else ""})
        s["custom_entities"] = sems

        overrides = {}
        for line in self.tag_tpl_edit.toPlainText().splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                k, v = k.strip(), v.strip()
                if k and v:
                    overrides[k] = v
        s["tag_template_overrides"] = overrides
