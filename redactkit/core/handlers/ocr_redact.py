from __future__ import annotations

import re
from collections import Counter

import numpy as np

from ..ocr_engine import (
    apply_region_redaction,
    detect_color_seals,
    detect_faces_yunet,
    detect_qr_codes,
    red_ink_suppression_image,
    run_ocr_on_array,
)
from ..replacer import MatchItem, select_non_overlapping

_CJK_BASE = 0x2E80


def _char_weight(ch: str) -> float:
    if ch.isspace():
        return 0.45
    return 1.0 if ord(ch) > _CJK_BASE else 0.55


def _lerp(a, b, t):
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)


def sub_rect_for_span(box: list[list[float]], text: str, start: int, end: int, img_bgr=None, pad: int = 2) -> tuple[int, int, int, int]:
    """先按字重比例估算左右边界，再利用墨迹投影在附近寻找字间隙进行精确吸附。

    解决“户名：张三”这类同一 OCR 框内标签与值混排时标签被框进去的问题。
    """
    weights = [_char_weight(c) for c in text]
    total = sum(weights) or 1.0
    w0 = sum(weights[:start])
    w1 = sum(weights[:end])
    t0 = max(0.0, min(1.0, w0 / total))
    t1 = max(t0 + 0.02, min(1.0, w1 / total))

    p0, p1, p2, p3 = box[0], box[1], box[2], box[3]
    top_l, top_r = _lerp(p0, p1, t0), _lerp(p0, p1, t1)
    bot_l, bot_r = _lerp(p3, p2, t0), _lerp(p3, p2, t1)
    xs = [top_l[0], top_r[0], bot_l[0], bot_r[0]]
    ys = [top_l[1], top_r[1], bot_l[1], bot_r[1]]
    sx0, sx1 = min(xs), max(xs)
    by0, by1 = int(min(ys)) - pad, int(max(ys)) + pad

    if img_bgr is not None and sx1 - sx0 > 6:
        import cv2

        ix0, iy0 = max(0, int(min(p[0] for p in box))), max(0, int(min(p[1] for p in box)))
        ix1 = min(img_bgr.shape[1], int(max(p[0] for p in box)) + 2)
        iy1 = min(img_bgr.shape[0], int(max(p[1] for p in box)) + 2)
        roi = img_bgr[iy0:iy1, ix0:ix1]
        if roi.size and roi.shape[0] > 4 and roi.shape[1] > 8:
            gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
            bg = float(np.median(gray))
            diff = np.abs(gray.astype(np.int16) - int(bg)) > 42
            ink_cols = diff.sum(axis=0)
            rh, rw = gray.shape
            max_ink_gap = max(1.0, rh * 0.08)

            avg_w = rw / max(1.0, sum(weights))
            # 估算相对 ROI 的局部 x
            local_l = sx0 - ix0
            local_r = sx1 - ix0

            if start > 0:
                half_win = max(5, int(avg_w * 0.5))
                lo = max(0, int(local_l - half_win))
                hi = min(rw - 1, int(local_l + half_win), max(1, int(local_r) - 3))
                if hi > lo:
                    candidates = list(range(lo, hi + 1))
                    best = min(candidates, key=lambda x: (0 if ink_cols[x] <= max_ink_gap else 1, ink_cols[x], abs(x - local_l)))
                    if ink_cols[best] <= max_ink_gap:
                        local_l = best
                        sx0 = ix0 + local_l

            if end < len(text):
                half_win = max(5, int(avg_w * 0.5))
                lo = max(0, max(int(local_l) + 3, int(local_r - half_win)))
                hi = min(rw - 1, int(local_r + half_win))
                if hi > lo:
                    candidates = list(range(lo, hi + 1))
                    best = min(candidates, key=lambda x: (0 if ink_cols[x] <= max_ink_gap else 1, ink_cols[x], abs(x - local_r)))
                    if ink_cols[best] <= max_ink_gap:
                        local_r = best
                        sx1 = ix0 + local_r

    return int(sx0) - pad, by0, int(sx1) + pad, by1


def _group_boxes_into_segments(boxes) -> list[list]:
    if not boxes:
        return []
    sorted_b = sorted(boxes, key=lambda b: ((b.bbox[1] + b.bbox[3]) / 2, b.bbox[0]))
    lines: list[list] = []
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

    segments: list[list] = []
    for line in lines:
        line.sort(key=lambda b: b.bbox[0])
        cur: list = []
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


