from __future__ import annotations

import math
from collections import Counter
from pathlib import Path

import fitz  # PyMuPDF
import numpy as np

from ..replacer import select_non_overlapping
from .ocr_redact import draw_watermark_image, redact_image_array


def _char_weight(ch: str) -> float:
    if ch.isspace():
        return 0.45
    return 1.0 if ord(ch) > 0x2E80 else 0.55


def _span_sub_rect(bbox, text: str, start: int, end: int) -> tuple[float, float, float, float]:
    weights = [_char_weight(c) for c in text]
    total = sum(weights) or 1.0
    t0 = sum(weights[:start]) / total
    t1 = sum(weights[:end]) / total
    x0, y0, x1, y1 = bbox
    w = x1 - x0
    sx0 = x0 + w * t0 - 0.8
    sx1 = x0 + w * t1 + 0.8
    h = y1 - y0
    return (sx0, y0 - h * 0.06, sx1, y1 + h * 0.06)


def _collect_page_text_rects(page, detector, context):
    rects_info: list[tuple[fitz.Rect, str]] = []
    matched_items = []

    d = page.get_text("dict")
    for block in d.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            spans = [s for s in line.get("spans", []) if s.get("text")]
            if not spans:
                continue
            line_text = "".join(s["text"] for s in spans)
            ms = select_non_overlapping(detector.detect(line_text))
            if not ms:
                continue
            matched_items.extend(ms)
            # 建立 line_text 每个字符对应的 span 索引与 span 内下标
            char_map: list[tuple[int, int]] = []
            for si, s in enumerate(spans):
                for ci in range(len(s["text"])):
                    char_map.append((si, ci))
            for m in ms:
                affected: dict[int, list[int]] = {}
                for idx in range(m.start, min(m.end, len(char_map))):
                    si, ci = char_map[idx]
                    affected.setdefault(si, []).append(ci)
                for si, cidxs in affected.items():
                    sp = spans[si]
                    r = _span_sub_rect(sp["bbox"], sp["text"], min(cidxs), max(cidxs) + 1)
                    rep = context.get_replacement(m.type_id, m.text)
                    rects_info.append((fitz.Rect(r), rep))

    # 全文搜索补充跨行实体，提高召回
    try:
        for item in list({(m.type_id, m.text): m for m in matched_items}.values()):
            if len(item.text) >= 2:
                for r in page.search_for(item.text):
                    if r.width > 2 and r.height > 2:
                        rects_info.append((fitz.Rect(r), context.get_replacement(item.type_id, item.text)))
    except Exception:
        pass

    # 合并非常接近的矩形避免重复堆叠文字标签
    dedup: list[tuple[fitz.Rect, str]] = []
    for r, rep in sorted(rects_info, key=lambda x: (round(x[0].y0), x[0].x0)):
        is_dup = False
        for er, _ in dedup:
            inter = r & er
            if not inter.is_empty and inter.get_area() > 0.6 * min(r.get_area(), er.get_area()):
                is_dup = True
                break
        if not is_dup:
            dedup.append((r, rep))

    return dedup, matched_items


def _estimate_text_width(text: str, fontsize: float) -> float:
    return sum(fontsize * (1.0 if ord(c) > 0x2E80 else 0.55) for c in text)


def _add_pdf_watermark(page, text: str) -> None:
    if not text:
        return
    w, h = page.rect.width, page.rect.height
    fontsize = max(16, min(28, w / 22))
    step_x = max(200, _estimate_text_width(text, fontsize) * 1.6)
    step_y = 130
    matrix = fitz.Matrix(35)
    cx, cy = w / 2, h / 2
    cos_a, sin_a = math.cos(math.radians(35)), math.sin(math.radians(35))
    for row, y in enumerate(range(-step_y, int(h) + step_y * 2, step_y)):
        for x in range(-int(step_x), int(w) + int(step_x), int(step_x)):
            xx = x + (row % 2) * (step_x / 2)
            # 围绕页面中心旋转网格坐标
            rx = cx + (xx - cx) * cos_a - (y - cy) * sin_a
            ry = cy + (xx - cx) * sin_a + (y - cy) * cos_a
            pt = fitz.Point(rx, ry)
            if -100 <= pt.x <= w + 100 and -50 <= pt.y <= h + 50:
                try:
                    page.insert_text(
                        pt, text, fontname="china-s", fontsize=fontsize,
                        color=(0.35, 0.42, 0.6), fill_opacity=0.10,
                        morph=(pt, matrix), overlay=True,
                    )
                except Exception:
                    return


