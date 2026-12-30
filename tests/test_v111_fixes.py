from __future__ import annotations

import json
import os
import sys
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["XIAOHAI_NO_CRED_STORE"] = "1"
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import fitz

from redactkit.core.ai_client import AI_PROVIDERS, AIClient
from redactkit.core.pipeline import FileTask, run_batch
from redactkit.core.settings import SettingsStore, default_config


class _StrictMockAI(BaseHTTPRequestHandler):
    fail_all = False

    def log_message(self, fmt, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        self.server.captured_payloads.append(body)

        if self.fail_all:
            self._reply(401, {"error": "invalid_api_key"}); return

        # 模拟 Kimi K3：不支持 temperature，也不支持 response_format（触发 400 剥离回退）
        if "temperature" in body:
            self._reply(400, {"error": "temperature is fixed to 1.0"}); return
        if "response_format" in body:
            self._reply(400, {"error": "response_format unsupported"}); return

        content = body["messages"][-1]["content"]
        if isinstance(content, list):
            obj = {"boxes": []}
        else:
            txt = content.split("<text>")[-1].split("</text>")[0]
            ents = []
            for val in ("欧阳明", "沈青"):
                if val in txt:
                    ents.append({"type": "PERSON", "text": val, "coref": "p_" + val})
            obj = {"entities": ents}
        self._reply(200, {
            "choices": [{"message": {"role": "assistant", "content": json.dumps(obj, ensure_ascii=False)}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 20},
        })

    def _reply(self, code, obj):
        data = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class FixTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _StrictMockAI.fail_all = False
        cls.server = HTTPServer(("127.0.0.1", 0), _StrictMockAI)
        cls.server.captured_payloads = []
        cls.base_url = f"http://127.0.0.1:{cls.server.server_port}/v1"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def test_provider_defaults_and_migration(self):
        for pid in ("kimi", "deepseek", "openai"):
            info = AI_PROVIDERS[pid]
            self.assertTrue(info.get("default_model"), pid)
            self.assertTrue(info.get("default_vision"), pid)

        with TemporaryDirectory() as tmp:
            store = SettingsStore(path=Path(tmp))
            # 写入模拟的旧版配置
            cfg = default_config()
            cfg.update({"ai_provider": "deepseek", "ai_base_url": "https://api.deepseek.com", "ai_model": "deepseek-chat", "ai_vision_model": ""})
            (Path(tmp) / "settings.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
            store2 = SettingsStore(path=Path(tmp))
            self.assertEqual(store2.dict["ai_model"], "deepseek-flash")
            self.assertEqual(store2.dict["ai_vision_model"], "deepseek-flash")
            store2.file.unlink(missing_ok=True)

    def test_ai_payload_params_and_400_fallback(self):
        ds = AIClient("https://api.deepseek.com", api_key="k", model="deepseek-flash", max_retries=1)
        p = {"model": "deepseek-flash", "messages": []}
        ds._apply_provider_extras(p)
        self.assertNotIn("temperature", p)
        self.assertEqual(p["thinking"], {"type": "disabled"})

        km = AIClient("https://api.moonshot.cn/v1", api_key="k", model="kimi-k3", max_retries=1)
        p2 = {"model": "kimi-k3", "messages": []}
        km._apply_provider_extras(p2)
        self.assertNotIn("temperature", p2)
        self.assertEqual(p2["reasoning_effort"], "low")

        # 真实调用 Mock（拒绝 temperature 与 response_format）应自动剥离并成功
        _StrictMockAI.fail_all = False
        self.server.captured_payloads.clear()
        c = AIClient(self.base_url, api_key="k", model="kimi-k3")
        c.base_url = self.base_url  # localhost url，不触发 kimi 预设 reasoning_effort，payload 仍无 temperature
        ents = c.ner("欧阳明在场", [{"id": "PERSON", "name": "姓名"}])
        self.assertTrue(any(e["text"] == "欧阳明" for e in ents))
        # 第二次请求已无 response_format
        self.assertNotIn("response_format", self.server.captured_payloads[-1])

    def test_ai_failure_circuit_breaker_batch_completes_fast(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            src_dir = base / "in"
            out_dir = base / "out"
            src_dir.mkdir()
            for i in range(6):
                (src_dir / f"doc{i}.txt").write_text(f"证人：张伟，电话1380000111{i}。再次联系张伟。", encoding="utf-8")

            # 直接指向会立即返回 401 的本地端口（本地回环马上拒绝）
            import socket
            with socket.socket() as sk:
                sk.bind(("127.0.0.1", 0))
                dead_port = sk.getsockname()[1]

            cfg = default_config()
            cfg.update({
                "output_dir": str(out_dir),
                "use_ai_text": True,
                "ai_base_url": f"http://127.0.0.1:{dead_port}/v1",
                "ai_model": "nonexistent",
                "ai_timeout": 30,
                "scan_concurrency": 2,
            })
            tasks = [FileTask(src=p) for p in sorted(src_dir.glob("*.txt"))]
            t0 = time.time()
            logs = []
            results = run_batch(tasks, cfg, log_cb=lambda m, l: logs.append(m))
            elapsed = time.time() - t0
            self.assertLess(elapsed, 15.0, f"AI 失败时批处理耗时过久：{elapsed:.1f}s")
            self.assertTrue(all(t.status == "已完成" for t in results), [t.error for t in results])
            for t in results:
                txt = t.out_path.read_text(encoding="utf-8")
                self.assertIn("张伟", txt, "姓名默认全保留不脱敏")
                self.assertNotIn(f"1380000111", txt, "电话仍应脱敏")
            self.assertTrue(any("熔断" in m for m in logs), f"日志中未见熔断提示：{logs}")

    def test_direct_batch_realtime_feedback(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            pdf_p = base / "multi.pdf"
            doc = fitz.open()
            for i in range(4):
                pg = doc.new_page()
                pg.insert_text((50, 50), f"第 {i+1} 页 电话 13812345678", fontname="china-s", fontsize=12)
            doc.save(str(pdf_p))
            doc.close()

            out_dir = base / "out"
            cfg = default_config()
            cfg.update({"output_dir": str(out_dir), "ocr_enabled": True, "use_ai_text": False})
            seen_statuses = []
            prog_vals = []
            t = FileTask(src=pdf_p)
            run_batch(
                [t], cfg,
                progress_cb=lambda p, m: prog_vals.append(p),
                file_done_cb=lambda i, tt: seen_statuses.append(tt.status),
            )
            self.assertEqual(t.status, "已完成")
            self.assertIn("处理中", seen_statuses, "任务开始时未立刻回调“处理中”状态")
            self.assertTrue(any(0 < p < 100 for p in prog_vals), f"没有中间进度回调：{prog_vals}")

    def test_gui_start_batch_button_end_to_end(self):
        """直接实例化 GUI 主窗口并调用“开始批量脱敏”按钮入口方法，验证不卡弹窗且完成任务。"""
        from PySide6.QtWidgets import QApplication, QMessageBox
        QMessageBox.exec = lambda self: 0
        QMessageBox.warning = staticmethod(lambda *a, **k: 0)
        QMessageBox.information = staticmethod(lambda *a, **k: 0)
        QMessageBox.critical = staticmethod(lambda *a, **k: 0)
        QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
        from PySide6.QtCore import QEventLoop, QTimer
        from redactkit.ui.main_window import MainWindow
        from redactkit.core.task_store import TaskStore
        from redactkit.core.settings import SettingsStore

        app = QApplication.instance() or QApplication(sys.argv[:1])
        with TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            src = tmp_p / "判决书模拟.txt"
            src.write_text("证人：林晓峰，电话13711112222。再次联系林晓峰。", encoding="utf-8")
            out_dir = tmp_p / "输出"

            win = MainWindow.__new__(MainWindow)
            # 走正常构造，但把持久化重定向到临时目录
            import redactkit.ui.main_window as mw_mod
            orig_store_cls = mw_mod.SettingsStore
            orig_task_cls = mw_mod.TaskStore
            mw_mod.SettingsStore = lambda: SettingsStore(path=tmp_p / "cfg")
            mw_mod.TaskStore = lambda: TaskStore(db_path=tmp_p / "t.db")
            win = None
            try:
                win = MainWindow(enable_startup_prompt=False)
                win.redact_page.workflow_combo.setCurrentIndex(win.redact_page.workflow_combo.findData("direct"))
                win.redact_page.output_edit.setText(str(out_dir))
                win.settings["use_ai_text"] = True
                win.settings["ai_base_url"] = "https://api.moonshot.cn/v1"  # 公网地址
                win.settings["ai_privacy_consent"] = True  # 已授权不应弹模态框阻塞
                win.settings["entity_types"] = list(win.settings.get("entity_types") or ["PERSON", "PHONE"])
                win.rules_page.save_to_settings(win.settings)
                win.engine_page.load_from_settings(win.settings)
                win.settings["use_ai_text"] = True  # 保持开启但指向一个无网络的假模型名来测试回退
                win.settings["ai_base_url"] = "http://127.0.0.1:9/v1"
                win.settings["ai_privacy_consent"] = True
                win.engine_page.ai_base_url.blockSignals(True)
                win.engine_page.ai_base_url.setText("http://127.0.0.1:9/v1")
                win.engine_page.ai_base_url.blockSignals(False)

                t = FileTask(src=src)
                win.redact_page.tasks.append(t)
                win.redact_page._rebuild_table()

                loop = QEventLoop()
                def check_done():
                    if win.worker is None and t.status in ("已完成", "失败", "已取消"):
                        loop.quit()
                    elif time.time() - start_t > 40:
                        loop.quit()
                start_t = time.time()
                timer = QTimer()
                timer.timeout.connect(check_done)
                timer.start(100)
                win.start_batch()
                timer.start(100)
                loop.exec()
                timer.stop()
                self.assertEqual(t.status, "已完成", t.error)
                out_txt = (out_dir / "判决书模拟_脱敏.txt").read_text(encoding="utf-8")
                self.assertIn("林晓峰", out_txt)
                self.assertNotIn("13711112222", out_txt)
                self.assertFalse(win.redact_page.is_running, "任务完成后运行状态未复位")
            finally:
                if win is not None:
                    if win.worker is not None:
                        win.worker.stop()
                        win.worker.wait(10000)
                        win.worker = None
                    win.task_store.close()
                    win.close()
                mw_mod.SettingsStore = orig_store_cls
                mw_mod.TaskStore = orig_task_cls


if __name__ == "__main__":
    unittest.main(verbosity=2)
