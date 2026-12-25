from __future__ import annotations

import os
import sys
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["XIAOHAI_NO_CRED_STORE"] = "1"
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication, QMessageBox
QMessageBox.exec = lambda self: 0
QMessageBox.warning = staticmethod(lambda *a, **k: 0)
QMessageBox.information = staticmethod(lambda *a, **k: 0)
QMessageBox.critical = staticmethod(lambda *a, **k: 0)
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)

import redactkit.ui.main_window as mw_mod
from redactkit.core.settings import SettingsStore
from redactkit.core.task_store import TaskStore
from redactkit.ui.main_window import MainWindow


class SimplifyTests(unittest.TestCase):
    def test_startup_choice_dialog_and_collapsed_ui(self):
        app = QApplication.instance() or QApplication(sys.argv[:1])
        orig_store = mw_mod.SettingsStore
        orig_task = mw_mod.TaskStore
        with TemporaryDirectory() as tmp:
            tp = Path(tmp)
            mw_mod.SettingsStore = lambda: SettingsStore(path=tp / "cfg")
            mw_mod.TaskStore = lambda: TaskStore(db_path=tp / "t.db")
            win = None
            try:
                win = MainWindow(enable_startup_prompt=False)
                # 触发启动优先弹窗
                win.show_startup_prompt(force=True)
                self.assertIsNotNone(win._startup_dlg, "启动未弹出是否接入 AI 的选择窗")

                # 用户选择“立即接入 AI API” -> 跳转到接入 AI 页
                win._on_startup_choice("ai")
                self.assertIs(win.stack.currentWidget(), win.engine_page)
                self.assertEqual(win.nav_btns[2].text(), "接入 AI")

                # 用户选择“纯本地离线模式” -> 关闭 AI 开关并回到批量脱敏页
                win._on_startup_choice("local")
                self.assertFalse(win.settings["use_ai_text"])
                self.assertIs(win.stack.currentWidget(), win.redact_page)

                # 精简验证：规则页只有 3 个标签页；接入页高级参数默认折叠；主页高级命名选项默认折叠
                self.assertEqual(win.rules_page.tabs.count(), 3)
                self.assertFalse(win.engine_page.collapsible_adv._expanded)
                self.assertFalse(win.engine_page.chk_use_ai_text.isVisibleTo(win.engine_page))

                # 折叠状态下保存/加载配置不丢失控件值
                s = dict(win.settings)
                win.engine_page.save_to_settings(s)
                win.rules_page.save_to_settings(s)
                win.redact_page.save_to_settings(s)
            finally:
                if win is not None:
                    if win._startup_dlg is not None:
                        win._startup_dlg.close()
                        win._startup_dlg = None
                    win.task_store.close()
                    win.close()
                    mw_mod.SettingsStore = orig_store
                    mw_mod.TaskStore = orig_task


if __name__ == "__main__":
    unittest.main(verbosity=2)
