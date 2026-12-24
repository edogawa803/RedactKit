from __future__ import annotations

from collections import Counter

import numpy as np

from ..ocr_engine import OCRBox, apply_region_redaction, detect_red_seals, run_ocr_on_array
from ..replacer import MatchItem, select_non_overlapping

_CJK_BASE = 0x2E80


def _char_weight(ch: str) -> float:
    if ch.isspace():
        return 0.45
    return 1.0 if ord(ch) > _CJK_BASE else 0.55


def sub_rect_for_span(box: list[list[float]], text: str, start: int, end: int, pad: int = 2) -> tuple[int, int, int, int]:
    weights = [_char_weight(c) for c in text]
    total = sum(weights) or 1.0
    w0 = sum(weights[:start])
    w1 = sum(weights[:end])
    t0 = max(0.0, min(1.0, w0 / total))
    t1 = max(t0 + 0.02, min(1.0, w1 / total))

    p0, p1, p2, p3 = box[0], box[1], box[2], box[3]
    def lerp(a, b, t):
        return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)

    top_l, top_r = lerp(p0, p1, t0), lerp(p0, p1, t1)
    bot_l, bot_r = lerp(p3, p2, t0), lerp(p3, p2, t1)
    xs = [top_l[0], top_r[0], bot_l[0], bot_r[0]]
    ys = [top_l[1], top_r[1], bot_l[1], bot_r[1]]
    return int(min(xs)) - pad, int(min(ys)) - pad, int(max(xs)) + pad, int(max(ys)) + pad


def _group_boxes_into_segments(boxes: list[OCRBox]) -> list[list[OCRBox]]:
    if not boxes:
        return []
    sorted_b = sorted(boxes, key=lambda b: ((b.bbox[1] + b.bbox[3]) / 2, b.bbox[0]))
    lines: list[list[OCRBox]] = []
    line_centers: list[float] = []
    for b in sorted_b:
        x0, y0, x1, y1 = b.bbox
        cy = (y0 + y1) / 2
        h = max(1, y1 - y0)
        placed = False
        for i, lcy in enumerate(line_centers):
            sample_h = max(1, (lines[i][0].bbox[3] - lines[i][0].bbox[1]))
            if abs(cy - lcy) <= 0.5 * min(h, sample_h):
                lines[i].append(b)
                line_centers[i] = sum((lb.bbox[1] + lb.bbox[3]) / 2 for lb in lines[i]) / len(lines[i])
                placed = True
                break
        if not placed:
            lines.append([b])
            line_centers.append(cy)

    segments: list[list[OCRBox]] = []
    for line in lines:
        line.sort(key=lambda b: b.bbox[0])
        cur: list[OCRBox] = []
        for b in line:
            if cur:
                prev_x1 = max(cb.bbox[2] for cb in cur)
                avg_h = sum(cb.bbox[3] - cb.bbox[1] for cb in cur) / len(cur)
                gap = b.bbox[0] - prev_x1
                if gap > max(45, 2.5 * avg_h):
                    segments.append(cur)
                    cur = []
            cur.append(b)
        if cur:
            segments.append(cur)
    return segments


def redact_image_array(img_bgr: np.ndarray, detector, settings: dict, context) -> tuple[np.ndarray, int, dict, int]:
    ocr_enabled = settings.get("ocr_enabled", True)
    redact_seals = settings.get("redact_seals", True)
    method = settings.get("image_method", "fill")
    color = settings.get("image_color", "#000000")

    text_rects: list[tuple[int, int, int, int]] = []
    seal_rects: list[tuple[int, int, int, int]] = []
    matched_items: list[MatchItem] = []
    ocr_boxes_count = 0

    if ocr_enabled or redact_seals:
        if ocr_enabled:
            boxes = run_ocr_on_array(img_bgr)
            ocr_boxes_count = len(boxes)
            segments = _group_boxes_into_segments(boxes)
            # 段级联合匹配（捕获跨框的电话/身份证/机构名），并对单框做兜底匹配
            for seg in segments:
                seg_text = "".join(b.text for b in seg)
                if not seg_text:
                    continue
                # 记录每个 box 在拼接串中的字符区间
                spans = []
                pos = 0
                for b in seg:
                    spans.append((pos, pos + len(b.text), b))
                    pos += len(b.text)
                ms = select_non_overlapping(detector.detect(seg_text, use_has=False))
                matched_items.extend(ms)
                for m in ms:
                    for bs, be, b in spans:
                        if bs < m.end and m.start < be:
                            local_s = max(0, m.start - bs)
                            local_e = min(len(b.text), m.end - bs)
                            rect = sub_rect_for_span(b.box, b.text, local_s, local_e)
                            text_rects.append(rect)
            # 全段敏感词兜底（同一词即使被切段也按框覆盖）
            if settings.get("custom_words"):
                for b in boxes:
                    for m in detector.detect(b.text, use_has=False):
                        if m.type_id == "CUSTOM_WORD":
                            text_rects.append(sub_rect_for_span(b.box, b.text, m.start, m.end))

        if redact_seals:
            seal_rects = detect_red_seals(img_bgr)

    out = img_bgr.copy()
    if seal_rects:
        out = apply_region_redaction(out, seal_rects, method="fill", color="#FFFFFF" if method != "fill" else "#000000")
    if text_rects:
        out = apply_region_redaction(out, text_rects, method=method, color=color)

    by_type = dict(Counter(m.type_id for m in matched_items))
    return out, len(matched_items), by_type, len(seal_rects)


def draw_watermark_image(img_bgr: np.ndarray, text: str) -> np.ndarray:
    if not text:
        return img_bgr
    import cv2
    import numpy as np

    from PIL import Image, ImageDraw, ImageFont

    h, w = img_bgr.shape[:2]
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    font = None
    for cand in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf", "arial.ttf"):
        try:
            font = ImageFont.truetype(cand, max(22, w // 28))
            break
        except Exception:
            continue
    if font is None:
        return img_bgr

    step_x = max(220, len(text) * 34)
    step_y = 170
    for y in range(-step_y, h + step_y, step_y):
        offset = (y // step_y % 2) * (step_x // 2)
        for x in range(-step_x + offset, w + step_x, step_x):
            draw.text((x, y), text, font=font, fill=(90, 100, 120, 42))

    overlay = overlay.rotate(28, resample=Image.BICUBIC, center=(w // 2, h // 2))
    base = Image.fromarray(cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB)).convert("RGBA")
    base.alpha_composite(overlay)
    return cv2.cvtColor(np.array(base.convert("RGB")), cv2.COLOR_RGB2BGR)
