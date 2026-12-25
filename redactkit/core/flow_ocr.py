from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from .ocr_engine import (
    detect_color_seals,
    detect_faces_yunet,
    detect_qr_codes,
    red_ink_suppression_image,
    run_ocr_on_array,
)


@dataclass
class _LBox:
    text: str
    box: list
    bbox: tuple[int, int, int, int]
    score: float


def _to_lboxes(raw_boxes) -> list[_LBox]:
    return [_LBox(b.text, b.box, b.bbox, b.score) for b in raw_boxes if b.text and b.text.strip()]


def _center_in_rect(cx: float, cy: float, r, pad: float = 0) -> bool:
    return (r[0] - pad) <= cx <= (r[2] + pad) and (r[1] - pad) <= cy <= (r[3] + pad)


def _group_into_lines(boxes: list[_LBox]) -> list[list[_LBox]]:
    if not boxes:
        return []
    items = sorted(boxes, key=lambda b: ((b.bbox[1] + b.bbox[3]) / 2, b.bbox[0]))
    lines: list[list[_LBox]] = []
    for b in items:
        x0, y0, x1, y1 = b.bbox
        cy, h = (y0 + y1) / 2, max(1, y1 - y0)
        best = None
        for ln in lines:
            ly0 = min(x.bbox[1] for x in ln)
            ly1 = max(x.bbox[3] for x in ln)
            lh = max(1, ly1 - ly0)
            lcy = (ly0 + ly1) / 2
            if abs(cy - lcy) <= 0.45 * min(h, lh):
                best = ln
                break
        if best is not None:
            best.append(b)
            best.sort(key=lambda x: x.bbox[0])
        else:
            lines.append([b])
    lines.sort(key=lambda ln: min(x.bbox[1] for x in ln))
    for ln in lines:
        ln.sort(key=lambda x: x.bbox[0])
    return lines


def _join_lines_into_flow(lines: list[list[_LBox]], page_w: int):
    """把整页 OCR 行按中文段落换行习惯连接：上一行满行且未以句号结尾时与下一行直接连接（处理跨行地址/姓名）。"""
    flow_parts: list[str] = []
    char_map: list[list[int] | None] = []
    geoms: list[list] = []
    texts: list[str] = []

    def append_box(b: _LBox):
        nonlocal texts, geoms
        box_idx = len(texts)
        texts.append(b.text)
        geoms.append(b.box)
        for orig_ci, ch in enumerate(b.text):
            if ch == " " or ch == "\t" or ch == "\u3000":
                continue  # 跳过 OCR 随机空格，映射表保留原框内真实下标
            flow_parts.append(ch)
            char_map.append([box_idx, orig_ci])

    for li, ln in enumerate(lines):
        for b in ln:
            append_box(b)
        sep = "\n"
        if li + 1 < len(lines):
            cur_right = max(x.bbox[2] for x in ln)
            cur_txt = "".join(x.text.strip() for x in ln).strip()
            last_ch = cur_txt[-1] if cur_txt else ""
            if cur_right > page_w * 0.55 and last_ch not in ("。", "；", "！", "？", ".", ";", "：", ":", "号"):
                sep = ""
            elif last_ch == "号" and cur_right > page_w * 0.5:
                sep = ""
        if sep:
            flow_parts.append(sep)
            char_map.append(None)

    return "".join(flow_parts), char_map, geoms, texts


