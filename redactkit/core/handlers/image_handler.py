from __future__ import annotations

from pathlib import Path

import cv2

from .ocr_redact import draw_watermark_image, redact_image_array

SUPPORTED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff"}


def process_image_file(input_path: Path, output_path: Path, detector, settings: dict, context) -> dict:
    # 支持中文路径读取
    raw = input_path.read_bytes()
    arr = cv2.imdecode(__import__("numpy").frombuffer(raw, dtype="uint8"), cv2.IMREAD_COLOR)
    if arr is None:
        raise ValueError("无法解码图片文件")

    out, hits, by_type, seal_count = redact_image_array(arr, detector, settings, context)
    out = draw_watermark_image(out, settings.get("watermark_text", "").strip())

    output_path.parent.mkdir(parents=True, exist_ok=True)
    ext = output_path.suffix.lower()
    params = []
    if ext in (".jpg", ".jpeg"):
        params = [int(cv2.IMWRITE_JPEG_QUALITY), 95]
    ok, buf = cv2.imencode(ext if ext in (".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tiff") else ".png", out, params)
    if not ok:
        raise RuntimeError("图片编码失败")
    output_path.write_bytes(buf.tobytes())
    by_type_out = dict(by_type)
    if seal_count:
        by_type_out["SEAL_VISUAL"] = seal_count
    return {"hits": hits, "by_type": by_type_out, "seals": seal_count, "chars": 0}
