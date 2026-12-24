from __future__ import annotations

import io
import math
import re
from collections import Counter
from pathlib import Path

import cv2
import fitz
import numpy as np
from docx import Document
from openpyxl import load_workbook
from openpyxl.comments import Comment

from .handlers.docx_handler import _all_runs, apply_text_edits_to_runs, iter_all_paragraphs
from .handlers.ocr_redact import (
    _CJK_BASE,
    _char_weight,
    draw_boxes_on_image,
    draw_watermark_image,
    sub_rect_for_span,
    analyze_image,
)
from .handlers.text_handler import SUPPORTED_TEXT_EXTS, read_text_with_encoding
from .replacer import MatchItem, RedactionContext, select_non_overlapping

PDF_SCAN_DPI = 180


class EntityBuilder:
    def __init__(self, context: RedactionContext):
        self.context = context
        self.map: dict[str, dict] = {}

    def key_for(self, m: MatchItem) -> str:
        return f"{m.type_id}||{m.group_key or m.text}"

    def add_match(self, m: MatchItem) -> str:
        key = self.key_for(m)
        rep = m.fixed_rep if m.fixed_rep is not None else self.context.get_replacement(m.type_id, m.text, m.group_key)
        if key not in self.map:
            self.map[key] = {
                "key": key, "type_id": m.type_id, "text": m.text, "group_key": m.group_key,
                "count": 0, "is_visual": False, "rep": rep, "enabled": True,
            }
        ent = self.map[key]
        if m.text != ent["text"] and m.text not in ent["text"].split("、") and ent["text"].count("、") < 2:
            ent["text"] = f"{ent['text']}、{m.text}"
        ent["count"] += 1
        return key

    def add_visual(self, key: str, type_id: str, label: str, count: int) -> str:
        if key not in self.map:
            self.map[key] = {
                "key": key, "type_id": type_id, "text": label, "group_key": None,
                "count": 0, "is_visual": True, "rep": "", "enabled": True,
            }
        self.map[key]["count"] += count
        return key

    def merge_image_analysis(self, analysis: dict) -> tuple[list[dict], list[dict]]:
        boxes = []
        for e in analysis["entities"]:
            k = e["key"]
            if e.get("is_visual"):
                self.add_visual(k, e["type_id"], e["text"], e["count"])
            else:
                # 图像分析的 text 已含别名摘要，这里直接用 e 的信息建实体并按其 count 累加
                if k not in self.map:
                    self.map[k] = {
                        "key": k, "type_id": e["type_id"], "text": e["text"], "group_key": e.get("group_key"),
                        "count": 0, "is_visual": False, "rep": self.context.get_replacement(e["type_id"], e["text"], e.get("group_key")),
                        "enabled": True,
                    }
                self.map[k]["count"] += e["count"]
        return list(analysis["boxes"]), boxes

    def list(self) -> list[dict]:
        return list(self.map.values())


def fingerprint(path: Path) -> list[int]:
    st = path.stat()
    return [int(st.st_size), int(st.st_mtime_ns)]


def _span_sub_rect_pdf(bbox, text: str, start: int, end: int) -> tuple[float, float, float, float]:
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


