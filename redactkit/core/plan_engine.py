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
from .cancel import RedactCancelled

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


def _ai_matches_in_text(text: str, templates: list[MatchItem]) -> list[MatchItem]:
    out = []
    for t in templates:
        if not t.text:
            continue
        for m in re.finditer(re.escape(t.text), text):
            out.append(MatchItem(m.start(), m.end(), t.type_id, t.text, 'ai', group_key=t.group_key))
    return out


def _pdf_local_line_rects(page, detector, builder: 'EntityBuilder'):
    line_rects = []
    matched_values: dict[str, str] = {}
    d = page.get_text('dict')
    for block in d.get('blocks', []):
        if block.get('type') != 0:
            continue
        for line in block.get('lines', []):
            spans = [s for s in line.get('spans', []) if s.get('text')]
            if not spans:
                continue
            line_text = ''.join(s['text'] for s in spans)
            char_map = [(si, ci) for si, s in enumerate(spans) for ci in range(len(s['text']))]
            ms = select_non_overlapping(detector.detect(line_text, use_ai=False, use_has=False))
            for m in ms:
                key = builder.add_match(m)
                matched_values.setdefault(m.text, key)
                affected = {}
                for si, ci in char_map[m.start:m.end]:
                    affected.setdefault(si, []).append(ci)
                span_rects = []
                for si, cidxs in affected.items():
                    sp = spans[si]
                    span_rects.append(_span_sub_rect_pdf(sp['bbox'], sp['text'], min(cidxs), max(cidxs) + 1))
                if span_rects:
                    r = (min(x[0] for x in span_rects), min(x[1] for x in span_rects), max(x[2] for x in span_rects), max(x[3] for x in span_rects))
                    if not any(_rect_overlap(r, old[0]) > 0.5 for old in line_rects):
                        line_rects.append((r, key))

    # 用 PyMuPDF 全文精确检索补充同一实体在全文的所有出现位置及跨行/跨 span 完整四边形，防止漏框或只框一部分
    for val, key in matched_values.items():
        if len(val) < 2:
            continue
        try:
            for r in page.search_for(val):
                if r.width > 2 and r.height > 2:
                    rt = (r.x0 - 0.8, r.y0 - 0.8, r.x1 + 0.8, r.y1 + 0.8)
                    if not any(_rect_overlap(rt, old[0]) > 0.5 for old in line_rects):
                        line_rects.append((rt, key))
        except Exception:
            continue
    return line_rects


def _pdf_apply_ai_to_lines(page, line_rects, templates: list[MatchItem], builder: 'EntityBuilder'):
    added_counts = {}
    for t in templates:
        found = []
        try:
            for r in page.search_for(t.text):
                if r.width > 2 and r.height > 2:
                    rt = (r.x0 - 0.8, r.y0 - 0.8, r.x1 + 0.8, r.y1 + 0.8)
                    if not any(_rect_overlap(rt, old[0]) > 0.5 for old in line_rects) and not any(_rect_overlap(rt, f) > 0.5 for f in found):
                        found.append(rt)
        except Exception:
            continue
        if found:
            key = builder.key_for(t)
            if key not in builder.map:
                builder.map[key] = {
                    'key': key, 'type_id': t.type_id, 'text': t.text, 'group_key': t.group_key,
                    'count': 0, 'is_visual': False,
                    'rep': builder.context.get_replacement(t.type_id, t.text, t.group_key), 'enabled': True,
                }
            for r in found:
                line_rects.append((r, key))
            added_counts[key] = added_counts.get(key, 0) + len(found)
    for key, c in added_counts.items():
        if key in builder.map:
            builder.map[key]['count'] += c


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


def _collect_text_pdf_rects(page, detector, settings: dict, builder: EntityBuilder, ai_templates: list[MatchItem] | None = None):
    line_rects = _pdf_local_line_rects(page, detector, builder)
    if ai_templates is None and settings.get('use_ai_text'):
        try:
            ai_templates = detector.batch_ner_templates([page.get_text('text')], log_cb=settings.get('_log_cb'))
        except Exception as exc:
            detector.record_error_once('ai_pdf_err', f'AI 识别异常（已回退本地规则）：{str(exc)[:120]}')
            ai_templates = []
    if ai_templates:
        _pdf_apply_ai_to_lines(page, line_rects, ai_templates, builder)
    out = []
    for rect, key in line_rects:
        if not any(_rect_overlap(rect, o['box']) > 0.6 for o in out):
            out.append({'box': [round(v, 2) for v in rect], 'key': key, 'is_visual': False})
    return out


