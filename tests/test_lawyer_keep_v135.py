from __future__ import annotations

import io
import json
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["XIAOHAI_NO_CRED_STORE"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import fitz
from PIL import Image, ImageDraw, ImageFont

from redactkit.core.ai_client import AIClient
from redactkit.core.detector import Detector
from redactkit.core.patterns import find_lawyer_names
from redactkit.core.pipeline import FileTask, run_batch
from redactkit.core.settings import default_config


class LawyerNameKeepTests(unittest.TestCase):
    def test_find_lawyer_names_patterns(self):
        text = (
            "委托诉讼代理人：陈思远，诉讼代理人王芳律师，代理律师：赵敏；"
            "受托人刘洋（海力律师事务所律师），落款：周明轩（重庆某某律师事务所律师）。"
        )
        names = find_lawyer_names(text)
        for expect in ("陈思远", "王芳", "赵敏", "刘洋", "周明轩"):
            self.assertIn(expect, names)
        self.assertNotIn("王芳律", names)
        self.assertNotIn("事务所", names)

    def test_local_rules_keep_lawyer_redact_party_and_nonlawyer_agent(self):
        cases = [
            (
                "委托代理合同：甲方（委托人）王建国，乙方海力律师事务所，代理律师：陈思远。"
                "陈思远律师负责代理王建国处理纠纷，王建国按期付费。",
                {"陈思远"},
                {"王建国"},
            ),
            (
                "授权委托书：委托人赵敏，受托人刘洋（海力律师事务所律师），委托诉讼代理人：周明轩。",
                {"刘洋", "周明轩"},
                {"赵敏"},
            ),
            (
                "民事调解书：原告胡仁超，被告朱永利，法定代理人王父，委托诉讼代理人：何晓玉律师。",
                {"何晓玉"},
                {"胡仁超", "朱永利", "王父"},
            ),
        ]
        det = Detector(default_config())
        for text, keep, redact in cases:
            ms = det.detect(text)
            persons = [m.text for m in ms if m.type_id == "PERSON"]
            for k in keep:
                self.assertNotIn(k, persons, f"律师姓名 {k} 不应被识别为脱敏目标：{persons}")
                self.assertNotIn(k, [m.text for m in ms], f"律师姓名 {k} 被其他规则误脱敏")
            for r in redact:
                self.assertIn(r, persons, f"非律师姓名 {r} 应继续脱敏：{persons}")

    def test_ai_ner_output_post_filtered_for_lawyers(self):
        client = AIClient("https://example.invalid/v1", api_key="sk-dummy", model="dummy")
        fake_json = json.dumps({"entities": [
            {"type": "PERSON", "text": "陈思远", "coref": "a"},
            {"type": "PERSON", "text": "王建国", "coref": "b"},
        ]}, ensure_ascii=False)
        client.chat = lambda *a, **k: fake_json
        text = "委托诉讼代理人：陈思远律师，代理当事人王建国处理案件。"
        out = client.ner(text, [{"id": "PERSON", "name": "姓名", "description": "人名"}])
        vals = [x["text"] for x in out]
        self.assertNotIn("陈思远", vals)
        self.assertIn("王建国", vals)

    def test_scanned_pdf_lawyer_kept_party_redacted_end_to_end(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            pdf_p = base / "授权委托书扫描.pdf"
            doc = fitz.open()
            font = ImageFont.truetype(r"C:\Windows\Fonts\simhei.ttf", 34)
            im = Image.new("RGB", (1400, 1754), "white")
            d = ImageDraw.Draw(im)
            rows = [
                "授权委托书",
                "委托人：胡仁超，身份证号50022919861009041X。",
                "受托人：陈思远，委托诉讼代理人：陈思远律师。",
                "现授权陈思远代理本人处理与华夏银行借款纠纷。",
            ]
            for i, line in enumerate(rows):
                d.text((90, 130 + i * 100), line, fill="black", font=font)
            # 右侧独立落款签名框（律师签名，无角色标签前缀）
            d.text((950, 1050), "陈思远", fill="black", font=font)
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=92)
            page = doc.new_page(width=595, height=842)
            page.insert_image(page.rect, stream=buf.getvalue())
            doc.save(str(pdf_p))
            doc.close()

            cfg = default_config()
            cfg["output_dir"] = str(base / "out")
            cfg["use_ai_text"] = False
            t = FileTask(src=pdf_p)
            run_batch([t], cfg)
            self.assertEqual(t.status, "已完成", t.error)
            ent_texts = [e["text"] for e in t.plan.get("entities", []) if not e.get("is_visual")]
            self.assertFalse(any("陈思远" in et for et in ent_texts), f"律师姓名进入脱敏实体清单：{ent_texts}")
            self.assertTrue(any("胡仁超" in et for et in ent_texts), f"当事人姓名未被识别：{ent_texts}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