def _rect_overlap(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    ra, rb = fitz.Rect(a), fitz.Rect(b)
    inter = ra & rb
    if inter.is_empty:
        return 0.0
    return inter.get_area() / max(1e-6, min(ra.get_area(), rb.get_area()))


def _match_rect_on_lines(m: MatchItem, lines_data: list, page) -> list[tuple[float, float, float, float]]:
    found: list[tuple[float, float, float, float]] = []
    for line_text, spans, char_map in lines_data:
        for mm in re.finditer(re.escape(m.text), line_text):
            affected: dict[int, list[int]] = {}
            for si, ci in char_map[mm.start():mm.end()]:
                affected.setdefault(si, []).append(ci)
            span_rects = []
            for si, cidxs in affected.items():
                sp = spans[si]
                span_rects.append(_span_sub_rect_pdf(sp["bbox"], sp["text"], min(cidxs), max(cidxs) + 1))
            if span_rects:
                r = (min(x[0] for x in span_rects), min(x[1] for x in span_rects), max(x[2] for x in span_rects), max(x[3] for x in span_rects))
                if not any(_rect_overlap(r, old) > 0.5 for old in found):
                    found.append(r)
    try:
        for r in page.search_for(m.text):
            if r.width > 2 and r.height > 2:
                rt = (r.x0 - 0.8, r.y0 - 0.8, r.x1 + 0.8, r.y1 + 0.8)
                if not any(_rect_overlap(rt, old) > 0.5 for old in found):
                    found.append(rt)
    except Exception:
        pass
    return found


def _collect_text_pdf_rects(page, detector, settings: dict, builder: EntityBuilder):
    line_rects: list[tuple[tuple[float, float, float, float], str]] = []
    lines_data: list[tuple[str, list, list]] = []

    d = page.get_text("dict")
    for block in d.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            spans = [s for s in line.get("spans", []) if s.get("text")]
            if not spans:
                continue
            line_text = "".join(s["text"] for s in spans)
            char_map = [(si, ci) for si, s in enumerate(spans) for ci in range(len(s["text"]))]
            lines_data.append((line_text, spans, char_map))

            ms = select_non_overlapping(detector.detect(line_text, use_ai=False))
            for m in ms:
                key = builder.add_match(m)
                for r in _match_rect_on_lines(m, lines_data, page):
                    if not any(_rect_overlap(r, old[0]) > 0.5 for old in line_rects):
                        line_rects.append((r, key))

    if settings.get("use_ai_text"):
        page_text = page.get_text("text")
        try:
            ai_ms = detector.detect_ai_only(page_text)
        except Exception as exc:
            detector.errors.append(f"AI NER 请求失败：{exc}")
            ai_ms = []
        uniq_ai = list({(m.type_id, m.text, m.group_key): m for m in ai_ms}.values())
        for am in uniq_ai:
            rects_for_ai = _match_rect_on_lines(am, lines_data, page)
            if rects_for_ai:
                key = builder.add_match(am)
                # 同一 AI 实体多次出现时按唯一出现位置补充计数
                extra = max(0, len(rects_for_ai) - 1)
                builder.map[key]["count"] += extra
                for r in rects_for_ai:
                    if not any(_rect_overlap(r, old[0]) > 0.5 for old in line_rects):
                        line_rects.append((r, key))

    out = []
    for rect, key in line_rects:
        if not any(_rect_overlap(rect, o["box"]) > 0.6 for o in out):
            out.append({"box": [round(v, 2) for v in rect], "key": key, "is_visual": False})
    return out


def scan_file(input_path: Path, settings: dict, page_progress_cb=None) -> dict:
    from .detector import Detector

    detector = Detector(settings)
    context = detector.make_context()
    builder = EntityBuilder(context)
    ext = input_path.suffix.lower()
    fp = fingerprint(input_path)
    plan: dict = {"version": 1, "fingerprint": fp, "entities": []}
    errors_before = len(detector.errors)

    if ext in SUPPORTED_TEXT_EXTS:
        text, enc = read_text_with_encoding(input_path)
        ms = select_non_overlapping(detector.detect(text))
        mrecs = [{"start": m.start, "end": m.end, "key": builder.key_for(m)} for m in ms]
        for m in ms:
            builder.add_match(m)
        plan.update({"kind": "text", "enc": enc, "matches": mrecs, "text_cache": None})

    elif ext == ".docx":
        doc = Document(str(input_path))
        paras = iter_all_paragraphs(doc)
        units = []
        for idx, p in enumerate(paras):
            runs = _all_runs(p)
            full = "".join(r.text for r in runs)
            if not full:
                continue
            ms = select_non_overlapping(detector.detect(full))
            if ms:
                mrecs = []
                for m in ms:
                    key = builder.key_for(m)
                    builder.add_match(m)
                    mrecs.append({"start": m.start, "end": m.end, "key": key})
                units.append({"p_idx": idx, "matches": mrecs})
        plan.update({"kind": "docx", "units": units})

    elif ext == ".xlsx":
        wb = load_workbook(str(input_path))
        units = []
        for ws_idx, ws in enumerate(wb.worksheets):
            for row in ws.iter_rows():
                for cell in row:
                    val = cell.value
                    if isinstance(val, str) and val and not val.startswith("="):
                        ms = select_non_overlapping(detector.detect(val))
                        if ms:
                            mrecs = []
                            for m in ms:
                                key = builder.key_for(m)
                                builder.add_match(m)
                                mrecs.append({"start": m.start, "end": m.end, "key": key})
                            units.append({"sheet": ws_idx, "coord": cell.coordinate, "comment": False, "matches": mrecs})
                    if cell.comment and cell.comment.text:
                        cms = select_non_overlapping(detector.detect(cell.comment.text))
                        if cms:
                            mrecs = []
                            for m in cms:
                                key = builder.key_for(m)
                                builder.add_match(m)
                                mrecs.append({"start": m.start, "end": m.end, "key": key})
                            units.append({"sheet": ws_idx, "coord": cell.coordinate, "comment": True, "matches": mrecs})
        plan.update({"kind": "xlsx", "units": units})

    elif ext == ".pdf":
        src = fitz.open(str(input_path))
        pages = []
        try:
            for i in range(len(src)):
                if page_progress_cb:
                    page_progress_cb(i, len(src), f"{input_path.name} 第 {i + 1}/{len(src)} 页")
                page = src[i]
                plain_text = page.get_text("text").strip()
                is_scanned = len(plain_text) < 15 and (settings.get("ocr_enabled", True) or settings.get("redact_seals", True))
                if is_scanned:
                    pix = page.get_pixmap(dpi=PDF_SCAN_DPI, alpha=False)
                    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
                    if pix.n == 4:
                        img = img[:, :, :3]
                    bgr = img[:, :, ::-1].copy()
                    analysis = analyze_image(bgr, detector, settings, use_ai_text=True)
                    # 合并实体（rep 由 builder.context 统一分配，保持跨页一致）
                    for e in analysis["entities"]:
                        if e.get("is_visual"):
                            builder.add_visual(e["key"], e["type_id"], e["text"], e["count"])
                        else:
                            key = e["key"]
                            if key not in builder.map:
                                builder.map[key] = {
                                    "key": key, "type_id": e["type_id"], "text": e["text"], "group_key": e.get("group_key"),
                                    "count": 0, "is_visual": False,
                                    "rep": builder.context.get_replacement(e["type_id"], e["text"], e.get("group_key")), "enabled": True,
                                }
                            builder.map[key]["count"] += e["count"]
                    pages.append({
                        "page": i, "scanned": True, "w_px": pix.width, "h_px": pix.height,
                        "boxes": analysis["boxes"], "ocr_items": analysis["ocr_items"],
                    })
                else:
                    pre_count = sum(m["count"] for m in builder.map.values())
                    rects = _collect_text_pdf_rects(page, detector, settings, builder)
                    # AI 视觉全页可选：渲染当前 PDF 页并叠加视觉框
                    if settings.get("use_ai_vision") and settings.get("ai_vision_all_pdf"):
                        pix = page.get_pixmap(dpi=150, alpha=False)
                        img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
                        bgr = img[:, :, :3][:, :, ::-1].copy() if pix.n >= 3 else img
                        try:
                            labels = settings.get("ai_vision_labels") or ["人脸", "手写签名"]
                            found = detector.get_ai_client().ground_visuals(bgr, labels, model=detector.ai_vision_model)
                            sx, sy = page.rect.width / pix.width, page.rect.height / pix.height
                            vcount: Counter = Counter()
                            vrects: list[dict] = []
                            for lbl, r in found:
                                key = f"VISUAL:AI:{lbl}"
                                vcount[key] += 1
                                vrects.append({"box": [r[0] * sx, r[1] * sy, r[2] * sx, r[3] * sy], "key": key, "is_visual": True})
                            for k, c in vcount.items():
                                builder.add_visual(k, f"VISUAL:{k.split(':', 2)[-1]}", f"AI视觉·{k.split(':', 2)[-1]}", c)
                            rects.extend(vrects)
                        except Exception as exc:
                            detector.record_error_once("ai_vision_err", f"PDF 页 AI 视觉定位失败（已回退本地检测）：{str(exc)[:140]}")
                    pages.append({"page": i, "scanned": False, "rects": rects})
                if page_progress_cb:
                    page_progress_cb(i + 1, len(src), f"{input_path.name} 第 {i + 1}/{len(src)} 页")
        finally:
            src.close()
        plan.update({"kind": "pdf", "pages": pages})

    elif ext in {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff"}:
        raw = input_path.read_bytes()
        arr = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_COLOR)
        if arr is None:
            raise ValueError("无法解码图片文件")
        analysis = analyze_image(arr, detector, settings, use_ai_text=True)
        for e in analysis["entities"]:
            if e.get("is_visual"):
                builder.add_visual(e["key"], e["type_id"], e["text"], e["count"])
            else:
                key = e["key"]
                if key not in builder.map:
                    builder.map[key] = {
                        "key": key, "type_id": e["type_id"], "text": e["text"], "group_key": e.get("group_key"),
                        "count": 0, "is_visual": False,
                        "rep": builder.context.get_replacement(e["type_id"], e["text"], e.get("group_key")), "enabled": True,
                    }
                builder.map[key]["count"] += e["count"]
        plan.update({"kind": "image", "boxes": analysis["boxes"], "ocr_items": analysis["ocr_items"]})
    else:
        raise ValueError(f"不支持的文件格式：{ext}")

    plan["entities"] = builder.list()
    plan["errors"] = detector.errors[errors_before:]
    return plan


def plan_stats(plan: dict, settings: dict) -> dict:
    by_type: Counter = Counter()
    hits = 0
    seals = 0
    for e in plan.get("entities", []):
        if not e.get("enabled", True):
            continue
        c = int(e.get("count", 0))
        by_type[e["type_id"]] += c
        if e.get("is_visual"):
            if e["key"] == "VISUAL:SEAL":
                seals += c
        else:
            hits += c
    return {"hits": hits, "by_type": dict(by_type), "seals": seals}


def apply_offset_reps(text: str, mrecs: list[dict], emap: dict[str, dict]) -> str:
    active = [m for m in mrecs if emap.get(m["key"], {}).get("enabled", True)]
    active.sort(key=lambda m: -m["start"])
    for m in active:
        e = emap[m["key"]]
        text = text[:m["start"]] + str(e["rep"]) + text[m["end"]:]
    return text


def apply_file_plan(input_path: Path, output_path: Path, plan: dict, settings: dict, cancel_event=None, page_cb=None) -> dict:
    fp = plan.get("fingerprint")
    if fp and input_path.exists() and input_path.stat().st_size != fp[0]:
        raise ValueError("原文件在识别后已被修改，请重新执行“开始识别”后再导出")

    emap = {e["key"]: e for e in plan.get("entities", [])}
    kind = plan.get("kind")
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    if kind == "text":
        text, _ = read_text_with_encoding(input_path)
        enc = plan.get("enc", "utf-8")
        text = apply_offset_reps(text, plan.get("matches", []), emap)
        output_path.write_bytes(text.encode(enc, errors="replace"))

    elif kind == "docx":
        doc = Document(str(input_path))
        paras = iter_all_paragraphs(doc)
        unit_map = {u["p_idx"]: u["matches"] for u in plan.get("units", [])}
        for idx, ms in unit_map.items():
            if idx < len(paras):
                runs = _all_runs(paras[idx])
                edits = [(m["start"], m["end"], str(emap[m["key"]]["rep"])) for m in ms if emap.get(m["key"], {}).get("enabled", True) and m["key"] in emap]
                apply_text_edits_to_runs(runs, edits)
        doc.save(str(output_path))

    elif kind == "xlsx":
        wb = load_workbook(str(input_path))
        for u in plan.get("units", []):
            ws = wb.worksheets[u["sheet"]]
            cell = ws[u["coord"]]
            ms = [m for m in u["matches"] if emap.get(m["key"], {}).get("enabled", True)]
            if not ms:
                continue
            if u["comment"] and cell.comment:
                new_c = apply_offset_reps(cell.comment.text, u["matches"], emap)
                cell.comment = Comment(new_c, cell.comment.author or "")
            elif not u["comment"] and isinstance(cell.value, str):
                cell.value = apply_offset_reps(cell.value, u["matches"], emap)
        wb.save(str(output_path))

    elif kind == "pdf":
        src = fitz.open(str(input_path))
        out = fitz.open()
        label_mode = settings.get("pdf_label_mode", True)
        watermark = settings.get("watermark_text", "").strip()
        try:
            for entry in plan.get("pages", []):
                if cancel_event is not None and cancel_event.is_set():
                    break
                i = entry["page"]
                if entry.get("scanned"):
                    page = src[i]
                    pix = page.get_pixmap(dpi=PDF_SCAN_DPI, alpha=False)
                    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
                    bgr = img[:, :, :3][:, :, ::-1].copy() if pix.n >= 3 else img
                    active_boxes = [b for b in entry.get("boxes", []) if emap.get(b["key"], {}).get("enabled", True)]
                    redacted = draw_boxes_on_image(bgr, active_boxes, settings)
                    redacted = draw_watermark_image(redacted, watermark)
                    ok, buf = cv2.imencode(".png", redacted)
                    if not ok:
                        raise RuntimeError("扫描页图像编码失败")
                    npage = out.new_page(width=page.rect.width, height=page.rect.height)
                    npage.insert_image(npage.rect, stream=buf.tobytes())
                else:
                    page = src[i]
                    active = [r for r in entry.get("rects", []) if emap.get(r["key"], {}).get("enabled", True)]
                    for r in active:
                        page.add_redact_annot(fitz.Rect(r["box"]), fill=(1, 1, 1))
                    if active:
                        page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE)
                        for r in active:
                            rect = fitz.Rect(r["box"])
                            rep = "" if r.get("is_visual") else str(emap[r["key"]]["rep"])
                            _draw_pdf_label_or_bar(page, rect, rep, label_mode)
                    out.insert_pdf(src, from_page=i, to_page=i)
                    if watermark:
                        _add_pdf_watermark(out[-1], watermark)
                if page_cb:
                    page_cb(i + 1, len(plan.get("pages", [])))
            out.save(str(output_path), garbage=4, deflate=True, clean=True)
        finally:
            out.close()
            src.close()

    elif kind == "image":
        raw = input_path.read_bytes()
        arr = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_COLOR)
        if arr is None:
            raise ValueError("无法解码图片文件")
        active_boxes = [b for b in plan.get("boxes", []) if emap.get(b["key"], {}).get("enabled", True)]
        out = draw_boxes_on_image(arr, active_boxes, settings)
        out = draw_watermark_image(out, settings.get("watermark_text", "").strip())
        ext = output_path.suffix.lower()
        params = [int(cv2.IMWRITE_JPEG_QUALITY), 95] if ext in (".jpg", ".jpeg") else []
        enc_ext = ext if ext in (".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tiff") else ".png"
        ok, buf = cv2.imencode(enc_ext, out, params)
        if not ok:
            raise RuntimeError("图片编码失败")
        output_path.write_bytes(buf.tobytes())
    else:
        raise ValueError(f"未知的计划类型：{kind}")

    st = plan_stats(plan, settings)
    st["cancelled"] = bool(cancel_event is not None and cancel_event.is_set())
    return st


