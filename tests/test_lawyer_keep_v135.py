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

    def test_local_rules_keep_lawyer_redact_other_sensitive_and_legal_rep(self):
        cases = [
            (
                "委托代理合同：甲方（委托人）王建国，乙方海力律师事务所，代理律师：陈思远。"
                "陈思远律师负责代理王建国处理纠纷，法定代表人：马国强。",
                {"陈思远", "王建国"},
                {"马国强"},
            ),
            (
                "授权委托书：委托人赵敏，受托人刘洋（海力律师事务所律师），委托诉讼代理人：周明轩。",
                {"赵敏", "刘洋", "周明轩"},
                set(),
            ),
            (
                "民事调解书：原告胡仁超，被告朱永利，法定代表人王父，委托诉讼代理人：何晓玉律师。",
                {"胡仁超", "朱永利", "何晓玉"},
                {"王父"},
            ),
        ]
        # v1.3.7 默认全部名字保留：所有姓名均不脱敏
        det_default = Detector(default_config())
        for text, *_ in cases:
            ms = det_default.detect(text)
            self.assertFalse([m for m in ms if m.type_id == "PERSON"], f"默认应保留全部自然人姓名：{ms}")

        # 关闭全局保留开关时，退回到按角色区分规则：律师/当事人保留，法定代表人/非保留监护人仍脱敏
        cfg = default_config()
        cfg["keep_all_names"] = False
        det = Detector(cfg)
        for text, keep, redact in cases:
            ms = det.detect(text)
            persons = [m.text for m in ms if m.type_id == "PERSON"]
            for k in keep:
                self.assertNotIn(k, persons, f"应保留姓名 {k} 不应被识别为脱敏目标：{persons}")
            for r in redact:
                self.assertIn(r, persons, f"未在保留范围的姓名 {r} 应继续脱敏：{persons}")

    def test_ai_ner_output_post_filtered_for_lawyers(self):
        client = AIClient("https://example.invalid/v1", api_key="sk-dummy", model="dummy")
        fake_json = json.dumps({"entities": [
            {"type": "PERSON", "text": "陈思远", "coref": "a"},
            {"type": "PERSON", "text": "马国强", "coref": "b"},
        ]}, ensure_ascii=False)
        client.chat = lambda *a, **k: fake_json
        text = "委托诉讼代理人：陈思远律师，法定代表人马国强。"
        out = client.ner(text, [{"id": "PERSON", "name": "姓名", "description": "人名"}])
        vals = [x["text"] for x in out]
        self.assertNotIn("陈思远", vals)
        self.assertIn("马国强", vals)

    def test_scanned_pdf_lawyer_and_party_kept_id_redacted(self):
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
            self.assertFalse(any("陈思远" in et or "胡仁超" in et for et in ent_texts), f"律师/委托人姓名进入脱敏清单：{ent_texts}")
            self.assertTrue(any("500229" in et for et in ent_texts), f"身份证号仍应脱敏：{ent_texts}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