def process_pdf_file(input_path: Path, output_path: Path, detector, settings: dict, context, cancel_event=None, page_cb=None) -> dict:
    src = fitz.open(str(input_path))
    out = fitz.open()
    all_by_type: Counter = Counter()
    total_hits = 0
    total_seals = 0
    scanned_pages = 0
    label_mode = settings.get("pdf_label_mode", True)
    ocr_enabled = settings.get("ocr_enabled", True)
    redact_seals = settings.get("redact_seals", True)
    watermark = settings.get("watermark_text", "").strip()

    try:
        page_count = len(src)
        for i in range(page_count):
            if cancel_event is not None and cancel_event.is_set():
                break
            page = src[i]
            plain_text = page.get_text("text").strip()
            is_scanned = len(plain_text) < 15 and (ocr_enabled or redact_seals)

            if is_scanned:
                scanned_pages += 1
                pix = page.get_pixmap(dpi=180, alpha=False)
                img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
                if pix.n == 4:
                    img = img[:, :, :3]
                bgr = img[:, :, ::-1].copy()
                redacted, hits, by_type, seals = redact_image_array(bgr, detector, settings, context)
                redacted = draw_watermark_image(redacted, watermark)
                import cv2
                ok, buf = cv2.imencode(".png", redacted)
                if not ok:
                    raise RuntimeError("扫描页图像编码失败")
                npage = out.new_page(width=page.rect.width, height=page.rect.height)
                npage.insert_image(npage.rect, stream=buf.tobytes())
                total_hits += hits
                total_seals += seals
                all_by_type.update(by_type)
                if seals:
                    all_by_type["SEAL_VISUAL"] += seals
            else:
                rects_info, matched_items = _collect_page_text_rects(page, detector, context)
                for r, _ in rects_info:
                    # 标签模式先铺白底，纯遮盖或放不下标签时铺黑底
                    fill = (1, 1, 1)
                    page.add_redact_annot(r, fill=fill)
                if rects_info:
                    page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE)
                    for r, rep in rects_info:
                        fs = min(8.0, max(5.0, r.height * 0.68))
                        fits_label = label_mode and rep and _estimate_text_width(rep, fs) <= max(r.width * 1.6, 40)
                        if fits_label and label_mode:
                            # 若原框太窄放不下标签，适当扩展文本框宽度到右侧空白
                            box = fitz.Rect(r.x0, r.y0, min(page.rect.width - 4, r.x0 + max(r.width, _estimate_text_width(rep, fs) + 6)), r.y1)
                            rc = page.insert_textbox(box, rep, fontname="china-s", fontsize=fs, color=(0.16, 0.28, 0.85), align=fitz.TEXT_ALIGN_LEFT, overlay=True)
                            if rc < 0:
                                # 放不下则补黑条确保内容已被遮盖（文字已在上一步物理移除）
                                page.draw_rect(r, color=None, fill=(0.12, 0.12, 0.14), overlay=True)
                        else:
                            page.draw_rect(r, color=None, fill=(0.08, 0.08, 0.10), overlay=True)

                total_hits += len(matched_items)
                all_by_type.update(Counter(m.type_id for m in matched_items))
                out.insert_pdf(src, from_page=i, to_page=i)

            if watermark and not is_scanned:
                _add_pdf_watermark(out[-1], watermark)
            if page_cb:
                page_cb(i + 1, page_count)
    finally:
        out_path = Path(output_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        # garbage=4 + clean 彻底清理已删除对象中的原文残留
        out.save(str(out_path), garbage=4, deflate=True, clean=True)
        out.close()
        src.close()

    return {
        "hits": total_hits,
        "by_type": dict(all_by_type),
        "seals": total_seals,
        "scanned_pages": scanned_pages,
        "chars": 0,
        "cancelled": bool(cancel_event is not None and cancel_event.is_set()),
    }