def _quads_to_rects(bbox: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    return int(bbox[0]), int(bbox[1]), int(bbox[2]), int(bbox[3])


def build_image_flow(img_bgr: np.ndarray, settings: dict, cancel_event=None) -> dict:
    """本地 OCR + 印章红墨抑制补检 + 视觉目标检测，输出连续文本流与精确字符到框坐标映射（纯 JSON 可存）。"""
    from .cancel import RedactCancelled

    def _chk():
        if cancel_event is not None and cancel_event.is_set():
            raise RedactCancelled("用户取消 OCR")

    h_img, w_img = img_bgr.shape[:2]
    redact_seals = settings.get("redact_seals", True)
    blue_seal = settings.get("blue_seal_enabled", True)
    ocr_force = settings.get("_ocr_force", True)
    do_ocr = settings.get("ocr_enabled", True) or ocr_force

    _chk()
    seals = detect_color_seals(img_bgr, red=True, blue=blue_seal) if redact_seals else []

    pass1_raw = run_ocr_on_array(img_bgr) if do_ocr else []
    _chk()

    # 剔除落在公章区域内的 OCR 碎片（红章弧形文字会污染正文流）
    pass1_clean = []
    for b in _to_lboxes(pass1_raw):
        x0, y0, x1, y1 = b.bbox
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        if any(_center_in_rect(cx, cy, r, pad=-4) for r in seals):
            continue
        pass1_clean.append(b)

    lines1 = _group_into_lines(pass1_clean)
    flow1, map1, geoms, texts = _join_lines_into_flow(lines1, w_img)

    # 红墨抑制二次 OCR：只取未覆盖新区域的框，作为补充行附在后面
    extra_flow_parts: list[str] = []
    extra_map: list[list[int] | None] = []
    if settings.get("red_ink_suppress", False) and redact_seals and do_ocr:
        from .handlers.ocr_redact import _red_pixel_ratio
        if _red_pixel_ratio(img_bgr) > 0.0004:
            _chk()
            white_img = red_ink_suppression_image(img_bgr)
            pass2_raw = run_ocr_on_array(white_img)
            _chk()
            novel_boxes: list[_LBox] = []
            for b in _to_lboxes(pass2_raw):
                x0, y0, x1, y1 = b.bbox
                cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
                if any(_center_in_rect(cx, cy, r, pad=-10) for r in seals):
                    continue
                if b.score < 0.45:
                    continue
                # 中心点落在第一趟已有文本框内则视为重复框，跳过
                dup = any(bx[0] - 4 <= cx <= bx[2] + 4 and bx[1] - 4 <= cy <= bx[3] + 4 for bx in [o.bbox for o in pass1_clean])
                if not dup:
                    novel_boxes.append(b)
            if novel_boxes:
                lines2 = _group_into_lines(novel_boxes)
                f2, m2, g2, t2 = _join_lines_into_flow(lines2, w_img)
                offset_box = len(texts)
                texts.extend(t2)
                geoms.extend(g2)
                extra_map.append(None)
                for item in m2:
                    extra_map.append(None if item is None else [item[0] + offset_box, item[1]])
                extra_flow_parts.append("\n" + f2)

    flow_text = flow1 + "".join(extra_flow_parts)
    char_map = map1 + extra_map
    assert len(flow_text) == len(char_map), f"flow/char_map length mismatch: {len(flow_text)} vs {len(char_map)}"

    # 本地视觉目标（印章/人脸/二维码）：作为独立视觉实体直接遮盖，不参与文字流
    visual_entities: list[dict] = []
    visual_boxes: list[dict] = []

    def add_vis(key, type_id, label, rects):
        if not rects:
            return
        visual_entities.append({"key": key, "type_id": type_id, "text": label, "count": len(rects)})
        for r in rects:
            visual_boxes.append({"box": [int(r[0]), int(r[1]), int(r[2]), int(r[3])], "key": key, "is_visual": True})

    if redact_seals:
        add_vis("VISUAL:SEAL", "SEAL_VISUAL", "印章区域（红/蓝章）", seals)
    if settings.get("face_detect_enabled", False):
        add_vis("VISUAL:FACE", "VISUAL:人脸", "人脸区域（YuNet）", detect_faces_yunet(img_bgr))
    if settings.get("qr_detect_enabled", False):
        add_vis("VISUAL:QR", "VISUAL:二维码", "二维码", detect_qr_codes(img_bgr))

    return {
        "flow_text": flow_text,
        "char_map": char_map,
        "geoms": geoms,
        "texts": texts,
        "visual_entities": visual_entities,
        "visual_boxes": visual_boxes,
    }


def _cw(ch: str) -> float:
    if ch.isspace():
        return 0.3
    if ord(ch) > 0x2E80:
        # 中文逗号句号顿号等墨迹窄且偏左，按实际墨迹宽度权重避免挤压前侧数字串
        return 0.32 if ch in "，。、；：！？·" else (0.5 if ch in "（）《》【】「」" else 1.0)
    if ch in "()[]{}-":
        return 0.36
    return 0.56


def _bbox_of_quad(geom) -> tuple[int, int, int, int]:
    xs = [float(p[0]) for p in geom]
    ys = [float(p[1]) for p in geom]
    return int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys))





