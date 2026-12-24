from __future__ import annotations

import os
import threading
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QHBoxLayout, QLabel, QMainWindow, QMessageBox, QPushButton,
    QStackedWidget, QVBoxLayout, QWidget,
)

from .. import APP_TITLE, __version__
from ..core.pipeline import run_batch
from ..core.schemas import icon_path
from ..core.settings import SettingsStore, default_output_dir, portable_root
from .pages.engine_page import EnginePage
from .pages.logs_page import LogsPage
from .pages.redact_page import RedactPage
from .pages.rules_page import RulesPage
from .theme import ACCENT, SUCCESS


class BatchWorker(QThread):
    progress = Signal(float, str)
    task_updated = Signal(object)
    log = Signal(str, str)
    batch_finished = Signal(list)

    def __init__(self, tasks, settings: dict, parent=None):
        super().__init__(parent)
        self.tasks = tasks
        self.settings = settings
        self.cancel_event = threading.Event()

    def stop(self):
        self.cancel_event.set()

    def run(self):
        try:
            results = run_batch(
                self.tasks, self.settings,
                progress_cb=lambda pct, msg: self.progress.emit(pct, msg),
                file_done_cb=lambda idx, task: self.task_updated.emit(task),
                log_cb=lambda msg, lvl: self.log.emit(msg, lvl),
                cancel_event=self.cancel_event,
            )
        except Exception as exc:
            self.log.emit(f"批处理异常中断：{exc}", "ERROR")
            results = self.tasks
        self.batch_finished.emit(results)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.store = SettingsStore()
        self.settings = self.store.dict
        self.worker: BatchWorker | None = None

        self.setWindowTitle(APP_TITLE)
        if icon_path().exists():
            self.setWindowIcon(QIcon(str(icon_path())))
        self.resize(1300, 860)
        self.setMinimumSize(1100, 740)

        root = QWidget()
        root.setObjectName("rootWidget")
        self.setCentralWidget(root)
        root_lay = QHBoxLayout(root)
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.setSpacing(0)

        # Sidebar
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(212)
        sb_lay = QVBoxLayout(sidebar)
        sb_lay.setContentsMargins(0, 20, 0, 16)
        sb_lay.setSpacing(4)

        brand_row = QHBoxLayout()
        brand_row.setContentsMargins(18, 0, 12, 18)
        brand_row.setSpacing(10)
        logo = QLabel()
        pix_path = icon_path()
        if pix_path.exists():
            logo.setPixmap(QPixmap(str(pix_path)).scaled(36, 36, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        name_col = QVBoxLayout()
        name_col.setSpacing(0)
        bn = QLabel("RedactKit")
        bn.setObjectName("brandTitle")
        bs = QLabel("LOCAL REDACTION")
        bs.setObjectName("brandSub")
        name_col.addWidget(bn)
        name_col.addWidget(bs)
        brand_row.addWidget(logo)
        brand_row.addLayout(name_col)
        brand_row.addStretch(1)
        sb_lay.addLayout(brand_row)

        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        self.nav_btns = []
        for i, label in enumerate(["批量脱敏", "识别规则", "引擎与模型", "运行日志"]):
            btn = QPushButton(label)
            btn.setObjectName("navBtn")
            btn.setCheckable(True)
            btn.clicked.connect(lambda checked=False, idx=i: self.switch_page(idx))
            self.nav_group.addButton(btn, i)
            sb_lay.addWidget(btn)
            self.nav_btns.append(btn)
        self.nav_btns[0].setChecked(True)
        sb_lay.addSpacing(16)

        # Quick preset card in sidebar
        side_tip = QLabel("数据边界")
        side_tip.setObjectName("mutedLabel")
        side_tip.setContentsMargins(20, 6, 16, 0)
        sb_lay.addWidget(side_tip)
        desc = QLabel("默认 100% 本机离线运行\n原始文件只读不改\n结果输出到指定文件夹")
        desc.setObjectName("mutedLabel")
        desc.setStyleSheet("color: #727E96; font-size: 11px; padding-left: 20px; line-height: 1.6;")
        sb_lay.addWidget(desc)

        sb_lay.addStretch(1)

        status_card = QFrame()
        status_card.setObjectName("card")
        status_card.setStyleSheet("QFrame#card { background-color: #121621; border: 1px solid #1E2536; border-radius: 9px; margin: 0 12px; }")
        sc_lay = QVBoxLayout(status_card)
        sc_lay.setContentsMargins(12, 10, 12, 10)
        sc_lay.setSpacing(5)
        self.engine_dot_label = QLabel("● 本地引擎就绪")
        self.engine_dot_label.setStyleSheet(f"color: {SUCCESS}; font-weight: 600; font-size: 12px; background: transparent;")
        self.engine_sub_label = QLabel("规则 + OCR 引擎")
        self.engine_sub_label.setStyleSheet("color: #8E98AE; font-size: 11px; background: transparent;")
        ver = QLabel(f"v{__version__}  ·  绿色便携版")
        ver.setStyleSheet("color: #5F6A82; font-size: 10px; background: transparent; font-family: Consolas;")
        sc_lay.addWidget(self.engine_dot_label)
        sc_lay.addWidget(self.engine_sub_label)
        sc_lay.addWidget(ver)
        sb_lay.addWidget(status_card)
        root_lay.addWidget(sidebar)

        # Pages stack
        self.stack = QStackedWidget()
        self.redact_page = RedactPage(self)
        self.rules_page = RulesPage(self)
        self.engine_page = EnginePage(self)
        self.logs_page = LogsPage(self)
        for p in (self.redact_page, self.rules_page, self.engine_page, self.logs_page):
            self.stack.addWidget(p)
        root_lay.addWidget(self.stack, 1)

        def _on_rules_modified():
            self.rules_page.save_to_settings(self.settings)
            self.redact_page.sync_preset_from_rules(self.settings)
            self._sync_engine_badge()

        self.rules_page.rules_modified.connect(_on_rules_modified)

        self.redact_page.load_from_settings(self.settings)
        self.rules_page.load_from_settings(self.settings)
        self.engine_page.load_from_settings(self.settings)
        self._sync_engine_badge()

        self.log(f"RedactKit {__version__} 已启动（绿色便携模式，配置目录：{self.store.config_dir}）")
        self.log("支持格式：PDF（文本层真脱敏 + 扫描件 OCR）、DOCX、XLSX、图片、TXT/CSV 等")

        self.redact_page.start_requested.connect(self.start_batch)
        self.redact_page.stop_requested.connect(self.stop_batch)

    # ---- helpers ----
    def log(self, msg: str, level: str = "INFO"):
        self.logs_page.append_log(msg, level)

    def save_settings(self):
        try:
            self.store.save(self.settings)
        except Exception as exc:
            self.log(f"保存配置失败：{exc}", "WARN")

    def switch_page(self, index: int):
        self.stack.setCurrentIndex(index)
        self.nav_btns[index].setChecked(True)
        self._sync_engine_badge()

    def _sync_engine_badge(self):
        if self.settings.get("use_has"):
            self.engine_dot_label.setText("● 本地规则 + HaS NER")
        else:
            self.engine_dot_label.setText("● 本地规则引擎就绪")
        ocr_state = "OCR 开启" if self.settings.get("ocr_enabled", True) else "OCR 关闭"
        seal_state = "印章检测开启" if self.settings.get("redact_seals") else "印章检测关闭"
        self.engine_sub_label.setText(f"{ocr_state} · {seal_state}")

    def rules_modified_from_preset(self, pid: str, types: list[str], seal: bool):
        self.settings["preset_id"] = pid
        self.settings["entity_types"] = list(types)
        self.settings["redact_seals"] = seal
        # 同步批量页预设下拉框
        pidx = self.redact_page.preset_combo.findData(pid)
        self.redact_page.preset_combo.blockSignals(True)
        if pidx >= 0:
            self.redact_page.preset_combo.setCurrentIndex(pidx)
        self.redact_page.preset_combo.blockSignals(False)
        self.engine_page.load_from_settings(self.settings)
        self.save_settings()
        names = {"general": "通用（默认）", "legal": "法律诉讼", "finance": "金融财务", "medical": "医疗健康"}
        self.log(f"已应用预设：{names.get(pid, pid)}（{len(types)} 个识别项）")

    def _collect_all_page_settings(self):
        self.rules_page.save_to_settings(self.settings)
        self.engine_page.save_to_settings(self.settings)
        self.redact_page.save_to_settings(self.settings)
        if not self.settings.get("output_dir"):
            self.settings["output_dir"] = default_output_dir()
        self.save_settings()
        self._sync_engine_badge()

    # ---- batch lifecycle ----
    def start_batch(self):
        self._collect_all_page_settings()
        s = self.settings
        if not self.redact_page.tasks:
            QMessageBox.information(self, "队列为空", "请先拖拽或点击“添加文件 / 添加文件夹”加入需要脱敏的文件。")
            return
        out_dir = Path(s["output_dir"]).expanduser()
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            QMessageBox.critical(self, "输出目录无效", f"无法创建输出文件夹：\n{out_dir}\n\n{exc}")
            return

        if not s.get("use_rules") and not s.get("use_has") and not s.get("custom_words") and not any(r.get("enabled") and r.get("pattern") for r in s.get("custom_regexes", [])) and not s.get("redact_seals"):
            QMessageBox.information(self, "未启用任何识别规则", "请至少开启“本地规则引擎”、“HaS NER”、“自定义敏感词”或“红色印章检测”中的一项。")
            return

        # 重置任务状态以完整重跑
        for t in self.redact_page.tasks:
            t.status = "待处理"
            t.hits = 0
            t.by_type = {}
            t.error = ""
            t.elapsed = 0.0
            t.seals = 0
        self.redact_page._rebuild_table()

        s_run = dict(s)
        self.worker = BatchWorker(list(self.redact_page.tasks), s_run, parent=self)
        self.worker.progress.connect(self._on_progress)
        self.worker.task_updated.connect(self.redact_page.refresh_task_row)
        self.worker.log.connect(self.log)
        self.worker.batch_finished.connect(self._on_batch_finished)
        self.redact_page.set_running(True)
        self.redact_page.progress.setValue(0)
        self.redact_page.status_label.setText("正在启动本地脱敏引擎…")
        self.log(f"开始批量脱敏：共 {len(self.redact_page.tasks)} 个文件 -> {s_run['output_dir']}")
        self.worker.start()

    def stop_batch(self):
        if self.worker and self.worker.isRunning():
            self.worker.stop()
            self.redact_page.status_label.setText("正在安全停止（完成当前页/当前文件后终止）…")
            self.log("收到停止请求，正在取消后续任务…", "WARN")

    def _on_progress(self, pct: float, msg: str):
        self.redact_page.progress.setValue(int(max(0, min(100, pct)) * 10))
        if self.worker and not self.worker.cancel_event.is_set():
            self.redact_page.status_label.setText(f"处理中 ({pct:.0f}%) — {msg}")

    def _on_batch_finished(self, results: list):
        self.redact_page.set_running(False)
        ok = sum(1 for t in results if t.status == "已完成")
        fail = sum(1 for t in results if t.status == "失败")
        cancelled = sum(1 for t in results if t.status == "已取消")
        hits = sum(t.hits for t in results)
        out_dir = self.settings.get("output_dir", "")
        self.redact_page.progress.setValue(1000 if fail == 0 and cancelled == 0 else self.redact_page.progress.value())
        self.redact_page.status_label.setText(
            f"处理结束：成功 {ok} 个，失败 {fail} 个，取消 {cancelled} 个，累计脱敏 {hits} 处"
        )
        self.log(f"批量任务结束：成功 {ok}，失败 {fail}，取消 {cancelled}，输出目录：{out_dir}")
        if self.worker:
            self.worker.deleteLater()
            self.worker = None

        box = QMessageBox(self)
        box.setWindowTitle("脱敏完成" if fail == 0 else "脱敏完成（含失败项）")
        box.setIcon(QMessageBox.Icon.Information if fail == 0 else QMessageBox.Icon.Warning)
        box.setText(f"成功 {ok} 个文件，失败 {fail} 个，取消 {cancelled} 个\n累计识别并脱敏 {hits} 处敏感信息。\n\n输出目录：{out_dir}")
        btn_open = box.addButton("打开输出文件夹", QMessageBox.ButtonRole.AcceptRole)
        btn_ok = box.addButton("关闭", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() == btn_open and out_dir:
            os.startfile(out_dir) if hasattr(os, "startfile") else None

    def closeEvent(self, event):
        if self.worker and self.worker.isRunning():
            ret = QMessageBox.question(self, "任务进行中", "批量脱敏仍在运行，确定停止并退出吗？")
            if ret != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.worker.stop()
            self.worker.wait(8000)
        self._collect_all_page_settings()
        event.accept()