def _estimate_text_width(text: str, fontsize: float) -> float:
    return sum(fontsize * (1.0 if ord(c) > _CJK_BASE else 0.55) for c in text)


def _draw_pdf_label_or_bar(page, r: fitz.Rect, rep: str, label_mode: bool):
    fs = min(8.0, max(5.0, r.height * 0.68))
    fits_label = bool(rep) and label_mode and _estimate_text_width(rep, fs) <= max(r.width * 1.8, 50)
    if fits_label:
        box = fitz.Rect(r.x0, r.y0, min(page.rect.width - 4, r.x0 + max(r.width, _estimate_text_width(rep, fs) + 6)), r.y1)
        rc = page.insert_textbox(box, rep, fontname="china-s", fontsize=fs, color=(0.16, 0.28, 0.85), align=fitz.TEXT_ALIGN_LEFT, overlay=True)
        if rc >= 0:
            return
    page.draw_rect(r, color=None, fill=(0.08, 0.08, 0.10), overlay=True)


draw_pdf_label_or_bar = _draw_pdf_label_or_bar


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
            rx = cx + (xx - cx) * cos_a - (y - cy) * sin_a
            ry = cy + (xx - cx) * sin_a + (y - cy) * cos_a
            pt = fitz.Point(rx, ry)
            if -100 <= pt.x <= w + 100 and -50 <= pt.y <= h + 50:
                try:
                    page.insert_text(pt, text, fontname="china-s", fontsize=fontsize, color=(0.35, 0.42, 0.6), fill_opacity=0.10, morph=(pt, matrix), overlay=True)
                except Exception:
                    return


