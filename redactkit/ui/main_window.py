from __future__ import annotations

import os
import threading
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QHBoxLayout, QLabel, QMainWindow, QMessageBox, QPushButton,
    QStackedWidget, QVBoxLayout, QWidget,
)

from .. import APP_TITLE, __version__
from ..core.pipeline import apply_tasks, run_batch, scan_tasks
from ..core.schemas import icon_path, is_local_or_private_url
from ..core.settings import SettingsStore, default_output_dir
from ..core.task_store import TaskStore
from .license_dialog import LicenseDialog
from .pages.engine_page import EnginePage
from .pages.logs_page import LogsPage
from .pages.redact_page import RedactPage
from .pages.rules_page import RulesPage
from .theme import SUCCESS
from .review_dialog import ReviewDialog
from .widgets import StartupChoiceDialog


class BatchWorker(QThread):
    progress = Signal(float, str)
    task_updated = Signal(object)
    log = Signal(str, str)
    batch_finished = Signal(list, str)

    def __init__(self, tasks, settings: dict, mode: str = "direct", parent=None):
        super().__init__(parent)
        self.tasks = tasks
        self.settings = settings
        self.mode = mode
        self.cancel_event = threading.Event()

    def stop(self):
        self.cancel_event.set()

    def run(self):
        try:
            cb_progress = lambda pct, msg: self.progress.emit(pct, msg)
            cb_task = lambda t: self.task_updated.emit(t)
            cb_log = lambda msg, lvl: self.log.emit(msg, lvl)
            if self.mode == "scan":
                results = scan_tasks(self.tasks, self.settings, progress_cb=cb_progress, task_updated_cb=cb_task, log_cb=cb_log, cancel_event=self.cancel_event)
            elif self.mode == "apply":
                results = apply_tasks(self.tasks, self.settings, progress_cb=cb_progress, task_updated_cb=cb_task, log_cb=cb_log, cancel_event=self.cancel_event)
            else:
                results = run_batch(self.tasks, self.settings, progress_cb=cb_progress, file_done_cb=lambda i, t: self.task_updated.emit(t), log_cb=cb_log, cancel_event=self.cancel_event)
        except Exception as exc:
            self.log.emit(f"批处理异常中断：{exc}", "ERROR")
            results = self.tasks
        self.batch_finished.emit(results, self.mode)