def _merge_line_rects(rects: list[tuple[int, int, int, int]], row_h: float) -> list[tuple[int, int, int, int]]:
    """把同一行相邻黑框矩形合并成一条完整黑带，消除框间白缝与半字残留。"""
    if not rects:
        return []
    rs = sorted(rects, key=lambda r: (round(r[1] / max(1.0, row_h * 0.5)), r[0]))
    merged: list[list[int]] = []
    for r in rs:
        x0, y0, x1, y1 = r
        if merged:
            px0, py0, px1, py1 = merged[-1]
            v_overlap = min(py1, y1) - max(py0, y0)
            min_h = max(1, min(py1 - py0, y1 - y0))
            if v_overlap > 0.5 * min_h and x0 <= px1 + row_h * 0.55:
                merged[-1] = [min(px0, x0), min(py0, y0), max(px1, x1), max(py1, y1)]
                continue
        merged.append([x0, y0, x1, y1])
    return [tuple(m) for m in merged]


def rects_for_flow_span(flow: dict, start: int, end: int) -> list[tuple[int, int, int, int]]:
    """根据字符映射计算匹配片段在原 OCR 框内对应的局部子框矩形（字重比例插值 + 安全边距）。"""
    char_map = flow["char_map"]
    texts = flow["texts"]
    geoms = flow["geoms"]
    by_box: dict[int, list[int]] = {}
    for i in range(max(0, start), min(len(char_map), end)):
        cm = char_map[i]
        if cm is not None:
            by_box.setdefault(cm[0], []).append(cm[1])

    out: list[tuple[int, int, int, int]] = []
    for box_idx, cidxs in by_box.items():
        text = texts[box_idx]
        ls = max(0, min(cidxs))
        le = min(len(text), max(cidxs) + 1)
        while le > ls and text[le - 1] in "，。、；,.;":
            le -= 1
        if le <= ls:
            continue

        bx0, by0, bx1, by1 = _bbox_of_quad(geoms[box_idx])
        weights = [_cw(c) for c in text]
        total = sum(weights) or 1.0
        span_w = max(1.0, float(bx1 - bx0))
        avg_cw = span_w / total

        x0 = bx0 - 2 if ls == 0 else int(bx0 + span_w * (sum(weights[:ls]) / total)) - max(2, int(avg_cw * 0.12))
        x1 = bx1 + 4 if le >= len(text) else int(bx0 + span_w * (sum(weights[:le]) / total)) + max(5, int(avg_cw * 0.25))
        y0 = by0 - 2
        y1 = by1 + 3
        out.append((int(x0), int(y0), int(x1), int(y1)))

    row_h = max(12.0, max((r[3] - r[1] for r in out), default=24))
    return _merge_line_rects(out, row_h)


def standalone_person_spans(flow: dict) -> list[tuple[int, int]]:
    """识别落款/签名栏中独立成框的 2~3 字姓名（无角色标签前缀，如右侧落款处的调解员签名）。"""
    from .patterns import SURNAMES, _is_plausible_person

    texts = flow["texts"]
    geoms = flow["geoms"]
    char_map = flow["char_map"]
    ft = flow["flow_text"]
    by_box: dict[int, list[int]] = {}
    for i, cm in enumerate(char_map):
        if cm is not None:
            by_box.setdefault(cm[0], []).append(i)

    out: list[tuple[int, int]] = []
    for bi, idxs in by_box.items():
        t = texts[bi].strip()
        if len(t) not in (2, 3) or t[0] not in SURNAMES or not _is_plausible_person(t):
            continue
        if not all("\u4e00" <= c <= "\u9fa5" for c in t):
            continue
        fs, fe = min(idxs), max(idxs) + 1
        pos = ft.find(t, fs, fe + 6)
        if pos < 0:
            continue
        bx0, by0, bx1, by1 = _bbox_of_quad(geoms[bi])
        blocked = False
        for oj, og in enumerate(geoms):
            if oj == bi:
                continue
            ox0, oy0, ox1, oy1 = _bbox_of_quad(og)
            if abs(oy0 - by0) < (by1 - by0) * 0.5 and ox1 <= bx0 + 6 and bx0 - ox1 < 160:
                lt = texts[oj]
                if lt.endswith(("：", ":")) or any(k in lt for k in ("调解员", "审判员", "书记员", "仲裁员", "代理人", "申请人")):
                    continue
                blocked = True
                break
        if not blocked:
            out.append((pos, pos + len(t)))
    return out
