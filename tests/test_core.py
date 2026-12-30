from __future__ import annotations

import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import fitz
from docx import Document
from openpyxl import Workbook, load_workbook
from PIL import Image, ImageDraw, ImageFont

from redactkit.core.detector import Detector
from redactkit.core.pipeline import collect_files_from_paths, run_batch
from redactkit.core.replacer import RedactionContext
from redactkit.core.schemas import load_presets
from redactkit.core.settings import default_config

SAMPLE_TEXT = (
    "原告：张伟，身份证号110101199003077512，联系电话13812345678，电子邮箱zhangwei@example.com。\n"
    "被告：北京星辰科技有限公司，统一社会信用代码91110108MA01ABCD2X，住所地北京市海淀区中关村大街1号院3号楼5层。\n"
    "担保方：上海某某担保有限公司。法定代表人：李娜。开户银行：中国银行北京海淀支行，银行卡号6222021234567890123。\n"
    "案号：（2025）京0108民初12345号，合同金额人民币1,250,000.00元，签订日期2025年6月18日。\n"
    "再次联系李娜或拨打13812345678确认机密代号“星河计划”与密码：Passw0rd!99。\n"
)


def make_font(size: int):
    for p in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf"):
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


class CoreTest(unittest.TestCase):
    def test_rules_and_replacer(self):
        cfg = default_config()
        # 单独验证替换器/标签策略时关闭全部名字保留（默认开启全部名字保留由 v137 测试覆盖）
        cfg["keep_all_names"] = False
        cfg["replacement_mode"] = "smart"
        cfg["custom_words"] = ["星河计划"]
        cfg["entity_types"].append("AUTH_SECRET")
        det = Detector(cfg)
        matches = det.detect(SAMPLE_TEXT)
        types = {m.type_id for m in matches}
        self.assertTrue({"PERSON", "ID_CARD", "PHONE", "EMAIL", "INSTITUTION_NAME", "LEGAL_CASE_ID", "AMOUNT", "CUSTOM_WORD", "AUTH_SECRET"} <= types, f"types={types}")

        # 标签留在框外：密码本身被脱敏而“密码：”保留
        found_pw = [m for m in matches if m.type_id == "AUTH_SECRET"]
        self.assertTrue(found_pw and found_pw[0].text == "Passw0rd!99")

        ctx = RedactionContext("smart")
        redacted, count = ctx.apply_to_text(SAMPLE_TEXT, matches)
        self.assertIn("[姓名一]", redacted)
        self.assertIn("原告：张伟", redacted)
        self.assertIn("北京星辰科技有限公司", redacted)
        self.assertNotIn("李娜", redacted)
        self.assertNotIn("13812345678", redacted)
        self.assertNotIn("110101199003077512", redacted)
        self.assertNotIn("星河计划", redacted)
        self.assertIn("密码：[密码", redacted)
        self.assertEqual(redacted.count("[姓名一]"), 2)

        mask = RedactionContext("mask")
        masked, _ = mask.apply_to_text(SAMPLE_TEXT, matches)
        self.assertIn("138****5678", masked)
        self.assertIn("李*", masked)

    def test_all_formats_end_to_end(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            src_dir = base / "inputs"
            out_dir = base / "outputs"
            (src_dir / "子目录").mkdir(parents=True)

            # TXT
            (src_dir / "说明.txt").write_text(SAMPLE_TEXT, encoding="utf-8")
            # GBK TXT
            (src_dir / "子目录" / "gbk合同.txt").write_text(SAMPLE_TEXT, encoding="gb18030")

            # DOCX（跨 run 段落 + 表格 + 页眉）
            doc = Document()
            p = doc.add_paragraph()
            p.add_run("原告：张")
            p.add_run("伟，联系电话138")
            p.add_run("12345678。")
            tbl = doc.add_table(rows=1, cols=2)
            tbl.cell(0, 0).text = "收款人：李娜"
            tbl.cell(0, 1).text = "账号6222021234567890123"
            doc.sections[0].header.paragraphs[0].text = "机密文件 联系人13812345678"
            doc.save(str(src_dir / "合同.docx"))

            # XLSX
            wb = Workbook()
            ws = wb.active
            ws["A1"] = "张伟"
            ws["B1"] = "=SUM(1,2)"
            ws["A2"] = "电话13812345678"
            wb.save(str(src_dir / "名单.xlsx"))

            # 文本型 PDF
            pdf = fitz.open()
            page = pdf.new_page(width=595, height=842)
            page.insert_text((50, 80), "民事起诉状", fontname="china-s", fontsize=18)
            page.insert_textbox(fitz.Rect(50, 110, 545, 300), SAMPLE_TEXT, fontname="china-s", fontsize=11)
            pdf.save(str(src_dir / "起诉状.pdf"))
            pdf.close()

            # 带敏感文字和红章的图片 -> 用于图片测试 & 扫描 PDF
            font = make_font(28)
            im = Image.new("RGB", (1400, 700), "white")
            draw = ImageDraw.Draw(im)
            draw.text((40, 40), "患者：张伟  电话：13812345678", fill="black", font=font)
            draw.text((40, 120), "身份证：110101199003077512", fill="black", font=font)
            # 画一个红章
            draw.ellipse([980, 360, 1280, 660], outline=(220, 30, 30), width=10)
            draw.text((1050, 490), "公章", fill=(220, 30, 30), font=font)
            im.save(src_dir / "证件.png")

            # 扫描 PDF（纯图片无文字层）
            scan_pdf = fitz.open()
            sp = scan_pdf.new_page(width=700, height=350)
            import io
            buf = io.BytesIO()
            im.save(buf, format="PNG")
            sp.insert_image(sp.rect, stream=buf.getvalue())
            scan_pdf.save(str(src_dir / "扫描件.pdf"))
            scan_pdf.close()

            cfg = default_config()
            cfg.update({
                "output_dir": str(out_dir),
                "entity_types": list(dict.fromkeys(cfg["entity_types"] + ["AUTH_SECRET", "BANK_CARD", "BANK_NAME"])),
                "custom_words": ["星河计划"],
                "ocr_enabled": True,
                "redact_seals": True,
            })
            orig_bytes = {p: p.read_bytes() for p in src_dir.rglob("*") if p.is_file()}

            tasks = collect_files_from_paths([str(src_dir)])
            self.assertEqual(len(tasks), 7, [str(t.src) for t in tasks])
            results = run_batch(tasks, cfg)

            for r in results:
                self.assertEqual(r.status, "已完成", f"{r.src.name}: {r.error}")
                self.assertTrue(r.out_path and r.out_path.exists(), r.out_path)
            self.assertEqual(orig_bytes, {p: p.read_bytes() for p in src_dir.rglob("*") if p.is_file()}, "原件被修改了！")

            # 校验文本类输出不含敏感原文（按文件夹导入保留顶层目录名）
            base_out = out_dir / "inputs"
            txt_out = (base_out / "说明_脱敏.txt").read_text(encoding="utf-8")
            self.assertNotIn("13812345678", txt_out)
            gbk_out = (base_out / "子目录" / "gbk合同_脱敏.txt").read_bytes().decode("gb18030")
            self.assertIn("张伟", gbk_out)
            self.assertIn("李娜", gbk_out)
            self.assertNotIn("13812345678", gbk_out)

            d_out = Document(str(base_out / "合同_脱敏.docx"))
            d_text = "\n".join(p.text for p in d_out.paragraphs) + "\n" + "\n".join(c.text for t in d_out.tables for row in t.rows for c in row.cells) + "\n" + d_out.sections[0].header.paragraphs[0].text
            self.assertNotIn("13812345678", d_text, d_text)
            self.assertIn("张伟", d_text, d_text)
            self.assertIn("李娜", d_text, d_text)
            self.assertNotIn("6222021234567890123", d_text, d_text)
            self.assertIn("原告：", d_text, d_text)

            w_out = load_workbook(str(base_out / "名单_脱敏.xlsx"))
            self.assertEqual(w_out.active["B1"].value, "=SUM(1,2)")
            self.assertNotIn("13812345678", str(w_out.active["A2"].value))
            self.assertEqual(w_out.active["A1"].value, "张伟")

            p_out = fitz.open(str(base_out / "起诉状_脱敏.pdf"))
            try:
                pdf_text = "".join(pg.get_text() for pg in p_out)
                self.assertNotIn("13812345678", pdf_text, pdf_text)
                self.assertNotIn("110101199003077512", pdf_text, pdf_text)
                self.assertIn("张伟", pdf_text, pdf_text)
                self.assertIn("李娜", pdf_text, pdf_text)
            finally:
                p_out.close()

            # 扫描 PDF 无文字层残留，图片已生成且印章区域变黑
            s_out = fitz.open(str(base_out / "扫描件_脱敏.pdf"))
            self.assertEqual(len(s_out[0].get_text().strip()), 0)
            self.assertGreater(len(s_out[0].get_images()), 0)
            s_out.close()

            import cv2
            import numpy as np
            img_res = cv2.imdecode(np.frombuffer((base_out / "证件_脱敏.png").read_bytes(), dtype="uint8"), cv2.IMREAD_COLOR)
            seal_crop = img_res[360:660, 980:1280]
            mean_bright = float(seal_crop.mean())
            self.assertLess(mean_bright, 60.0, f"印章区域未被遮盖，亮度={mean_bright}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