def _iou_overlap(a, b) -> float:
    ix0, iy0 = max(a[0], b[0]), max(a[1], b[1])
    ix1, iy1 = min(a[2], b[2]), min(a[3], b[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    area_a = max(1, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(1, (b[2] - b[0]) * (b[3] - b[1]))
    return inter / min(area_a, area_b)


def entity_key_for(type_id: str, text: str, group_key: str | None = None) -> str:
    return f"{type_id}||{group_key or text}"


def rects_for_span_on_segment(seg_text: str, spans: list, start: int, end: int, img_bgr) -> list[tuple[int, int, int, int]]:
    out = []
    for bs, be, b in spans:
        if bs < end and start < be:
            ls = max(0, start - bs)
            le = min(len(b.text), end - bs)
            out.append(sub_rect_for_span(b.box, b.text, ls, le, img_bgr=img_bgr))
    return out


def _red_pixel_ratio(img_bgr: np.ndarray) -> float:
    import cv2

    hsv = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2HSV)
    mask1 = cv2.inRange(hsv, (0, 55, 60), (14, 255, 255))
    mask2 = cv2.inRange(hsv, (155, 55, 60), (180, 255, 255))
    red_px = int(cv2.countNonZero(mask1)) + int(cv2.countNonZero(mask2))
    return red_px / max(1, img_bgr.shape[0] * img_bgr.shape[1])


def analyze_image(img_bgr: np.ndarray, detector, settings: dict, use_ai_text: bool = True, cancel_event=None) -> dict:
    from ...core.cancel import RedactCancelled
    def _chk():
        if cancel_event is not None and cancel_event.is_set():
            raise RedactCancelled('用户取消图像分析')
    """对一张图像执行本地文字规则、红墨抑制补检、AI 语义映射与视觉目标检测，返回可持久化/复核的坐标数据。"""
    ocr_enabled = settings.get("ocr_enabled", True)
    redact_seals = settings.get("redact_seals", True)
    blue_seal = settings.get("blue_seal_enabled", True)
    red_ink = settings.get("red_ink_suppress", True)
    face_on = settings.get("face_detect_enabled", False)
    qr_on = settings.get("qr_detect_enabled", False)

    # key -> entity meta；occ_rects 记录去重后的文字出现框用于计数；pixel_boxes 按 key 存绘制框
    entities: dict[str, dict] = {}
    occ_rects: dict[str, list[tuple[int, int, int, int]]] = {}
    draw_boxes: dict[str, list[tuple[int, int, int, int]]] = {}
    ocr_items: list[dict] = []

    def register_entity(key: str, type_id: str, text: str, group_key: str | None, is_visual: bool = False):
        if key not in entities:
            entities[key] = {
                "key": key,
                "type_id": type_id,
                "text": text,
                "group_key": group_key,
                "count": 0,
                "is_visual": is_visual,
            }

    def add_text_occurrence(m: MatchItem, rects: list[tuple[int, int, int, int]]):
        key = entity_key_for(m.type_id, m.text, m.group_key)
        register_entity(key, m.type_id, m.text, m.group_key, False)
        ent = entities[key]
        # 若同一 key 来自 coref 不同原文，显示别名摘要
        if m.text != ent["text"] and m.text not in ent["text"].split("、") and ent["text"].count("、") < 2:
            ent["text"] = f"{ent['text']}、{m.text}"
        if rects:
            occ = (
                min(r[0] for r in rects), min(r[1] for r in rects),
                max(r[2] for r in rects), max(r[3] for r in rects),
            )
            if any(_iou_overlap(occ, old) > 0.5 for old in occ_rects.get(key, [])):
                return
            occ_rects.setdefault(key, []).append(occ)
            ent["count"] += 1
            draw_boxes.setdefault(key, []).extend(rects)

    _chk()
    if ocr_enabled:
        _chk()
        pass1_boxes = run_ocr_on_array(img_bgr)
        _chk()
        segments = _group_boxes_into_segments(pass1_boxes)
        ocr_items.extend({"text": b.text, "box": b.box} for b in pass1_boxes)

        seg_texts = []
        for seg in segments:
            seg_text = "".join(b.text for b in seg)
            if not seg_text:
                continue
            seg_texts.append(seg_text)
            spans = []
            pos = 0
            for b in seg:
                spans.append((pos, pos + len(b.text), b))
                pos += len(b.text)
            ms = select_non_overlapping(detector.detect(seg_text, use_ai=False))
            for m in ms:
                add_text_occurrence(m, rects_for_span_on_segment(seg_text, spans, m.start, m.end, img_bgr))

        # 红墨抑制二次识别：仅当页面确实存在红章墨迹时才跑第二遍 OCR（无红章页直接跳过，省一半时间）
        _chk()
        if red_ink and _red_pixel_ratio(img_bgr) > 0.0004:
            _chk()
            white_img = red_ink_suppression_image(img_bgr)
            pass2_boxes = run_ocr_on_array(white_img)
            ocr_items.extend({"text": b.text, "box": b.box} for b in pass2_boxes if b.score >= 0.5)
            segments2 = _group_boxes_into_segments(pass2_boxes)
            for seg in segments2:
                seg_text = "".join(b.text for b in seg)
                if not seg_text:
                    continue
                spans = []
                pos = 0
                for b in seg:
                    spans.append((pos, pos + len(b.text), b))
                    pos += len(b.text)
                ms = select_non_overlapping(detector.detect(seg_text, use_ai=False))
                for m in ms:
                    rects = rects_for_span_on_segment(seg_text, spans, m.start, m.end, white_img)
                    # 只在未被第一趟遮盖的区域补充框
                    existing_all = [b for bl in draw_boxes.values() for b in bl]
                    new_rects = [r for r in rects if not any(_iou_overlap(r, eb) > 0.4 for eb in existing_all)]
                    if new_rects:
                        add_text_occurrence(m, new_rects)

        # AI 文本语义识别：整页 OCR 文本一次或分块发给模型，再把返回值映射回本地 OCR 像素框
        _chk()
        if use_ai_text and settings.get("use_ai_text") and seg_texts:
            page_text = "\n".join(seg_texts)
            ai_matches = detector.detect_ai_only(page_text)
            # 按 (type_id, text, group_key) 去重取唯一值，在各 OCR 段内查找位置
            uniq_ai = list({(m.type_id, m.text, m.group_key): m for m in ai_matches}.values())
            for seg in segments:
                seg_text = "".join(b.text for b in seg)
                spans = []
                pos = 0
                for b in seg:
                    spans.append((pos, pos + len(b.text), b))
                    pos += len(b.text)
                for m in uniq_ai:
                    for mm in re.finditer(re.escape(m.text), seg_text):
                        local_m = MatchItem(mm.start(), mm.end(), m.type_id, m.text, "ai", group_key=m.group_key)
                        add_text_occurrence(local_m, rects_for_span_on_segment(seg_text, spans, local_m.start, local_m.end, img_bgr))

    # 印章（红章 + 蓝章）
    if redact_seals:
        seals = detect_color_seals(img_bgr, red=True, blue=blue_seal)
        if seals:
            key = "VISUAL:SEAL"
            register_entity(key, "SEAL_VISUAL", "印章区域（红/蓝章）", None, True)
            entities[key]["count"] += len(seals)
            draw_boxes.setdefault(key, []).extend(seals)

    # YuNet 人脸
    if face_on:
        faces = detect_faces_yunet(img_bgr)
        if faces:
            key = "VISUAL:FACE"
            register_entity(key, "VISUAL:人脸", "人脸区域（YuNet）", None, True)
            entities[key]["count"] += len(faces)
            draw_boxes.setdefault(key, []).extend(faces)

    # 二维码
    if qr_on:
        qrs = detect_qr_codes(img_bgr)
        if qrs:
            key = "VISUAL:QR"
            register_entity(key, "VISUAL:二维码", "二维码", None, True)
            entities[key]["count"] += len(qrs)
            draw_boxes.setdefault(key, []).extend(qrs)

    # AI 视觉定位
    if settings.get("use_ai_vision"):
        labels = settings.get("ai_vision_labels") or ["人脸", "手写签名", "印章"]
        try:
            client = detector.get_ai_client()
            found = client.ground_visuals(img_bgr, labels, model=detector.ai_vision_model)
            for label, rect in found:
                key = f"VISUAL:AI:{label}"
                register_entity(key, f"VISUAL:{label}", f"AI视觉·{label}", None, True)
                entities[key]["count"] += 1
                draw_boxes.setdefault(key, []).extend([rect])
        except Exception as exc:
            detector.record_error_once("ai_vision_err", f"AI 视觉定位失败（已跳过剩余失败图像的视觉调用并继续本地处理）：{str(exc)[:140]}")

    flat_boxes = [
        {"box": [int(r[0]), int(r[1]), int(r[2]), int(r[3])], "key": key}
        for key, bl in draw_boxes.items()
        for r in bl
    ]
    return {
        "entities": list(entities.values()),
        "boxes": flat_boxes,
        "ocr_items": ocr_items,
    }


def draw_boxes_on_image(img_bgr: np.ndarray, analysis_boxes: list[dict], settings: dict) -> np.ndarray:
    if settings.get("replacement_mode") == "blackbox":
        method, color = "fill", "#000000"
    else:
        method = settings.get("image_method", "fill")
        color = settings.get("image_color", "#000000")
    rects = [tuple(b["box"]) for b in analysis_boxes]
    out = apply_region_redaction(img_bgr, rects, method=method, color=color)
    if settings.get("replacement_mode") == "blackbox":
        # 黑框模式确保纯黑无残影覆盖
        return out
    return out


def redact_image_array(img_bgr: np.ndarray, detector, settings: dict, context) -> tuple[np.ndarray, int, dict, int]:
    """兼容旧调用接口。"""
    analysis = analyze_image(img_bgr, detector, settings, use_ai_text=True)
    out = draw_boxes_on_image(img_bgr, analysis["boxes"], settings)
    by_type: Counter = Counter()
    total_text_hits = 0
    seals = 0
    for e in analysis["entities"]:
        by_type[e["type_id"]] += e["count"]
        if e.get("is_visual"):
            if e["key"] == "VISUAL:SEAL":
                seals += e["count"]
        else:
            total_text_hits += e["count"]
    return out, total_text_hits, dict(by_type), seals


def draw_watermark_image(img_bgr: np.ndarray, text: str) -> np.ndarray:
    if not text:
        return img_bgr
    import cv2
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
