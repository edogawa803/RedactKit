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

from redactkit.core.flow_ocr import _LBox, _join_lines_into_flow, rects_for_flow_span
from redactkit.core.pipeline import FileTask, run_batch
from redactkit.core.settings import SettingsStore, default_config


class FlowMappingAndLegacyOcrTests(unittest.TestCase):
    def test_char_map_alignment_with_empty_separator(self):
        from redactkit.core.flow_ocr import _LBox

        b1 = _LBox("住所地重庆市江北区江北城西大街27号", [[0, 0], [500, 0], [500, 30], [0, 30]], (0, 0, 500, 30), 0.99)
        b2 = _LBox("附1号、附2号 F26层", [[0, 40], [420, 40], [420, 70], [0, 70]], (0, 40, 420, 70), 0.99)
        b3 = _LBox("法定代表人：张三。", [[0, 90], [400, 90], [400, 120], [0, 120]], (0, 90, 400, 120), 0.99)
        lines = [[b1], [b2], [b3]]
        ft, cm, geoms, texts = _join_lines_into_flow(lines, 900)
        self.assertEqual(len(ft), len(cm), "char_map 长度必须与 flow_text 完全一致（空分隔符不能产生幽灵 None）")
        for idx, ch in enumerate(ft):
            m = cm[idx]
            if m is None:
                self.assertEqual(ch, "\n")
            else:
                self.assertEqual(ch, texts[m[0]][m[1]], f"第 {idx} 字符映射错位")

    def test_rects_cover_trailing_x_and_full_width(self):
        b1 = _LBox("份号码11010119900307889X。", [[100, 100], [460, 100], [460, 130], [100, 130]], (100, 100, 460, 130), 0.99)
        b2 = _LBox("申请人：张伟与被申请人张伟纠纷一案", [[100, 150], [600, 150], [600, 180], [100, 180]], (100, 150, 600, 180), 0.99)
        ft, cm, geoms, texts = _join_lines_into_flow([[b1], [b2]], 700)
        flow = {"flow_text": ft, "char_map": cm, "geoms": geoms, "texts": texts}
        s, e = ft.find("11010119900307889X"), ft.find("11010119900307889X") + 18
        rs = rects_for_flow_span(flow, s, e)
        self.assertTrue(rs)
        # 右边界必须覆盖到数字串末尾区域（不能停在 X 之前），且不越过框右边界太多
        self.assertGreaterEqual(max(r[2] for r in rs), 430)
        self.assertLessEqual(max(r[2] for r in rs), 468)

        # 正文第二处重复人名“张伟”也应精确落在第二行
        p = ft.rfind("张伟")
        rs2 = rects_for_flow_span(flow, p, p + 2)
        self.assertTrue(all(r[1] >= 148 for r in rs2))

    def test_legacy_settings_without_migration_flags(self):
        with TemporaryDirectory() as tmp:
            tp = Path(tmp)
            # 真实模拟 v1.3.3 旧用户 settings.json（不含本轮迁移标记，OCR/印章被关）
            legacy = {
                "preset_id": "general",
                "ocr_enabled": False,
                "redact_seals": False,
                "use_rules": False,
                "red_ink_suppress": True,
                "replacement_mode": "smart",
                "workflow_mode": "review",
                "write_report": True,
            }
            (tp / "settings.json").write_text(json.dumps(legacy, ensure_ascii=False), encoding="utf-8")
            cfg = SettingsStore(path=tp).dict
            self.assertTrue(cfg["ocr_enabled"])
            self.assertTrue(cfg["redact_seals"])
            self.assertTrue(cfg["use_rules"])
            self.assertFalse(cfg["red_ink_suppress"])
            self.assertEqual(cfg["replacement_mode"], "blackbox")
            self.assertEqual(cfg["workflow_mode"], "direct")
            self.assertFalse(default_config()["write_report"], "默认不得生成 CSV 脱敏报告")

    def test_scanned_pdf_forces_ocr_when_disabled_and_redacts_repeated_names(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            pdf_p = base / "调解书扫描测试.pdf"
            doc = fitz.open()
            font = ImageFont.truetype(r"C:\Windows\Fonts\simhei.ttf", 30)
            im = Image.new("RGB", (1240, 1754), "white")
            d = ImageDraw.Draw(im)
            rows = [
                "民事调解书",
                "申请人：华夏银行股份有限公司重庆分行，住所地重庆市江北区",
                "北大街27号附1号2-1、F26层，统一社会信用代码9150000090285585XK。",
                "被申请人：李建国，男，1986年10月9日生，汉族，身份证号11010119861009001X。",
                "申请人华夏银行与李建国信用卡纠纷一案，要求李建国偿还21529.48元。",
            ]
            for i, line in enumerate(rows):
                d.text((90, 120 + i * 90), line, fill="black", font=font)
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=92)
            page = doc.new_page(width=595, height=842)
            page.insert_image(page.rect, stream=buf.getvalue())
            doc.save(str(pdf_p))
            doc.close()

            cfg = default_config()
            # 即使调用方传入 ocr_enabled=False，纯扫描 PDF 也必须强制 OCR，绝不能 0 命中原样复制
            cfg["ocr_enabled"] = False
            cfg["redact_seals"] = False
            cfg["output_dir"] = str(base / "out")
            cfg["write_report"] = False
            t = FileTask(src=pdf_p)
            run_batch([t], cfg)
            self.assertEqual(t.status, "已完成", t.error)
            self.assertGreaterEqual(t.hits, 4, f"强制 OCR 后命中数异常偏低：{t.hits}")
            ent_texts = [e["text"] for e in t.plan.get("entities", []) if not e.get("is_visual")]
            self.assertFalse(any("李建国" in et or "华夏银行" in et for et in ent_texts), f"当事人及当事人机构应保留：{ent_texts}")
            self.assertTrue(any("9150000090285585XK" in et for et in ent_texts), f"信用代码应脱敏：{ent_texts}")
            self.assertTrue(t.out_path.exists())
            self.assertTrue(cfg["write_report"] is False)
            self.assertFalse((Path(cfg["output_dir"]) / "脱敏报告.csv").exists())
            self.assertGreater(t.out_path.stat().st_size, 0)

            # 检查文本页接口：文字型 PDF 不被误判为扫描页
            tdoc = fitz.open()
            pg = tdoc.new_page()
            pg.insert_text((50, 50), "申请人：王建国 身份证号11010119861009001X " * 3, fontname="china-s", fontsize=12)
            tp2 = base / "文本版.pdf"
            tdoc.save(str(tp2))
            tdoc.close()
            cfg2 = default_config()
            cfg2["output_dir"] = str(base / "out2")
            t2 = FileTask(src=tp2)
            run_batch([t2], cfg2)
            self.assertEqual(t2.status, "已完成", t2.error)
            self.assertGreater(t2.hits, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
