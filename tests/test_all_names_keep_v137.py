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

from redactkit.core.detector import Detector
from redactkit.core.pipeline import FileTask, run_batch
from redactkit.core.settings import SettingsStore, default_config


class AllNamesKeepTests(unittest.TestCase):
    def test_default_config_and_migration_enable_keep_all_names(self):
        cfg = default_config()
        self.assertTrue(cfg["keep_all_names"])
        with TemporaryDirectory() as tmp:
            tp = Path(tmp)
            old = default_config()
            old["keep_all_names"] = False
            old.pop("keep_all_names_migrated", None)
            (tp / "settings.json").write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
            migrated = SettingsStore(path=tp).dict
            self.assertTrue(migrated["keep_all_names"], "旧用户配置迁移应默认开启全部名字保留")

    def test_local_keeps_all_person_and_org_names_but_redacts_numbers(self):
        cfg = default_config()
        det = Detector(cfg)
        text = (
            "法定代表人：张德华，证人：刘思齐，收款人：周兰，联系人：吴刚。"
            "北京星辰科技有限公司与中国工商银行北京海淀支行签订合同，"
            "身份证号11010119861009001X，电话13812345678，住址北京市海淀区中关村大街1号，"
            "银行账号6222021234567890123，统一社会信用代码91110108MA01ABCD2X，金额人民币50000元。"
        )
        ms = det.detect(text)
        vals = [m.text for m in ms]
        for keep in ("张德华", "刘思齐", "周兰", "吴刚", "北京星辰科技有限公司", "中国工商银行北京海淀支行"):
            self.assertFalse(any(keep in v for v in vals), f"姓名/单位名称 {keep} 不应脱敏：{vals}")
        for bad_sub in ("11010119861009001X", "13812345678", "中关村大街1号", "6222021234567890123", "91110108MA01ABCD2X"):
            self.assertTrue(any(bad_sub in v.replace(" ", "") or bad_sub in v for v in vals), f"{bad_sub} 应脱敏，实际：{vals}")

    def test_custom_word_and_manual_override_still_work(self):
        cfg = default_config()
        cfg["custom_words"] = ["绝密代号X"]
        det = Detector(cfg)
        text = "联系人：张三 代号绝密代号X"
        ms = det.detect(text)
        self.assertFalse(any(m.text == "张三" for m in ms), "姓名保留")
        self.assertTrue(any(m.text == "绝密代号X" for m in ms), "用户显式自定义敏感词仍应脱敏")

    def test_ai_types_trimmed_when_keep_all_names(self):
        cfg = default_config()
        cfg["use_ai_text"] = True
        det = Detector(cfg)
        ai_ids = {d["id"] for d in det.ai_type_defs()}
        self.assertNotIn("PERSON", ai_ids)
        self.assertNotIn("INSTITUTION_NAME", ai_ids)
        self.assertIn("ADDRESS", ai_ids)
        # legal 预设下 SEMANTIC 里除名字机构外只剩 ADDRESS，仍保留地址识别

    def test_opt_out_keep_all_names_false_restores_role_rules(self):
        cfg = default_config()
        cfg["keep_all_names"] = False
        det = Detector(cfg)
        ms = det.detect("原告：胡仁超，委托诉讼代理人：陈思远，法定代表人：朱永利。")
        persons = [m.text for m in ms if m.type_id == "PERSON"]
        self.assertIn("朱永利", persons)
        self.assertNotIn("胡仁超", persons)
        self.assertNotIn("陈思远", persons)

    def test_text_pdf_all_names_kept_and_identifiers_removed(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            pdf_p = base / "综合合同.pdf"
            doc = fitz.open()
            pg = doc.new_page(width=595, height=842)
            lines = [
                "委托代理合同与授权委托",
                "甲方：张伟 乙方：北京星辰科技有限公司",
                "法定代表人：李娜 联系人：王强",
                "身份证号110101199003077512 电话13812345678",
                "收款单位：上海某某科技有限公司 开户行：中国银行北京海淀支行",
            ]
            for i, ln in enumerate(lines):
                pg.insert_text((40, 60 + i * 28), ln, fontname="china-s", fontsize=11)
            doc.save(str(pdf_p))
            doc.close()

            cfg = default_config()
            cfg["output_dir"] = str(base / "out")
            t = FileTask(src=pdf_p)
            run_batch([t], cfg)
            self.assertEqual(t.status, "已完成", t.error)
            with fitz.open(t.out_path) as od:
                txt = "".join(p.get_text() for p in od)
            for keep in ("张伟", "北京星辰科技有限公司", "李娜", "王强", "上海某某科技有限公司", "中国银行北京海淀支行"):
                self.assertIn(keep, txt, f"{keep} 应保留：{txt}")
            for gone in ("110101199003077512", "13812345678"):
                self.assertNotIn(gone, txt, f"{gone} 应脱敏：{txt}")
            # 额外长号码行验证字符包围盒精确切分，首尾不能残留半截数字
            pg2_lines = ["银行账号6222021234567890123 信用代码9150000090285585XK"]
            doc2 = fitz.open(); pg2 = doc2.new_page(width=595, height=842)
            pg2.insert_text((40, 60), pg2_lines[0], fontname="china-s", fontsize=11)
            p2 = base / "长号码.pdf"; o2 = base / "out2" / "长号码_脱敏.pdf"
            doc2.save(str(p2)); doc2.close()
            t2 = FileTask(src=p2)
            cfg["output_dir"] = str(base / "out2")
            run_batch([t2], cfg)
            self.assertEqual(t2.status, "已完成", t2.error)
            with fitz.open(t2.out_path) as od2:
                txt2 = "".join(p.get_text() for p in od2)
            self.assertNotIn("6222", txt2, f"银行账号头部残留：{txt2}")
            self.assertNotIn("0123", txt2, f"银行账号尾部残留：{txt2}")
            self.assertNotIn("XK", txt2, f"信用代码尾部残留：{txt2}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
