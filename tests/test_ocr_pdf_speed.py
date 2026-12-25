from __future__ import annotations

import io
import os
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["XIAOHAI_NO_CRED_STORE"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cv2
import fitz
from PIL import Image, ImageDraw, ImageFont

from redactkit.core.pipeline import FileTask, run_batch
from redactkit.core.settings import SettingsStore, default_config


class OcrPdfSpeedTests(unittest.TestCase):
    def test_8page_scanned_pdf_speed_and_progress_and_direct_default(self):
        cfg = default_config()
        self.assertEqual(cfg["workflow_mode"], "direct", "默认流程应为「一键直接脱敏」")

        # 旧 review 配置一次性迁移为 direct
        with TemporaryDirectory() as tmp:
            tp = Path(tmp)
            old = default_config()
            old["workflow_mode"] = "review"
            old["direct_default_migrated"] = False
            (tp / "settings.json").write_text(__import__("json").dumps(old), encoding="utf-8")
            st = SettingsStore(path=tp)
            self.assertEqual(st.dict["workflow_mode"], "direct")

        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            pdf_p = base / "合同扫描.pdf"
            doc = fitz.open()
            font = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 22)
            for pno in range(8):
                im = Image.new("RGB", (1240, 1754), "white")
                d = ImageDraw.Draw(im)
                for row in range(24):
                    d.text((40, 35 + row * 68), f"第{pno*24+row+1}条 法律服务委托合同 当事人：林晓峰 电话：13711112222", fill="black", font=font)
                # 最后一页画红色公章（触发红墨抑制逻辑，用例贴近合同尾页）
                if pno == 7:
                    d.ellipse([850, 1050, 1180, 1380], outline=(220, 30, 30), width=10)
                    d.text((900, 1200), "律师事务所", fill=(220, 30, 30), font=font)
                buf = io.BytesIO()
                im.save(buf, format="JPEG", quality=85)
                page = doc.new_page(width=595, height=842)
                page.insert_image(page.rect, stream=buf.getvalue())
            doc.save(str(pdf_p))
            doc.close()

            cfg["output_dir"] = str(base / "out")
            cfg["use_ai_text"] = False
            cfg["use_ai_vision"] = False
            prog_labels: list[str] = []
            prog_pcts: list[float] = []

            t0 = time.time()
            t = FileTask(src=pdf_p)
            run_batch(
                [t], cfg,
                progress_cb=lambda p, m: (prog_labels.append(m), prog_pcts.append(p)),
            )
            elapsed = time.time() - t0

            self.assertEqual(t.status, "已完成", t.error)
            self.assertIsNotNone(t.out_path) and self.assertTrue(t.out_path.exists())
            print(f"\n[8页纯扫描合同] 本地 OCR 脱敏总耗时={elapsed:.2f}s, 收到进度回调 {len(prog_labels)} 次")

            # 验证 OCR 进度逐页推进且不回退（单调递增）
            scan_labels = [l for l in prog_labels if "正在 OCR 识别扫描页" in l]
            self.assertGreaterEqual(len(scan_labels), 8, f"未逐页推送 OCR 进度：{prog_labels[:12]}")
            non_decreasing = all(prog_pcts[i] <= prog_pcts[i + 1] + 1e-6 for i in range(len(prog_pcts) - 1))
            self.assertTrue(non_decreasing, "进度百分比出现回退")
            self.assertLess(elapsed, 60.0, f"8 页扫描件耗时仍然过长：{elapsed:.1f}s（期望约 20~40 秒）")
            self.assertGreater(t.hits, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