def scan_file(input_path: Path, settings: dict, page_progress_cb=None, cancel_event=None) -> dict:
    if cancel_event is not None and cancel_event.is_set():
        raise RedactCancelled('用户取消任务')
    settings = dict(settings)
    if cancel_event is not None:
        settings['_cancel_event'] = cancel_event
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
        full_texts = ["".join(r.text for r in _all_runs(p)) for p in paras]
        local_ms_list = [select_non_overlapping(detector.detect(full, use_ai=False, use_has=False)) if full else [] for full in full_texts]
        ai_tpl = detector.batch_ner_templates(full_texts, log_cb=settings.get("_log_cb")) if settings.get("use_ai_text") else []
        units = []
        for idx, full in enumerate(full_texts):
            if not full:
                continue
            ms = select_non_overlapping(local_ms_list[idx] + _ai_matches_in_text(full, ai_tpl)) if ai_tpl else local_ms_list[idx]
            if ms:
                mrecs = []
                for m in ms:
                    key = builder.add_match(m)
                    mrecs.append({"start": m.start, "end": m.end, "key": key})
                units.append({"p_idx": idx, "matches": mrecs})
        plan.update({"kind": "docx", "units": units})

    elif ext == ".xlsx":
        wb = load_workbook(str(input_path))
        raw_units = []
        all_texts = []
        for ws_idx, ws in enumerate(wb.worksheets):
            for row in ws.iter_rows():
                for cell in row:
                    val = cell.value
                    if isinstance(val, str) and val and not val.startswith("="):
                        lms = select_non_overlapping(detector.detect(val, use_ai=False, use_has=False))
                        raw_units.append((ws_idx, cell.coordinate, False, val, lms))
                        all_texts.append(val)
                    if cell.comment and cell.comment.text:
                        ctext = cell.comment.text
                        lms = select_non_overlapping(detector.detect(ctext, use_ai=False, use_has=False))
                        raw_units.append((ws_idx, cell.coordinate, True, ctext, lms))
                        all_texts.append(ctext)
        ai_tpl = detector.batch_ner_templates(all_texts, log_cb=settings.get("_log_cb")) if settings.get("use_ai_text") else []
        units = []
        for ws_idx, coord, is_c, val, lms in raw_units:
            ms = select_non_overlapping(lms + _ai_matches_in_text(val, ai_tpl)) if ai_tpl else lms
            if ms:
                mrecs = []
                for m in ms:
                    key = builder.add_match(m)
                    mrecs.append({"start": m.start, "end": m.end, "key": key})
                units.append({"sheet": ws_idx, "coord": coord, "comment": is_c, "matches": mrecs})
        plan.update({"kind": "xlsx", "units": units})

    elif ext == ".pdf":
        from concurrent.futures import ThreadPoolExecutor
        from .handlers.ocr_redact import _iou_overlap, sub_rect_for_span

        src = fitz.open(str(input_path))
        page_entries = {}
        text_line_rects = {}
        ai_texts_by_page = {}
        ocr_rendered_jobs = []
        try:
            for i in range(len(src)):
                if cancel_event is not None and cancel_event.is_set():
                    raise RedactCancelled('用户取消 PDF 识别')
                if page_progress_cb:
                    page_progress_cb(i, len(src), f"{input_path.name} 准备第 {i + 1}/{len(src)} 页")
                page = src[i]
                plain_text = page.get_text("text").strip()
                is_scanned = len(plain_text) < 15 and (settings.get("ocr_enabled", True) or settings.get("redact_seals", True))
                if is_scanned:
                    pix = page.get_pixmap(dpi=PDF_SCAN_DPI, alpha=False)
                    arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
                    bgr = (arr[:, :, :3][:, :, ::-1]).copy()
                    ocr_rendered_jobs.append((i, bgr))
                else:
                    line_rects = _pdf_local_line_rects(page, detector, builder)
                    text_line_rects[i] = line_rects
                    page_entries[i] = {"page": i, "scanned": False, "rects": line_rects}
                    ai_texts_by_page[i] = page.get_text("text")

            if ocr_rendered_jobs:
                workers = max(1, min(3, int(settings.get("scan_concurrency", 2) or 2)))

                def _local_ocr_job(item):
                    idx, bgr_img = item
                    if cancel_event is not None and cancel_event.is_set():
                        raise RedactCancelled('用户取消 OCR')
                    res = analyze_image(bgr_img, detector, settings, use_ai_text=False, cancel_event=cancel_event)
                    if cancel_event is not None and cancel_event.is_set():
                        raise RedactCancelled('用户取消 OCR')
                    return idx, res, bgr_img.shape[1], bgr_img.shape[0]

                pool = ThreadPoolExecutor(max_workers=workers)
                try:
                    futs = [pool.submit(_local_ocr_job, job) for job in ocr_rendered_jobs]
                    results_iter = []
                    for fut in futs:
                        if cancel_event is not None and cancel_event.is_set():
                            for f in futs:
                                f.cancel()
                            raise RedactCancelled('用户取消 OCR 扫描页')
                        results_iter.append(fut.result())
                    for idx, analysis, pw, ph in results_iter:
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
                        page_entries[idx] = {
                            "page": idx, "scanned": True, "w_px": pw, "h_px": ph,
                            "boxes": analysis["boxes"], "ocr_items": analysis["ocr_items"],
                        }
                        ai_texts_by_page[idx] = "\n".join(dict.fromkeys(oi["text"] for oi in analysis["ocr_items"]))

                finally:
                    pool.shutdown(wait=False, cancel_futures=True)

            ordered_texts = [ai_texts_by_page[i] for i in sorted(ai_texts_by_page.keys())]
            ai_templates = detector.batch_ner_templates(ordered_texts, log_cb=settings.get("_log_cb")) if settings.get("use_ai_text") else []

            for i in sorted(page_entries.keys()):
                entry = page_entries[i]
                page = src[i]
                if not entry.get("scanned"):
                    if ai_templates:
                        _pdf_apply_ai_to_lines(page, text_line_rects[i], ai_templates, builder)
                    dedup_rects = []
                    for rect, key in text_line_rects[i]:
                        if not any(_rect_overlap(rect, o["box"]) > 0.6 for o in dedup_rects):
                            dedup_rects.append({"box": [round(v, 2) for v in rect], "key": key, "is_visual": False})
                    if settings.get("use_ai_vision") and settings.get("ai_vision_all_pdf"):
                        pix = page.get_pixmap(dpi=150, alpha=False)
                        img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
                        bgr = img[:, :, :3][:, :, ::-1].copy()
                        try:
                            labels = settings.get("ai_vision_labels") or ["人脸", "手写签名"]
                            found = detector.get_ai_client().ground_visuals(bgr, labels, model=detector.ai_vision_model)
                            sx, sy = page.rect.width / pix.width, page.rect.height / pix.height
                            vcount = Counter()
                            for lbl, r in found:
                                key = f"VISUAL:AI:{lbl}"
                                vcount[key] += 1
                                dedup_rects.append({"box": [r[0] * sx, r[1] * sy, r[2] * sx, r[3] * sy], "key": key, "is_visual": True})
                            for k, c in vcount.items():
                                builder.add_visual(k, f"VISUAL:{k.split(':', 2)[-1]}", f"AI视觉·{k.split(':', 2)[-1]}", c)
                        except Exception as exc:
                            detector.record_error_once("ai_vision_err", f"PDF 页 AI 视觉定位失败（已回退本地检测）：{str(exc)[:140]}")
                    entry["rects"] = dedup_rects
                else:
                    if ai_templates and ai_texts_by_page.get(i):
                        pix = page.get_pixmap(dpi=PDF_SCAN_DPI, alpha=False)
                        arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
                        bgr = (arr[:, :, :3][:, :, ::-1]).copy()
                        ocr_items = entry.get("ocr_items", [])
                        cur_boxes = list(entry["boxes"])
                        new_hits = Counter()
                        for t in ai_templates:
                            val = t.text
                            for oi in ocr_items:
                                ot = oi["text"]
                                pos = ot.find(val)
                                while pos != -1:
                                    r = sub_rect_for_span(oi["box"], ot, pos, pos + len(val), img_bgr=bgr)
                                    if not any(_iou_overlap(r, tuple(ob["box"])) > 0.5 for ob in cur_boxes):
                                        cur_boxes.append({"box": [int(x) for x in r], "key": builder.key_for(t), "is_visual": False})
                                        new_hits[builder.key_for(t)] += 1
                                    pos = ot.find(val, pos + len(val))
                        for k, c in new_hits.items():
                            if k not in builder.map:
                                t_match = next((tt for tt in ai_templates if builder.key_for(tt) == k), None)
                                if t_match:
                                    builder.map[k] = {
                                        "key": k, "type_id": t_match.type_id, "text": t_match.text, "group_key": t_match.group_key,
                                        "count": 0, "is_visual": False,
                                        "rep": builder.context.get_replacement(t_match.type_id, t_match.text, t_match.group_key), "enabled": True,
                                    }
                            if k in builder.map:
                                builder.map[k]["count"] += c
                        entry["boxes"] = cur_boxes
            pages = [page_entries[i] for i in sorted(page_entries.keys())]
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
            if cancel_event is not None and cancel_event.is_set():
                break
            if idx < len(paras):
                runs = _all_runs(paras[idx])
                edits = [(m["start"], m["end"], str(emap[m["key"]]["rep"])) for m in ms if emap.get(m["key"], {}).get("enabled", True) and m["key"] in emap]
                apply_text_edits_to_runs(runs, edits)
        doc.save(str(output_path))

    elif kind == "xlsx":
        wb = load_workbook(str(input_path))
        for u in plan.get("units", []):
            if cancel_event is not None and cancel_event.is_set():
                break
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
                    is_blackbox = settings.get("replacement_mode") == "blackbox"
                    for r in active:
                        page.add_redact_annot(fitz.Rect(r["box"]), fill=(0, 0, 0) if is_blackbox else (1, 1, 1))
                    if active:
                        page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE)
                        for r in active:
                            rect = fitz.Rect(r["box"])
                            if is_blackbox:
                                page.draw_rect(rect, color=None, fill=(0, 0, 0), overlay=True)
                                continue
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

    is_cancelled = bool(cancel_event is not None and cancel_event.is_set())
    if is_cancelled and output_path.exists():
        try:
            output_path.unlink()
        except OSError:
            pass
        raise RedactCancelled("用户取消导出")
    st = plan_stats(plan, settings)
    st["cancelled"] = is_cancelled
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
