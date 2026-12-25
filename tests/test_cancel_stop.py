from __future__ import annotations

import json
import os
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["XIAOHAI_NO_CRED_STORE"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtWidgets import QApplication, QMessageBox

QMessageBox.exec = lambda self: 0
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
QMessageBox.information = staticmethod(lambda *a, **k: 0)
QMessageBox.critical = staticmethod(lambda *a, **k: 0)
QMessageBox.warning = staticmethod(lambda *a, **k: 0)

import redactkit.ui.main_window as mw_mod
from redactkit.ui.main_window import MainWindow
from redactkit.core.pipeline import FileTask, run_batch
from redactkit.core.settings import SettingsStore, default_config
from redactkit.core.task_store import TaskStore


class _VerySlowAI(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        self.rfile.read(length)
        time.sleep(4.0)  # 慢接口单次耗时 4 秒
        data = json.dumps({"choices": [{"message": {"content": '{"entities":[]}'}}], "usage": {}}).encode("utf-8")
        try:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except Exception:
            pass


class CancelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), _VerySlowAI)
        cls.base_url = f"http://127.0.0.1:{cls.server.server_port}/v1"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def test_cancel_returns_immediately_despite_slow_http(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            src_dir = base / "in"
            src_dir.mkdir()
            for i in range(10):
                (src_dir / f"合同{i}.txt").write_text(f"当事人：唐云舟，第{i}份协议内容。", encoding="utf-8")

            cfg = default_config()
            cfg.update({
                "output_dir": str(base / "out"),
                "use_ai_text": True,
                "use_rules": True,
                "ai_base_url": self.base_url,
                "ai_model": "slow-model",
                "ai_timeout": 15,
                "scan_concurrency": 2,
            })
            tasks = [FileTask(src=p) for p in sorted(src_dir.glob("*.txt"))]
            cancel_ev = threading.Event()

            t_start = time.time()
            holder = {}

            def _run():
                holder["res"] = run_batch(tasks, cfg, cancel_event=cancel_ev)

            th = threading.Thread(target=_run)
            th.start()
            time.sleep(0.8)  # 后台已经进入慢 AI 请求等待中
            cancel_sent_at = time.time()
            cancel_ev.set()
            th.join(timeout=2.0)
            back_in = time.time() - cancel_sent_at
            self.assertFalse(th.is_alive(), "取消后 2 秒内 run_batch 仍未返回（停止无效果）")
            self.assertLess(back_in, 1.5, f"取消返回耗时太久：{back_in:.2f}s")
            # 大量文件应被取消，且绝不默认生成报告
            self.assertTrue(any(t.status == "已取消" for t in tasks))
            self.assertEqual(list((base / "out").glob("脱敏报告_*.csv")), [])
            print(f"\n[CANCEL] 慢 AI 请求耗时 4s，发出停止后 {back_in:.3f}s 即返回调度。")

    def test_default_write_report_false_and_opt_in(self):
        cfg = default_config()
        self.assertFalse(cfg["write_report"])
        with TemporaryDirectory() as tmp:
            src = Path(tmp) / "a.txt"
            src.write_text("当事人：林晓峰 电话13711112222", encoding="utf-8")
            cfg["output_dir"] = str(Path(tmp) / "o1")
            run_batch([FileTask(src=src)], cfg)
            self.assertEqual(list(Path(cfg["output_dir"]).glob("脱敏报告_*.csv")), [])

            cfg["output_dir"] = str(Path(tmp) / "o2")
            cfg["write_report"] = True
            run_batch([FileTask(src=src)], cfg)
            self.assertEqual(len(list(Path(cfg["output_dir"]).glob("脱敏报告_*.csv"))), 1)

    def test_gui_stop_button_and_window_close_recover_fast(self):
        from PySide6.QtCore import QEventLoop, QTimer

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
                ep = win.engine_page
                ep.ai_base_url.setText(self.base_url)
                ep.ai_api_key.setText("sk-test-sandbox-only")
                ep.ai_model.setCurrentText("slow-model")
                ep.chk_use_ai_text.setChecked(True)
                ep.save_to_settings(win.settings)
                win.settings["ai_privacy_consent"] = True
                win.settings["use_ai_text"] = True
                win.settings["ai_model"] = "slow-model"
                win.settings["ai_base_url"] = self.base_url

                src = tp / "合同.txt"
                src.write_text("当事人：唐云舟 协议内容", encoding="utf-8")
                win.redact_page.workflow_combo.setCurrentIndex(1)  # direct
                win.redact_page.output_edit.setText(str(tp / "out"))
                t = FileTask(src=src)
                win.redact_page.tasks.append(t)
                win.redact_page._rebuild_table()

                win.start_batch()
                time.sleep(0.4)  # 确保已进入处理
                self.assertTrue(win.redact_page.is_running, "任务未进入运行状态")
                t_stop0 = time.time()
                win.stop_batch()
                self.assertFalse(win.redact_page.btn_run.isEnabled(), "点击停止后按钮未立即变为禁用/停止中")

                # 事件循环等待恢复（自行取消成功应很快，最坏 5 秒看门狗兜底）
                loop = QEventLoop()
                def check():
                    if not win.redact_page.is_running and (win.worker is None or not win.worker.isRunning()):
                        loop.quit()
                    elif time.time() - t_stop0 > 7.0:
                        loop.quit()
                timer = QTimer()
                timer.timeout.connect(check)
                timer.start(100)
                loop.exec()
                timer.stop()
                stop_recover_s = time.time() - t_stop0
                self.assertLess(stop_recover_s, 6.2, f"停止恢复超过 5 秒看门狗上限：{stop_recover_s:.2f}s")
                self.assertTrue(win.redact_page.btn_run.isEnabled(), "停止后按钮未恢复可用")
                self.assertFalse(win.redact_page.is_running)
                print(f"\n[GUI STOP] 停止后界面在 {stop_recover_s:.2f}s 内恢复可操作。")

                # 再启动一个慢任务然后直接关闭窗口，验证关闭窗口不卡死
                win.start_batch()
                time.sleep(0.3)
                t_close0 = time.time()
                win.close()
                close_s = time.time() - t_close0
                self.assertLess(close_s, 4.0, f"关闭窗口卡死耗时 {close_s:.2f}s")
                win = None  # 已关闭，避免 finally 重复关闭
                print(f"[GUI CLOSE] 运行中关闭窗口耗时 {close_s:.2f}s。")
            finally:
                if win is not None:
                    win._allow_hard_exit = False
                    win.close()
                mw_mod.SettingsStore = orig_store
                mw_mod.TaskStore = orig_task


if __name__ == "__main__":
    unittest.main(verbosity=2)
