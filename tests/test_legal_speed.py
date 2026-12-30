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

import fitz
from docx import Document

from redactkit.core.pipeline import FileTask, run_batch, scan_tasks, apply_tasks
from redactkit.core.settings import default_config


class _SlowishMockAI(BaseHTTPRequestHandler):
    chat_calls = 0
    prompts = []

    def log_message(self, fmt, *args):
        pass

    def do_POST(self):
        type(self).chat_calls += 1
        length = int(self.headers.get("Content-Length", 0))
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        content = payload["messages"][-1]["content"]
        type(self).prompts.append(str(content))

        # 模拟每次请求耗时 0.35 秒（非推理快模型的典型延迟）
        time.sleep(0.35)
        txt = content.split("<text>")[-1].split("</text>")[0]
        ents = []
        if "夜枭成员甲" in txt:
            ents.append({"type": "CUSTOM:X" if False else "PERSON", "text": "夜枭成员甲", "coref": "y1"})
        # 用未被本地姓名规则覆盖的特殊称呼“苍穹行者”测试 AI 增量（映射为 PERSON）
        entities = []
        if "苍穹行者" in txt:
            entities.append({"type": "PERSON", "text": "苍穹行者", "coref": "c苍穹"})
        body = json.dumps({"choices": [{"message": {"content": json.dumps({"entities": entities}, ensure_ascii=False)}}], "usage": {"prompt_tokens": 100, "completion_tokens": 30}}, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class LegalSpeedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _SlowishMockAI.chat_calls = 0
        _SlowishMockAI.prompts = []
        cls.server = HTTPServer(("127.0.0.1", 0), _SlowishMockAI)
        cls.base_url = f"http://127.0.0.1:{cls.server.server_port}/v1"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def test_legal_defaults_blackbox_and_date_boundary(self):
        cfg = default_config()
        self.assertEqual(cfg["preset_id"], "legal")
        self.assertEqual(cfg["replacement_mode"], "blackbox")

        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            # 法律文本：签订日期不应涂黑，出生日期与当事人应涂黑
            src = base / "起诉.txt"
            src.write_text("合同签订日期为2025年6月18日，当事人：林晓峰，法定代表人：欧阳震华，出生日期：1985年4月12日，联系电话13812345678。", encoding="utf-8")
            cfg["output_dir"] = str(base / "out")
            t = FileTask(src=src)
            run_batch([t], cfg)
            self.assertEqual(t.status, "已完成", t.error)
            out = t.out_path.read_text(encoding="utf-8")
            self.assertIn("2025年6月18日", out, "泛合同签订日期不应被法律默认预设涂黑")
            self.assertIn("林晓峰", out, "姓名默认全保留")
            self.assertIn("欧阳震华", out, "法定代表人姓名也默认保留")
            self.assertNotIn("1985年4月12日", out, "出生日期应被遮盖")
            self.assertIn("█", out, "文本默认应使用黑方块覆盖")
            self.assertNotIn("[", out.split("出生日期：")[1][:6], "黑框模式不应输出方括号标签")

            # PDF 文本页应为纯黑填充框
            pdf_p = base / "合同.pdf"
            doc = fitz.open()
            pg = doc.new_page()
            pg.insert_textbox(fitz.Rect(40, 40, 550, 300), "证人：王建国 被告：林晓峰 电话13711112222", fontname="china-s", fontsize=14)
            doc.save(str(pdf_p))
            doc.close()
            tp = FileTask(src=pdf_p)
            run_batch([tp], cfg)
            self.assertEqual(tp.status, "已完成", tp.error)
            out_pdf = fitz.open(str(tp.out_path))
            drawings = out_pdf[0].get_drawings()
            black_fills = [d for d in drawings if d.get("fill") == (0.0, 0.0, 0.0)]
            txt_after = out_pdf[0].get_text()
            out_pdf.close()
            self.assertGreater(len(black_fills), 0, f"PDF 页未绘制纯黑框：fill 列表={[d.get('fill') for d in drawings]}")
            self.assertIn("王建国", txt_after)
            self.assertIn("林晓峰", txt_after)
            self.assertNotIn("13711112222", txt_after)

    def test_batch_ai_speedup_vs_per_paragraph(self):
        """验证跨段合并批量 AI 后：多段落文档的 AI 请求次数与总耗时相比逐段调用下降数倍。"""
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            docx_p = base / "长合同.docx"
            doc = Document()
            for i in range(40):
                doc.add_paragraph(f"第{i+1}条 本合同由苍穹行者（代号{i}）参与签署，各方应本着诚实信用原则履行相应义务并遵守相关约定条款。")
            doc.save(str(docx_p))

            _SlowishMockAI.chat_calls = 0
            _SlowishMockAI.prompts = []
            cfg = default_config()
            cfg.update({
                "output_dir": str(base / "out"),
                "use_ai_text": True,
                "ai_base_url": self.base_url,
                "ai_model": "fast-model",
                "ai_provider": "custom",
                "ai_focus_semantic": True,
                "scan_concurrency": 2,
                "keep_all_names": False,  # 本基准测试验证含 PERSON 的 AI 批量合并提速效果
            })
            t0 = time.time()
            t = FileTask(src=docx_p)
            run_batch([t], cfg)
            elapsed = time.time() - t0
            calls = _SlowishMockAI.chat_calls
            print(f"\n[BENCH] 40 段合同 -> AI 请求次数={calls}, 总耗时={elapsed:.2f}s")

            self.assertEqual(t.status, "已完成", t.error)
            # 旧模式每段 1 次 = 40 次（0.35s * 40 ≈ 14s+）；新模式合并批次应远少于 10 次
            self.assertLess(calls, 8, f"AI 请求次数未显著减少：{calls} 次（40 段仍逐段调用）")
            self.assertLess(elapsed, 6.0, f"AI 批量处理耗时仍过长：{elapsed:.2f}s")
            # 语义聚焦：发送给 AI 的 prompt 不应包含 PHONE 类型（电话交给本地正则）
            joined_prompts = "\n".join(_SlowishMockAI.prompts)
            self.assertIn("类型标识 PERSON", joined_prompts)
            self.assertNotIn("类型标识 PHONE", joined_prompts)
            # 输出文件确实把 AI 发现的代号名字黑块覆盖
            out_doc = Document(str(t.out_path))
            all_txt = "\n".join(p.text for p in out_doc.paragraphs)
            self.assertNotIn("苍穹行者", all_txt, "AI 语义识别出的代号名未被脱敏")
            self.assertIn("█", all_txt)


if __name__ == "__main__":
    unittest.main(verbosity=2)
