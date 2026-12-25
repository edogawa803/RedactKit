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
QMessageBox.information = staticmethod(lambda *a, **k: 0)
QMessageBox.warning = staticmethod(lambda *a, **k: 0)
QMessageBox.critical = staticmethod(lambda *a, **k: 0)
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)

import redactkit.core.ai_client as ai_mod
import redactkit.ui.main_window as mw_mod
from redactkit.core.ai_client import AIClient
from redactkit.core.settings import SettingsStore
from redactkit.core.task_store import TaskStore
from redactkit.ui.main_window import MainWindow


class _PartialModelsMock(BaseHTTPRequestHandler):
    seen_models = []

    def log_message(self, fmt, *args):
        pass

    def do_GET(self):
        if self.path.endswith("/models"):
            # 模拟用户账号：只开放 kimi-k2.6 和 kimi-k3 等，没有 moonshot-v1-8k
            ids = ["kimi-k2.6", "kimi-k2.7-code", "kimi-k3", "kimi-k3.1-pro", "kimi-k3.1-pro-highspeed"]
            data = json.dumps({"data": [{"id": m} for m in ids]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        model = body.get("model", "")
        type(self).seen_models.append(model)
        # 若客户端强行请求 moonshot-v1-8k 必须 404
        if model.startswith("moonshot-v1"):
            msg = json.dumps({"error": {"message": f"Not found the model {model} or Permission denied"}}).encode("utf-8")
            self.send_response(404)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(msg)))
            self.end_headers()
            self.wfile.write(msg)
            return

        # 验证 K2.6 客户端必须传 thinking: disabled
        extra_info = ""
        if model == "kimi-k2.6" and body.get("thinking", {}).get("type") == "disabled":
            extra_info = "thinking-off-ok"
        c = json.dumps({"entities": [], "note": extra_info}, ensure_ascii=False)
        data = json.dumps({"choices": [{"message": {"content": c}}], "usage": {"prompt_tokens": 5, "completion_tokens": 5}}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class AutoConnectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), _PartialModelsMock)
        cls.base_url = f"http://127.0.0.1:{cls.server.server_port}/v1"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def test_k26_extra_uses_thinking_disabled(self):
        c = AIClient("https://api.moonshot.cn/v1", model="kimi-k2.6")
        p = {"model": "kimi-k2.6", "messages": []}
        c._apply_provider_extras(p)
        self.assertEqual(p.get("thinking"), {"type": "disabled"})
        self.assertNotIn("reasoning_effort", p)
        self.assertNotIn("temperature", p)

        c3 = AIClient("https://api.moonshot.cn/v1", model="kimi-k3")
        p3 = {"model": "kimi-k3", "messages": []}
        c3._apply_provider_extras(p3)
        self.assertEqual(p3.get("reasoning_effort"), "low")
        self.assertNotIn("temperature", p3)

    def test_auto_select_and_connect_flow_with_partial_list(self):
        _PartialModelsMock.seen_models = []
        app = QApplication.instance() or QApplication(sys.argv[:1])
        orig_store = mw_mod.SettingsStore
        orig_task = mw_mod.TaskStore

        with TemporaryDirectory() as tmp:
            tp = Path(tmp)
            mw_mod.SettingsStore = lambda: SettingsStore(path=tp / "cfg")
            mw_mod.TaskStore = lambda: TaskStore(db_path=tp / "t.db")
            win = None
            orig_save_key = ai_mod.save_api_key
            # 测试不污染真实凭据管理器的 custom key
            mem_keys = {}
            ai_mod.save_api_key = lambda pid, k: (mem_keys.__setitem__(pid, ai_mod.clean_api_key(k)) or True)
            try:
                win = MainWindow(enable_startup_prompt=False)
                ep = win.engine_page
                idx = ep.ai_provider.findData("kimi")
                ep.ai_provider.setCurrentIndex(idx)
                # 模拟旧配置里残留的无效模型名
                ep.ai_model.blockSignals(True)
                ep.ai_model.setCurrentText("moonshot-v1-8k")
                ep.ai_model.blockSignals(False)
                ep.ai_base_url.setText(self.base_url)
                ep.ai_api_key.setText("sk-test-auto-flow-123456")

                ep.btn_connect_ai.click()
                t0 = time.time()
                from PySide6.QtCore import QEventLoop, QTimer
                loop = QEventLoop()
                def check():
                    if win.settings.get("ai_verified") and ep.ai_model.currentText() == "kimi-k2.6":
                        loop.quit()
                    elif time.time() - t0 > 20:
                        loop.quit()
                timer = QTimer()
                timer.timeout.connect(check)
                timer.start(50)
                loop.exec()
                timer.stop()

                self.assertTrue(win.settings.get("ai_verified"), f"一键自动接入未成功：{ep.ai_link_banner.text()}")
                self.assertEqual(ep.ai_model.currentText(), "kimi-k2.6", "应自动挑选账号实际支持的 kimi-k2.6 而非旧 moonshot-v1-8k")
                self.assertTrue(win.settings["use_ai_text"])
                # 发给测试接口的模型里不应再出现 moonshot-v1-8k
                self.assertNotIn("moonshot-v1-8k", _PartialModelsMock.seen_models, f"仍向 404 旧模型发送了请求：{_PartialModelsMock.seen_models}")
                self.assertIn("kimi-k2.6", _PartialModelsMock.seen_models)
                self.assertFalse(ep.btn_connect_ai.isEnabled() is False and ep.btn_connect_ai.text().startswith("正在"), "按钮未恢复可点击状态")
                print("\n[CONNECT] 自动选模接入成功，模型自动纠正为:", ep.ai_model.currentText())
            finally:
                ai_mod.save_api_key = orig_save_key
                if win is not None:
                    if win.worker is not None:
                        win.worker.stop()
                        win.worker.wait(5000)
                    win.task_store.close()
                    win.close()
                mw_mod.SettingsStore = orig_store
                mw_mod.TaskStore = orig_task


if __name__ == "__main__":
    unittest.main(verbosity=2)
