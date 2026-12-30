from __future__ import annotations

import os
import json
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

import cv2
import fitz
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from redactkit.core.ai_client import AIClient
from redactkit.core.detector import Detector
from redactkit.core.ocr_engine import detect_color_seals, detect_qr_codes
from redactkit.core.pipeline import FileTask, apply_tasks, scan_tasks
from redactkit.core.plan_engine import add_word_to_plan, apply_file_plan, scan_file
from redactkit.core.replacer import RedactionContext
from redactkit.core.settings import default_config
from redactkit.core.task_store import TaskStore


class _MockAIHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def do_GET(self):
        if self.path.endswith("/models"):
            body = json.dumps({"data": [{"id": "mock-text"}, {"id": "mock-vision"}]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        content = payload["messages"][-1]["content"]
        auth = self.headers.get("Authorization", "")

        if isinstance(content, list):
            # 视觉定位请求
            result_obj = {"boxes": [{"label": "人脸", "box": [200, 200, 400, 600]}]}
        else:
            text = content.split("<text>")[-1].split("</text>")[0]
            ents = []
            if "周明远" in text:
                ents.append({"type": "PERSON", "text": "周明远", "coref": "p1"})
            if "小周" in text:
                ents.append({"type": "PERSON", "text": "小周", "coref": "p1"})
            # 幻觉词不应被采纳
            ents.append({"type": "PERSON", "text": "原文里没有的幻觉人名", "coref": "p9"})
            result_obj = {"entities": ents}

        resp = {
            "choices": [{"message": {"role": "assistant", "content": json.dumps(result_obj, ensure_ascii=False)}}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 18},
        }
        body = json.dumps(resp).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class AdvancedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), _MockAIHandler)
        cls.base_url = f"http://127.0.0.1:{cls.server.server_port}/v1"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def test_custom_replacements_sem_tags_templates_regex_timeout(self):
        cfg = default_config()
        cfg.update({
            "replacement_mode": "structured",
            "custom_replacements": {"星辰机密代号": "【已隐去代号】"},
            "custom_entities": [{"enabled": True, "name": "商业秘密密级", "description": "标注为商业秘密的密级词"}],
            "custom_regexes": [{"enabled": True, "label": "回溯炸弹", "pattern": r"(a+)+$"}],
            "regex_timeout": 0.05,
            "tag_template_overrides": {"PHONE": "<联系号码_{index}>"},
            "entity_types": ["PHONE"],
        })
        det = Detector(cfg)
        text = "联系电话13812345678，内部代号星辰机密代号，测试回溯 " + "a" * 1200 + "!"
        t0 = time.time()
        ms = det.detect(text)
        self.assertLess(time.time() - t0, 3.0, "正则超时保护未生效")

        ctx = det.make_context()
        out, _ = ctx.apply_to_text(text, ms)
        self.assertIn("<联系号码_001>", out)
        self.assertIn("【已隐去代号】", out)

    def test_review_scan_plan_toggle_edit_and_manual_add(self):
        with TemporaryDirectory() as tmp:
            src = Path(tmp) / "案件.txt"
            out_dir = Path(tmp) / "out"
            src.write_text("原告：张三 证人：李四 电话：13812345678 公司代号：BlueSky2026", encoding="utf-8")
            cfg = default_config()
            cfg["keep_all_names"] = False  # 本用例验证复核页 PERSON 开关与改词功能，关闭全局名字保留
            cfg["output_dir"] = str(out_dir)
            t = FileTask(src=src)
            scan_tasks([t], cfg)
            self.assertEqual(t.status, "待复核")
            self.assertIsNotNone(t.plan)

            # 取消电话项的脱敏，修改姓名的替换词，补充漏掉的 BlueSky2026
            for e in t.plan["entities"]:
                if e["type_id"] == "PHONE":
                    e["enabled"] = False
                if e["type_id"] == "PERSON":
                    e["rep"] = "【当事人甲】"
            add_word_to_plan(t.plan, "BlueSky2026", "内部代号", "***机密***", src)

            apply_tasks([t], cfg)
            self.assertEqual(t.status, "已完成", t.error)
            out_text = t.out_path.read_text(encoding="utf-8")
            self.assertIn("13812345678", out_text, "取消勾选的电话不应被脱敏")
            self.assertIn("【当事人甲】", out_text)
            self.assertIn("原告：张三", out_text, "原告姓名应保留")
            self.assertIn("***机密***", out_text)
            self.assertNotIn("BlueSky2026", out_text)

    def test_task_store_persistence(self):
        with TemporaryDirectory() as tmp:
            db = Path(tmp) / "tasks.db"
            src = Path(tmp) / "a.txt"
            src.write_text("张三电话13812345678", encoding="utf-8")
            cfg = default_config()
            plan = scan_file(src, cfg)
            plan["entities"][0]["rep"] = "自定义X"
            store1 = TaskStore(db_path=db)
            store2 = None
            try:
                t = FileTask(src=src, status="待复核", hits=2, plan=plan)
                store1.save_task(t, plan)
                store1.close()

                store2 = TaskStore(db_path=db)
                loaded = store2.load_tasks()
            finally:
                store1.close()
                if store2 is not None:
                    store2.close()
            self.assertEqual(len(loaded), 1)
            lt, lp = loaded[0]
            self.assertIsNotNone(lp)
            self.assertEqual(lp["entities"][0]["rep"], "自定义X")

    def test_local_visual_detectors_and_red_ink(self):
        # 蓝章 + 红墨抑制不报错
        img = np.full((500, 800, 3), 255, dtype=np.uint8)
        cv2.circle(img, (600, 250), 120, (220, 80, 30), thickness=12)  # BGR 蓝色圆章
        seals = detect_color_seals(img, red=False, blue=True)
        self.assertGreaterEqual(len(seals), 1, "蓝章未被检测到")

        # 二维码
        enc = cv2.QRCodeEncoder_create()
        qr = enc.encode("HELLO-123456")
        canvas = np.full((300, 300, 3), 255, dtype=np.uint8)
        # 放大二维码像素
        big = cv2.resize(qr, (200, 200), interpolation=cv2.INTER_NEAREST)
        canvas[50:250, 50:250] = big if big.ndim == 3 else cv2.cvtColor(big, cv2.COLOR_GRAY2BGR)
        qrs = detect_qr_codes(canvas)
        self.assertGreaterEqual(len(qrs), 1, "二维码未被检测到")

        # 红墨抑制 + OCR
        im = Image.new("RGB", (1200, 360), "white")
        d = ImageDraw.Draw(im)
        f = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 32)
        d.text((30, 40), "合同编号：HT20260099 联系电话：13900001111", fill="black", font=f)
        d.ellipse([850, 30, 1150, 330], outline=(220, 30, 30), width=12)
        arr = cv2.cvtColor(np.array(im), cv2.COLOR_RGB2BGR)
        cfg = default_config()
        cfg["red_ink_suppress"] = True
        cfg["face_detect_enabled"] = True
        det = Detector(cfg)
        from redactkit.core.handlers.ocr_redact import analyze_image
        analysis = analyze_image(arr, det, cfg)
        found_phone = any("13900001111" in e["text"] for e in analysis["entities"])
        self.assertTrue(found_phone, f"OCR 未识别出电话：{analysis['entities']}")

    def test_ai_client_ner_vision_and_coref(self):
        client = AIClient(self.base_url, api_key="sk-test-key", model="mock-text")
        ok, ids, msg = client.list_models()
        self.assertTrue(ok, msg)
        self.assertIn("mock-text", ids)

        test_ok, test_msg = client.test_connection("mock-text")
        self.assertTrue(test_ok, test_msg)

        ents = client.ner("周明远和小周一起处理文件", [{"id": "PERSON", "name": "姓名", "description": "人名"}])
        texts = [e["text"] for e in ents]
        self.assertIn("周明远", texts)
        self.assertNotIn("原文里没有的幻觉人名", texts, "幻觉词未被过滤")

        # Detector + coref 一致性
        cfg = default_config()
        cfg.update({
            "keep_all_names": False,  # 本用例专门验证 AI PERSON 指代与替换映射机制
            "use_ai_text": True, "use_rules": False, "use_has": False,
            "ai_base_url": self.base_url, "ai_api_key": "sk-test-key", "ai_model": "mock-text",
        })
        det = Detector(cfg)
        text = "客户周明远与小周见面"
        ms = det.detect(text)
        ctx = det.make_context()
        red, _ = ctx.apply_to_text(text, ms)
        parts = red.split("与")
        self.assertEqual(parts[0].replace("客户", ""), parts[1].replace("见面", ""), f"同一 coref 未映射同一编号：{red}")
        self.assertGreater(client.prompt_tokens, 0)

        # 视觉定位坐标缩放（1000x500 图像，归一化 box [200,200,400,600] -> x0约200, y0约100）
        img = np.full((500, 1000, 3), 255, dtype=np.uint8)
        boxes = client.ground_visuals(img, ["人脸"], model="mock-vision")
        self.assertGreaterEqual(len(boxes), 1)
        lbl, r = boxes[0]
        self.assertEqual(lbl, "人脸")
        self.assertTrue(170 <= r[0] <= 205, f"坐标映射错误：{r}")
        self.assertTrue(70 <= r[1] <= 105, f"坐标映射错误：{r}")

        # 图像计划扫描与导出（含 AI 视觉框）
        with TemporaryDirectory() as tmp:
            p = Path(tmp) / "img.png"
            cv2.imwrite(str(p), img)
            cfg["use_ai_vision"] = True
            cfg["ai_vision_model"] = "mock-vision"
            cfg["ai_vision_labels"] = ["人脸"]
            plan = scan_file(p, cfg)
            vis_keys = [e["key"] for e in plan["entities"] if e.get("is_visual") and "AI:" in e["key"]]
            self.assertIn("VISUAL:AI:人脸", vis_keys)
            out_p = Path(tmp) / "out.png"
            apply_file_plan(p, out_p, plan, cfg)
            res = cv2.imread(str(out_p))
            # 原区域中心应被涂黑
            self.assertLess(float(res[200, 300].mean()), 30.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
