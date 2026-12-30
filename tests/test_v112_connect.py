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

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox
QMessageBox.exec = lambda self: 0
QMessageBox.warning = staticmethod(lambda *a, **k: 0)
QMessageBox.information = staticmethod(lambda *a, **k: 0)
QMessageBox.critical = staticmethod(lambda *a, **k: 0)
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)

import redactkit.core.ai_client as ai_mod
import redactkit.ui.main_window as mw_mod
from redactkit.core.ai_client import load_api_key, save_api_key
from redactkit.core.pipeline import FileTask
from redactkit.core.settings import SettingsStore
from redactkit.core.task_store import TaskStore
from redactkit.ui.main_window import MainWindow


class _AIRedactMock(BaseHTTPRequestHandler):
    calls = []

    def log_message(self, fmt, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        self.calls.append(payload)
        content = payload["messages"][-1]["content"]
        if isinstance(content, list):
            obj = {"boxes": []}
        else:
            txt = content.split("<text>")[-1].split("</text>")[0]
            entities_out = []
            if "唐云舟" in txt:
                entities_out.append({"type": "PERSON", "text": "唐云舟", "coref": "t"})
            if "晨曦密令" in txt:
                entities_out.append({"type": "ID_CARD", "text": "晨曦密令", "coref": None})
            obj = {"entities": entities_out}

        resp = {
            "choices": [{"message": {"content": json.dumps(obj, ensure_ascii=False)}}],
            "usage": {"prompt_tokens": 8, "completion_tokens": 12},
        }
        data = json.dumps(resp, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class ConnectAIFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _AIRedactMock.calls = []
        cls.server = HTTPServer(("127.0.0.1", 0), _AIRedactMock)
        cls.base_url = f"http://127.0.0.1:{cls.server.server_port}/v1"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def test_credential_non_empty_roundtrip(self):
        ok = save_api_key("pytest_v112", "sk-real-nonempty-abc123")
        self.assertTrue(ok)
        ai_mod._MEM_KEY_CACHE.clear()
        got = load_api_key("pytest_v112")
        self.assertEqual(got, "sk-real-nonempty-abc123")
        save_api_key("pytest_v112", "")

    def test_connect_button_and_ai_driven_redaction_with_nonempty_key(self):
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
                # 1. 模拟用户进入「接入 AI」页，选自定义服务商（指向本地 mock 地址避免公网），填非空 Key
                idx = ep.ai_provider.findData("custom")
                ep.ai_provider.setCurrentIndex(idx)
                ep.ai_base_url.setText(self.base_url)
                ep.ai_model.setCurrentText("mock-text")
                ep.ai_vision_model.setCurrentText("mock-vision")
                ep.ai_api_key.setText("sk-user-entered-nonempty-key-98765")

                # 点击「一键接入 AI」按钮 —— 自动开启 use_ai_text、保存 Key、自动测试连接
                ep.btn_connect_ai.click()

                # 等待后台测试结果回调返回
                t0 = time.time()
                loop = QEventLoop()
                def chk():
                    if time.time() - t0 > 20:
                        loop.quit()
                    elif ep.ai_verified_changed and win.settings.get("ai_verified"):
                        loop.quit()
                timer = QTimer()
                timer.timeout.connect(chk)
                timer.start(100)
                loop.exec()
                timer.stop()

                self.assertTrue(win.settings.get("ai_verified"), f"一键接入后未验证成功：{ep.ai_link_banner.text()}")
                self.assertTrue(win.settings.get("use_ai_text"), "一键接入后应自动开启 AI 文本识别")
                self.assertTrue(win.settings.get("ai_privacy_consent"), "一键接入后应记住授权")
                # 凭据管理器里真实写入了非空 Key
                self.assertEqual(load_api_key(ep.ai_provider.currentData()), "sk-user-entered-nonempty-key-98765")
                # 确认 config/settings.json 里没有明文 Key
                saved_json = (tp / "cfg" / "settings.json").read_text(encoding="utf-8")
                self.assertNotIn("sk-user-entered-nonempty-key-98765", saved_json)

                # 2. 用已接入的 AI 跑批量脱敏：AI 识别“唐云舟”（规则字典未预设的姓名），本地不依赖人名规则识别它
                src = tp / "材料.txt"
                src.write_text("本项目成员代号人员：唐云舟，另注意机密代号。“晨曦密令”需隐去。", encoding="utf-8")
                t = FileTask(src=src)
                win.redact_page.tasks.append(t)
                win.redact_page._rebuild_table()
                win.redact_page.workflow_combo.setCurrentIndex(win.redact_page.workflow_combo.findData("direct"))
                win.redact_page.output_edit.setText(str(tp / "out"))

                loop2 = QEventLoop()
                def chk2():
                    if (win.worker is None or not win.worker.isRunning()) and t.status in ("已完成", "失败"):
                        loop2.quit()
                    elif time.time() - t_s > 40:
                        loop2.quit()
                t_s = time.time()
                timer2 = QTimer()
                timer2.timeout.connect(chk2)
                win.start_batch()
                timer2.start(100)
                loop2.exec()
                timer2.stop()

                self.assertEqual(t.status, "已完成", t.error)
                out_txt = t.out_path.read_text(encoding="utf-8")
                self.assertIn("唐云舟", out_txt, f"默认全部名字保留时 AI 识别的人名应保留：{out_txt}")
                self.assertNotIn("晨曦密令", out_txt, f"AI 识别出的非名称类敏感代号仍应脱敏：{out_txt}")
                self.assertGreater(len(_AIRedactMock.calls), 0, "未向 AI API 发送识别请求")

                # 3. 清理后连接临时库关闭
                save_api_key("custom", "")
            finally:
                if win is not None:
                    if win.worker is not None:
                        win.worker.wait(10000)
                        win.worker = None
                    win.task_store.close()
                    win.close()
                    mw_mod.SettingsStore = orig_store
                    mw_mod.TaskStore = orig_task


if __name__ == "__main__":
    unittest.main(verbosity=2)