def add_word_to_plan(plan: dict, word: str, label: str, rep_text: str, input_path: Path) -> dict:
    """在复核界面手动补充一个漏识别的敏感词，并立即定位到计划的坐标/偏移中。"""
    word = (word or "").strip()
    if not word:
        return plan
    label = (label or "补充敏感词").strip() or "补充敏感词"
    key = f"MANUAL:{word}"
    rep = rep_text.strip() if rep_text and rep_text.strip() else f"【{label}】"
    type_id = f"CUSTOM:{label}"

    emap = {e["key"]: e for e in plan["entities"]}
    if key not in emap:
        ent = {"key": key, "type_id": type_id, "text": word, "group_key": None, "count": 0, "is_visual": False, "rep": rep, "enabled": True}
        plan["entities"].append(ent)
        emap[key] = ent
    else:
        emap[key]["enabled"] = True
        emap[key]["rep"] = rep

    def overlap_range(s, e, existing):
        return any(s < m["end"] and m["start"] < e for m in existing)

    kind = plan.get("kind")
    if kind == "text":
        text, _ = read_text_with_encoding(input_path)
        for m in re.finditer(re.escape(word), text):
            if not overlap_range(m.start(), m.end(), plan["matches"]):
                plan["matches"].append({"start": m.start(), "end": m.end(), "key": key})
        emap[key]["count"] = sum(1 for m in plan["matches"] if m["key"] == key)

    elif kind == "docx":
        doc = Document(str(input_path))
        paras = iter_all_paragraphs(doc)
        unit_map = {u["p_idx"]: u for u in plan["units"]}
        for idx, p in enumerate(paras):
            full = "".join(r.text for r in _all_runs(p))
            for m in re.finditer(re.escape(word), full):
                u = unit_map.get(idx)
                if u is None:
                    u = {"p_idx": idx, "matches": []}
                    plan["units"].append(u)
                    unit_map[idx] = u
                if not overlap_range(m.start(), m.end(), u["matches"]):
                    u["matches"].append({"start": m.start(), "end": m.end(), "key": key})
        emap[key]["count"] = sum(sum(1 for m in u["matches"] if m["key"] == key) for u in plan["units"])

    elif kind == "xlsx":
        wb = load_workbook(str(input_path))
        unit_map = {(u["sheet"], u["coord"], u["comment"]): u for u in plan["units"]}
        for ws_idx, ws in enumerate(wb.worksheets):
            for row in ws.iter_rows():
                for cell in row:
                    for is_c, txt in ((False, cell.value if isinstance(cell.value, str) and not cell.value.startswith("=") else ""), (True, cell.comment.text if cell.comment else "")):
                        if not txt:
                            continue
                        for m in re.finditer(re.escape(word), txt):
                            uk = (ws_idx, cell.coordinate, is_c)
                            u = unit_map.get(uk)
                            if u is None:
                                u = {"sheet": ws_idx, "coord": cell.coordinate, "comment": is_c, "matches": []}
                                plan["units"].append(u)
                                unit_map[uk] = u
                            if not overlap_range(m.start(), m.end(), u["matches"]):
                                u["matches"].append({"start": m.start(), "end": m.end(), "key": key})
        emap[key]["count"] = sum(sum(1 for m in u["matches"] if m["key"] == key) for u in plan["units"])

    elif kind == "pdf":
        src = fitz.open(str(input_path))
        try:
            for entry in plan["pages"]:
                i = entry["page"]
                if entry.get("scanned"):
                    for oi in entry.get("ocr_items", []):
                        if word in oi["text"]:
                            b = oi["box"]
                            quad = [[float(p[0]), float(p[1])] for p in b]
                            # 在该框内找子串位置
                            st = oi["text"].find(word)
                            r = sub_rect_for_span(quad, oi["text"], st, st + len(word))
                            if not any(_rect_overlap(r, tuple(o["box"])) > 0.5 for o in entry["boxes"]):
                                entry["boxes"].append({"box": list(r), "key": key, "is_visual": False})
                                emap[key]["count"] += 1
                else:
                    for r in src[i].search_for(word):
                        rt = (r.x0 - 1, r.y0 - 1, r.x1 + 1, r.y1 + 1)
                        if not any(_rect_overlap(rt, tuple(o["box"])) > 0.5 for o in entry["rects"]):
                            entry["rects"].append({"box": [round(v, 2) for v in rt], "key": key, "is_visual": False})
                            emap[key]["count"] += 1
        finally:
            src.close()

    elif kind == "image":
        for oi in plan.get("ocr_items", []):
            if word in oi["text"]:
                b = oi["box"]
                quad = [[float(p[0]), float(p[1])] for p in b]
                st = oi["text"].find(word)
                r = sub_rect_for_span(quad, oi["text"], st, st + len(word))
                if not any(_rect_overlap(r, tuple(o["box"])) > 0.5 for o in plan["boxes"]):
                    plan["boxes"].append({"box": list(r), "key": key, "is_visual": False})
                    emap[key]["count"] += 1

    return plan


def build_text_preview(text: str, mrecs: list[dict], emap: dict[str, dict]) -> tuple[str, str]:
    """返回 (原文带高亮 HTML, 脱敏后文本)。"""
    import html

    parts = []
    last = 0
    active = sorted([m for m in mrecs if emap.get(m["key"], {}).get("enabled", True)], key=lambda x: x["start"])
    for m in active:
        s, e = m["start"], m["end"]
        if s < last or s >= e or e > len(text):
            continue
        parts.append(html.escape(text[last:s]))
        parts.append(f'<span style="background-color:#7A3540;color:#FFFFFF;">{html.escape(text[s:e])}</span>')
        last = e
    parts.append(html.escape(text[last:]))
    redacted = apply_offset_reps(text, mrecs, emap)
    return "".join(parts).replace("\n", "<br>"), redacted