class MainWindow(QMainWindow):
    def __init__(self, enable_startup_prompt: bool = True):
        super().__init__()
        self.enable_startup_prompt = enable_startup_prompt
        self._allow_hard_exit = enable_startup_prompt
        self._closing = False
        self.store = SettingsStore()
        self.settings = self.store.dict
        self.worker: BatchWorker | None = None
        self.review_dialog: ReviewDialog | None = None
        self.license_dialog: LicenseDialog | None = None
        self.task_store = TaskStore()

        self.setWindowTitle(APP_TITLE)
        if icon_path().exists():
            self.setWindowIcon(QIcon(str(icon_path())))
        self.resize(1340, 880)
        self.setMinimumSize(1120, 760)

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
        brand_row.setContentsMargins(16, 0, 12, 18)
        brand_row.setSpacing(10)
        logo = QLabel()
        haili_path = icon_path().parent / "haili_mark.png"
        logo_path = haili_path if haili_path.exists() else icon_path()
        if logo_path.exists():
            logo.setPixmap(QPixmap(str(logo_path)).scaled(36, 36, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        name_col = QVBoxLayout()
        name_col.setSpacing(0)
        bn = QLabel("小海脱敏助手")
        bn.setObjectName("brandTitle")
        bn.setStyleSheet("font-size: 17px;")
        bs = QLabel("XIAOHAI REDACT")
        bs.setObjectName("brandSub")
        bs.setStyleSheet("letter-spacing: 1px;")
        name_col.addWidget(bn)
        name_col.addWidget(bs)
        brand_row.addWidget(logo)
        brand_row.addLayout(name_col)
        brand_row.addStretch(1)
        sb_lay.addLayout(brand_row)

        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        self.nav_btns = []
        for i, label in enumerate(["批量脱敏", "识别规则", "接入 AI", "运行日志"]):
            btn = QPushButton(label)
            btn.setObjectName("navBtn")
            btn.setCheckable(True)
            btn.clicked.connect(lambda checked=False, idx=i: self.switch_page(idx))
            self.nav_group.addButton(btn, i)
            sb_lay.addWidget(btn)
            self.nav_btns.append(btn)
        self.nav_btns[0].setChecked(True)
        sb_lay.addSpacing(12)

        btn_license = QPushButton("开源协议与模型许可")
        btn_license.setObjectName("navBtn")
        btn_license.clicked.connect(self.open_license_dialog)
        sb_lay.addWidget(btn_license)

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
        self.engine_page.ai_verified_changed.connect(self._on_ai_verified_changed)
        self._sync_engine_badge()
        self.refresh_ai_status()
        self._startup_prompt_shown = False
        self._startup_dlg = None
        if self.enable_startup_prompt:
            QTimer.singleShot(350, self.show_startup_prompt)
            QTimer.singleShot(1600, self.engine_page.schedule_initial_check)

        self.redact_page.start_requested.connect(self.start_batch)
        self.redact_page.stop_requested.connect(self.stop_batch)
        self.redact_page.review_requested.connect(lambda: self.open_review_dialog(auto=False))
        self.redact_page.retry_failed_requested.connect(self.retry_failed_tasks)

        self._restore_tasks_from_store()

        self.log(f"小海脱敏助手 {__version__} 已启动（绿色便携模式，配置目录：{self.store.config_dir}）")
        self.log("内置离线模型：PP-OCRv4（Apache-2.0）、YuNet 人脸检测（MIT）；支持接入 Kimi / DeepSeek / GPT 及内网 OpenAI 兼容接口")

    # ---- persistence & restore ----
    def _restore_tasks_from_store(self):
        try:
            loaded = self.task_store.load_tasks()
        except Exception as exc:
            self.log(f"读取历史任务库失败：{exc}", "WARN")
            return
        if not loaded:
            return
        for t, plan in loaded:
            t.plan = plan
            if plan is None and t.status == "待复核":
                t.status = "待处理"
            self.redact_page.tasks.append(t)
        self.redact_page._rebuild_table()
        n_plans = sum(1 for t in self.redact_page.tasks if t.plan is not None)
        self.log(f"已从本地任务库恢复 {len(self.redact_page.tasks)} 个历史队列文件（其中 {n_plans} 个带识别结果/复核草稿，可直接打开“复核与导出”）")

    def on_tasks_added(self, added_tasks):
        for t in added_tasks:
            self.task_store.save_task(t, None)

    def on_tasks_removed(self, src_paths):
        self.task_store.delete_tasks(src_paths)

    def on_queue_cleared(self):
        self.task_store.remove_statuses(("待处理", "处理中", "识别中", "待复核", "已完成", "失败", "已取消", "导出中"))

    def persist_task(self, t):
        try:
            self.task_store.save_task(t, t.plan)
        except Exception as exc:
            self.log(f"任务持久化写入失败：{exc}", "WARN")

    def on_review_plan_updated(self, task):
        self.persist_task(task)
        self.redact_page.refresh_task_row(task)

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

    def show_startup_prompt(self, force: bool = False):
        if self._startup_prompt_shown and not force:
            return
        self._startup_prompt_shown = True
        dlg = StartupChoiceDialog(self)
        dlg.choice_made.connect(self._on_startup_choice)
        self._startup_dlg = dlg
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def _on_startup_choice(self, choice: str):
        self._startup_dlg = None
        if choice == "ai":
            self.switch_page(2)
            if not self.settings.get("ai_verified"):
                self.engine_page.set_link_banner("run", "请按下面三步操作：① 选服务商（默认模型已配好）→ ② 粘贴 API Key → ③ 点「一键接入 AI」")
            self.engine_page.ai_api_key.setFocus()
            self.engine_page.ai_api_key.selectAll()
        elif choice == "local":
            self.engine_page._use_local_only()
            self.switch_page(0)
        else:
            self.refresh_ai_status()

    def open_license_dialog(self):
        if self.license_dialog is not None:
            self.license_dialog.show()
            self.license_dialog.raise_()
            self.license_dialog.activateWindow()
            return
        self.license_dialog = LicenseDialog(self)
        self.license_dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.license_dialog.show()

    def _sync_engine_badge(self):
        self.refresh_ai_status()

    def _on_ai_verified_changed(self, ok: bool, msg: str, sig: str):
        self.refresh_ai_status()

    def refresh_ai_status(self):
        s = self.settings
        ai_text = bool(s.get("use_ai_text"))
        ai_vis = bool(s.get("use_ai_vision"))
        ai_on = ai_text or ai_vis
        from ..core.settings import ai_config_signature
        verified = bool(s.get("ai_verified")) and s.get("ai_verified_sig") == ai_config_signature(s)

        if not ai_on:
            base_txt = "当前识别引擎：本地离线规则 + PP-OCRv4 OCR + 本地视觉检测（未启用 AI）"
            self.redact_page.set_mode_banner(base_txt, "info")
            self.engine_dot_label.setText("● 本地离线引擎运行中")
        elif verified:
            tags = []
            if ai_text:
                tags.append(f"AI文本 {s.get('ai_model')}")
            if ai_vis:
                tags.append(f"AI视觉 {s.get('ai_vision_model') or s.get('ai_model')}")
            base_txt = f"当前识别引擎：本地离线兜底 + {' + '.join(tags)} · ✔ 已验证接入连通"
            self.redact_page.set_mode_banner(base_txt, "ok")
            self.engine_dot_label.setText(f"● AI 已接入：{s.get('ai_model') if ai_text else s.get('ai_vision_model')}")
        else:
            tags = []
            if ai_text:
                tags.append(f"AI文本({s.get('ai_model')})")
            if ai_vis:
                tags.append(f"AI视觉({s.get('ai_vision_model') or s.get('ai_model')})")
            self.redact_page.set_mode_banner(
                f"当前识别引擎：已勾选 {' + '.join(tags)}，但尚未确认连通 — 可去「接入 AI」页一键接入/测试；若接口不通会自动回退本地离线引擎完成",
                "warn",
            )
            self.engine_dot_label.setText("● AI 已勾选（待验证/将自动回退）")

        ocr_state = "OCR v4 开" if s.get("ocr_enabled", True) else "OCR 关"
        seal_state = "印章 开" if s.get("redact_seals") else "印章 关"
        self.engine_sub_label.setText(f"{ocr_state} · {seal_state}")

    def rules_modified_from_preset(self, pid: str, types: list[str], seal: bool):
        self.settings["preset_id"] = pid
        self.settings["entity_types"] = list(types)
        self.settings["redact_seals"] = seal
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
        self.refresh_ai_status()

    # ---- cloud AI privacy consent（一次确认记住授权；强制置顶防遮挡锁死） ----
    def _cloud_consent_action(self, s: dict, parent_widget=None) -> str:
        if not (s.get("use_ai_text") or s.get("use_ai_vision")):
            return "cloud"
        if is_local_or_private_url(s.get("ai_base_url", "")):
            return "cloud"
        if s.get("ai_privacy_consent"):
            return "cloud"

        box = QMessageBox(parent_widget or self)
        box.setWindowFlags(box.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
        box.setWindowModality(Qt.WindowModality.ApplicationModal)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("云端 AI 外传确认（仅首次确认一次）")
        box.setText(
            f"您已开启 AI 识别功能：\n服务地址：{s.get('ai_base_url')}\n文本模型：{s.get('ai_model')}\n视觉模型：{s.get('ai_vision_model')}\n\n"
            "识别阶段未脱敏的原文文本（或页面图片）会发送至该外部服务器。\n"
            "确认材料非涉密且允许外传后，选择下方按钮："
        )
        btn_ok = box.addButton("同意使用云端 AI（记住不再询问）", QMessageBox.ButtonRole.AcceptRole)
        btn_local = box.addButton("本次仅用本地引擎继续（不调用 AI）", QMessageBox.ButtonRole.ActionRole)
        btn_no = box.addButton("取消任务", QMessageBox.ButtonRole.RejectRole)
        box.show()
        box.raise_()
        box.activateWindow()
        box.exec()
        clicked = box.clickedButton()
        if clicked == btn_ok:
            s["ai_privacy_consent"] = True
            self.engine_page.chk_ai_consent.setChecked(True)
            self.save_settings()
            return "cloud"
        if clicked == btn_local:
            return "local_once"
        return "cancel"

    def start_batch(self):
        try:
            self._start_batch_impl()
        except Exception as exc:
            import traceback
            traceback.print_exc()
            self.log(f"启动批量脱敏失败（界面异常）：{exc}", "ERROR")
            self.redact_page.set_running(False)
            self.redact_page.status_label.setText(f"启动失败：{exc}")
            box = QMessageBox(self)
            box.setWindowFlags(box.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
            box.setIcon(QMessageBox.Icon.Critical)
            box.setWindowTitle("启动失败（错误详情）")
            box.setText(f"点击开始脱敏时发生异常，已停止启动。错误信息：\n{exc}\n\n可打开“运行日志”页查看详情，或切换到「本次仅用本地引擎」重试。")
            box.show()
            box.raise_()
            box.activateWindow()
            box.exec()

    def _start_batch_impl(self):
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

        action = self._cloud_consent_action(s)
        if action == "cancel":
            self.redact_page.status_label.setText("已取消本次任务")
            return

        mode = "scan" if s.get("workflow_mode", "review") == "review" else "direct"
        target_tasks = list(self.redact_page.tasks)
        self._launch_worker(target_tasks, mode, local_once=(action == "local_once"))

    def retry_failed_tasks(self):
        self._collect_all_page_settings()
        failed = [t for t in self.redact_page.tasks if t.status == "失败"]
        if not failed:
            QMessageBox.information(self, "没有失败项", "当前队列中没有失败的任务。")
            return
        action = self._cloud_consent_action(self.settings)
        if action == "cancel":
            return
        mode = "scan" if self.settings.get("workflow_mode", "review") == "review" else "direct"
        self._launch_worker(failed, mode, keep_other_tasks=True, local_once=(action == "local_once"))

    def _launch_worker(self, target_tasks: list, mode: str, keep_other_tasks: bool = False, local_once: bool = False):
        s_run = dict(self.settings)
        if local_once:
            s_run["use_ai_text"] = False
            s_run["use_ai_vision"] = False
            self.log("按您的选择：本次仅使用本地离线引擎运行（不调用云端 AI，不改变保存的 AI 设置）", "INFO")
        for t in target_tasks:
            t.status = "待处理"
            t.hits = 0
            t.by_type = {}
            t.error = ""
            t.elapsed = 0.0
            t.seals = 0
            if mode in ("scan", "direct"):
                t.plan = None
        self.redact_page._rebuild_table()

        self.worker = BatchWorker(target_tasks, s_run, mode=mode, parent=self)
        self.worker.progress.connect(self._on_progress)
        self.worker.task_updated.connect(self._on_task_updated)
        self.worker.log.connect(self.log)
        self.worker.batch_finished.connect(self._on_batch_finished)
        self.redact_page.set_running(True)
        self.redact_page.progress.setValue(0)
        self.redact_page.status_label.setText("正在启动本地脱敏引擎…" if mode != "apply" else "正在按复核结果导出文件…")
        verb = {"scan": "开始并发识别", "apply": "开始按复核结果导出", "direct": "开始直接批量脱敏"}[mode]
        from ..core.pipeline import _describe_active_engines
        engine_desc = _describe_active_engines(s_run)
        self.log(f"{verb}：共 {len(target_tasks)} 个文件，引擎=[{engine_desc}]（输出目录：{s_run['output_dir']}）")
        self.redact_page.status_label.setText(f"已启动（{engine_desc}），正在处理第 1 个文件…")
        self.worker.start()

    def start_apply_from_review(self, dlg: ReviewDialog):
        try:
            self._start_apply_from_review_impl(dlg)
        except Exception as exc:
            self.log(f"复核导出启动失败：{exc}", "ERROR")
            dlg.set_export_running(False)
            QMessageBox.critical(dlg, "导出启动失败", f"启动导出时发生错误：\n{exc}")

    def _start_apply_from_review_impl(self, dlg: ReviewDialog):
        if self.worker and self.worker.isRunning():
            QMessageBox.information(dlg, "任务运行中", "当前已有后台任务在运行，请稍候。")
            return
        # 同步主页面输出目录设置（复核窗内修改过也已写入 self.settings）
        self.rules_page.save_to_settings(self.settings)
        self.redact_page.save_to_settings(self.settings)
        if dlg.settings.get("output_dir"):
            self.settings["output_dir"] = dlg.settings["output_dir"]
        self.save_settings()

        target = list(dlg.tasks)
        dlg.set_export_running(True)
        self._launch_worker(target, "apply")

    def stop_batch(self):
        if self.worker and self.worker.isRunning():
            self.worker.stop()
            self.redact_page.btn_run.setDisabled(True)
            self.redact_page.btn_run.setText("正在停止…")
            self.redact_page.status_label.setText("正在停止任务（已取消排队项，最多 5 秒内自动强制恢复）…")
            self.log("收到停止请求：正在立即取消排队任务与可中断网络请求…", "WARN")
            QTimer.singleShot(5000, self._force_stop_if_still_running)

    def _force_stop_if_still_running(self):
        w = self.worker
        if w is None or not w.isRunning():
            return
        # 5 秒还没停（例如卡在 C++ OCR 或底层 socket 读取）：直接强制终止工作线程，恢复软件可操作
        self.log("后台任务在 5 秒内未自行停止，已触发强制停止看门狗，立即恢复界面。", "WARN")
        for sig in (w.progress, w.task_updated, w.log, w.batch_finished):
            try:
                sig.disconnect()
            except Exception:
                pass
        try:
            w.terminate()
            w.wait(1000)
        except Exception:
            pass
        w.setParent(None)
        w.deleteLater()
        self.worker = None

        for t in self.redact_page.tasks:
            if t.status in ("处理中", "识别中", "导出中"):
                t.status = "已取消"
            self.redact_page.refresh_task_row(t)
            self.persist_task(t)
        self.redact_page.set_running(False)
        self.redact_page.btn_run.setEnabled(True)
        self.redact_page.progress.setValue(0)
        self.redact_page.status_label.setText("任务已停止（已强制终止卡住的后台线程）。界面已恢复，可继续操作或正常退出软件。")

    def _on_progress(self, pct: float, msg: str):
        self.redact_page.progress.setValue(int(max(0, min(100, pct)) * 10))
        if self.worker and not self.worker.cancel_event.is_set():
            self.redact_page.status_label.setText(f"处理中 ({pct:.0f}%) — {msg}")

    def _on_task_updated(self, t):
        if getattr(self, '_closing', False):
            return
        self.redact_page.refresh_task_row(t)
        self.persist_task(t)

    def _on_batch_finished(self, results: list, mode: str):
        if getattr(self, '_closing', False):
            return
        self.redact_page.set_running(False)
        for t in results:
            self.persist_task(t)
            self.redact_page.refresh_task_row(t)

        if self.worker:
            self.worker.deleteLater()
            self.worker = None

        if mode == "scan":
            planned = [t for t in self.redact_page.tasks if t.plan is not None]
            ok = sum(1 for t in results if t.status == "待复核")
            fail = sum(1 for t in results if t.status == "失败")
            canc = sum(1 for t in results if t.status == "已取消")
            self.redact_page.status_label.setText(f"识别完成：{ok} 个待复核，失败 {fail} 个，取消 {canc} 个 — 请点击“复核与导出”查看并导出")
            self.log(f"识别阶段结束：待复核 {ok}，失败 {fail}，取消 {canc}")
            if planned and canc < len(results):
                QTimer.singleShot(250, lambda: self.open_review_dialog(auto=True))
            return

        if mode == "apply" and self.review_dialog is not None and self.review_dialog.isVisible():
            self.review_dialog.set_export_running(False)
            row = self.review_dialog.file_list.currentRow()
            self.review_dialog._load_file_list()
            self.review_dialog.file_list.setCurrentRow(max(0, min(row, self.review_dialog.file_list.count() - 1)))
            if self.review_dialog.current_task:
                self.review_dialog._reload_entity_table()

        ok = sum(1 for t in results if t.status == "已完成")
        fail = sum(1 for t in results if t.status == "失败")
        cancelled = sum(1 for t in results if t.status == "已取消")
        hits = sum(t.hits for t in results if t.status == "已完成")
        out_dir = self.settings.get("output_dir", "")
        if fail == 0 and cancelled == 0 and ok > 0:
            self.redact_page.progress.setValue(1000)
        self.redact_page.status_label.setText(f"导出结束：成功 {ok} 个，失败 {fail} 个，取消 {cancelled} 个，累计脱敏 {hits} 处")
        self.log(f"导出任务结束：成功 {ok}，失败 {fail}，取消 {cancelled}，输出目录：{out_dir}")

        parent = self.review_dialog if (self.review_dialog is not None and self.review_dialog.isVisible()) else self
        box = QMessageBox(parent)
        box.setWindowTitle("脱敏导出完成" if fail == 0 else "脱敏导出完成（含失败项）")
        box.setIcon(QMessageBox.Icon.Information if fail == 0 else QMessageBox.Icon.Warning)
        zero_hit_done = [t for t in results if t.status == "已完成" and t.hits == 0 and t.seals == 0]
        if hits == 0 or zero_hit_done:
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle("导出完成（警告：存在 0 命中文件）")
            box.setText(f"已完成 {ok} 个文件，但其中 {len(zero_hit_done)} 个文件识别命中为 0 处（本次总计 {hits} 处）。\n\n"
                        f"注意：0 命中不代表已完成脱敏！请打开输出文件人工核对是否已有黑框覆盖。\n"
                        f"（纯扫描 PDF 已强制 OCR；若文本型文件确无敏感信息也可能为 0。可在「接入 AI」页接入 AI 提升语义召回。）\n\n输出目录：{out_dir}")
        else:
            box.setText(f"成功 {ok} 个文件，失败 {fail} 个，取消 {cancelled} 个\n本次导出脱敏 {hits} 处敏感信息。\n\n输出目录：{out_dir}")
        btn_open = box.addButton("打开输出文件夹", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("关闭", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() == btn_open and out_dir:
            os.startfile(out_dir) if hasattr(os, "startfile") else None

    def open_review_dialog(self, auto: bool = False):
        planned = [t for t in self.redact_page.tasks if t.plan is not None and t.status not in ("失败", "识别中", "处理中")]
        if not planned:
            if not auto:
                QMessageBox.information(self, "暂无识别结果", "当前还没有可复核的识别结果。\n请先点击“开始识别复核”（流程选“先识别复核再导出”）。")
            return
        self._collect_all_page_settings()
        if self.review_dialog is not None:
            self.review_dialog.close()
            self.review_dialog = None
        dlg = ReviewDialog(self, planned, self.settings, parent=self)
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        dlg.export_requested.connect(lambda: self.start_apply_from_review(dlg))
        self.review_dialog = dlg
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def closeEvent(self, event):
        self._closing = True
        hard_exit_needed = False
        if self.worker is not None and self.worker.isRunning():
            self.worker.stop()
            if not self.worker.wait(2000):
                try:
                    self.worker.terminate()
                    self.worker.wait(500)
                except Exception:
                    pass
            hard_exit_needed = self.worker.isRunning()
        if self.review_dialog is not None:
            self.review_dialog._closing = True if hasattr(self.review_dialog, '_closing') else False
            try:
                self.review_dialog._close_pdf()
            except Exception:
                pass
            self.review_dialog.close()
        if self._startup_dlg is not None:
            try:
                self._startup_dlg.choice_made.disconnect()
            except Exception:
                pass
            self._startup_dlg.close()
            self._startup_dlg = None
        try:
            self._collect_all_page_settings()
        except Exception:
            pass
        try:
            self.task_store.close()
        except Exception:
            pass
        event.accept()
        # 若后台仍有卡死的 C++/socket 线程导致 Python 非守护线程阻止进程退出，150ms 后强制结束进程保证彻底退出
        if (hard_exit_needed or (self.worker is not None and self.worker.isRunning())) and getattr(self, "_allow_hard_exit", True):
            import os
            QTimer.singleShot(150, lambda: os._exit(0))
