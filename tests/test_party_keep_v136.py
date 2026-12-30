from __future__ import annotations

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

from redactkit.core.ai_client import AIClient
from redactkit.core.detector import Detector
from redactkit.core.patterns import find_kept_party_orgs, find_lawyer_names
from redactkit.core.pipeline import FileTask, run_batch
from redactkit.core.settings import default_config


class PartyAndOrgKeepTests(unittest.TestCase):
    def test_orgs_and_persons_kept_but_numbers_address_redacted(self):
        det = Detector(default_config())
        text = (
            "民事调解书：申请人：华夏银行股份有限公司重庆分行，统一社会信用代码9150000090285585XK，"
            "住所地重庆市江北区江北城西大街27号，法定代表人：朱永利，委托诉讼代理人：陈思远。"
            "被申请人：胡仁超，身份证号50022919861009041X，住址重庆市城口县北大街30号。"
            "申请人华夏银行要求被申请人胡仁超偿还21529.48元。"
        )
        ms = det.detect(text)
        vals = [m.text for m in ms]
        # 当事人机构全称与简称、当事人自然人、律师全部保留
        for keep in ("华夏银行股份有限公司重庆分行", "华夏银行", "胡仁超", "陈思远"):
            self.assertNotIn(keep, vals, f"{keep} 不应脱敏：{vals}")
        self.assertFalse(any("华夏银行股份有限公司" in v for v in vals), f"机构名称仍被部分涂黑：{vals}")
        # 信用代码、身份证、地址、金额、非法定代表人角色保留范围外的姓名仍应脱敏
        self.assertIn("9150000090285585XK", vals)
        self.assertTrue(any("50022919861009041" in v for v in vals), f"身份证应脱敏：{vals}")
        self.assertTrue(any("江北城西大街27号" in v for v in vals), f"地址应脱敏：{vals}")
        self.assertTrue(any("21529.48" in v for v in vals), f"金额应脱敏：{vals}")
        # v1.3.7 默认所有名字保留：朱永利也保留；关闭 keep_all_names 后法定代表人朱永利仍脱敏
        self.assertNotIn("朱永利", vals, "默认全部名字保留，法定代表人姓名也保留")
        cfg2 = default_config()
        cfg2["keep_all_names"] = False
        vals2 = [m.text for m in Detector(cfg2).detect(text)]
        self.assertIn("朱永利", vals2, "关闭全局保留后法定代表人姓名恢复脱敏")

    def test_entrusted_and_trustee_entities_and_parties(self):
        det = Detector(default_config())
        text = (
            "委托代理合同：委托人：重庆宏图置业有限公司，受托人：北京正理律师事务所，"
            "当事人：四川长江集团有限公司。乙方（受托方）：周明律师。"
            "受托人重庆宏图置业有限公司与委托人四川长江集团有限公司确认合同。"
        )
        vals = [m.text for m in det.detect(text)]
        for keep in ("重庆宏图置业有限公司", "北京正理律师事务所", "四川长江集团有限公司", "周明"):
            self.assertNotIn(keep, vals, f"{keep} 应保留不脱敏，实际脱敏列表：{vals}")
        self.assertEqual(find_kept_party_orgs(text) >= {"重庆宏图置业有限公司", "北京正理律师事务所", "四川长江集团有限公司"}, True)
        self.assertIn("周明", find_lawyer_names(text))

    def test_ai_post_filter_keeps_party_orgs(self):
        client = AIClient("https://example.invalid/v1", api_key="sk-dummy", model="dummy")
        fake_json = json.dumps({"entities": [
            {"type": "INSTITUTION_NAME", "text": "华夏银行股份有限公司重庆分行", "coref": "c1"},
            {"type": "PERSON", "text": "胡仁超", "coref": "p1"},
            {"type": "ADDRESS", "text": "重庆市江北区北大街27号", "coref": "a1"},
        ]}, ensure_ascii=False)
        client.chat = lambda *a, **k: fake_json
        text = "申请人：华夏银行股份有限公司重庆分行，被申请人：胡仁超，住所地重庆市江北区北大街27号。"
        out = client.ner(text, [
            {"id": "INSTITUTION_NAME", "name": "机构"}, {"id": "PERSON", "name": "姓名"}, {"id": "ADDRESS", "name": "地址"},
        ])
        vals = [x["text"] for x in out]
        self.assertNotIn("华夏银行股份有限公司重庆分行", vals)
        self.assertNotIn("胡仁超", vals)
        self.assertIn("重庆市江北区北大街27号", vals)

    def test_text_pdf_end_to_end_party_kept_id_removed(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            pdf_p = base / "所函样例.pdf"
            doc = fitz.open()
            pg = doc.new_page(width=595, height=842)
            lines = [
                "律师事务所函",
                "委托人：华夏银行股份有限公司重庆分行",
                "受托人：重庆海力律师事务所 指派律师：陈思远",
                "当事人：胡仁超 身份证号50022919861009041X 电话13812345678",
                "本所律师陈思远代理当事人胡仁超参加诉讼，委托人华夏银行股份有限公司重庆分行知悉。",
            ]
            for i, ln in enumerate(lines):
                pg.insert_text((40, 60 + i * 28), ln, fontname="china-s", fontsize=12)
            doc.save(str(pdf_p))
            doc.close()

            cfg = default_config()
            cfg["output_dir"] = str(base / "out")
            t = FileTask(src=pdf_p)
            run_batch([t], cfg)
            self.assertEqual(t.status, "已完成", t.error)
            with fitz.open(t.out_path) as out_doc:
                txt = "".join(p.get_text() for p in out_doc)
            self.assertIn("华夏银行股份有限公司重庆分行", txt, f"法人委托人名称被误删：{txt}")
            self.assertIn("重庆海力律师事务所", txt, f"法人受托人名称被误删：{txt}")
            self.assertIn("胡仁超", txt, f"当事人姓名被误删：{txt}")
            self.assertIn("陈思远", txt, f"律师姓名被误删：{txt}")
            self.assertNotIn("50022919861009041X", txt, "身份证未移除")
            self.assertNotIn("13812345678", txt, "电话未移除")


if __name__ == "__main__":
    unittest.main(verbosity=2)
