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
from .flow_ocr import build_image_flow, rects_for_flow_span, standalone_person_spans
from .patterns import (
    _is_plausible_person,
    _is_plausible_org,
    NAME_KEEP_TYPES,
    find_kept_party_orgs,
    find_lawyer_names,
    ORG_PROTECTED_TYPES,
    ORG_REJECT_KEYWORDS,
)


def _key_is_protected_person_or_org(key: str, persons: set[str], orgs: set[str]) -> bool:
    if "||" not in key:
        return False
    tid, val = key.split("||", 1)
    if tid == "PERSON" and val in persons:
        return True
    if tid in ORG_PROTECTED_TYPES and val in orgs:
        return True
    return False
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

PDF_SCAN_DPI = 150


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


def _run_ai_vision(bgr: np.ndarray, detector: Detector, settings: dict) -> tuple[list[dict], list[tuple[str, str, str]]]:
    """调用 AI 视觉定位，返回 (visual_boxes, [(key, type_id, label)...])。失败时记录一次错误并回退本地结果。"""
    if not settings.get("use_ai_vision"):
        return [], []
    labels = settings.get("ai_vision_labels") or ["人脸", "手写签名", "印章"]
    vboxes: list[dict] = []
    vis_entries: list[tuple[str, str, str]] = []
    try:
        client = detector.get_ai_client()
        found = client.ground_visuals(bgr, labels, model=detector.ai_vision_model)
        for label, rect in found:
            key = f"VISUAL:AI:{label}"
            vboxes.append({"box": [int(v) for v in rect], "key": key, "is_visual": True})
            vis_entries.append((key, f"VISUAL:{label}", f"AI视觉·{label}"))
    except Exception as exc:
        detector.record_error_once("ai_vision_err", f"AI 视觉定位失败（已跳过并继续本地处理）：{str(exc)[:140]}")
    return vboxes, vis_entries


def _ai_matches_in_text(text: str, templates: list[MatchItem]) -> list[MatchItem]:
    out = []
    for t in templates:
        if not t.text:
            continue
        for m in re.finditer(re.escape(t.text), text):
            out.append(MatchItem(m.start(), m.end(), t.type_id, t.text, 'ai', group_key=t.group_key))
    return out


def _char_rects_for_span(char_bboxes: list, s: int, e: int) -> list[tuple[float, float, float, float]]:
    """按 rawdict 的真实字符包围盒直接拼接精确矩形（空格跳过），彻底避免字重比例估算切字。"""
    out: list[list[float]] = []
    for i in range(max(0, s), min(len(char_bboxes), e)):
        bb = char_bboxes[i]
        if bb is None:
            continue
        r = [float(bb[0]) - 0.7, float(bb[1]) - 0.5, float(bb[2]) + 0.7, float(bb[3]) + 0.5]
        if out and r[0] <= out[-1][2] + 2.0 and abs((r[1] + r[3]) / 2 - (out[-1][1] + out[-1][3]) / 2) < (r[3] - r[1]):
            out[-1][2] = max(out[-1][2], r[2])
            out[-1][1] = min(out[-1][1], r[1])
            out[-1][3] = max(out[-1][3], r[3])
        else:
            out.append(r)
    return [tuple(r) for r in out]


def _pdf_local_line_rects(page, detector, builder: 'EntityBuilder'):
    line_rects = []
    matched_values: dict[str, str] = {}
    d = page.get_text('rawdict')
    for block in d.get('blocks', []):
        if block.get('type') != 0:
            continue
        for line in block.get('lines', []):
            char_list: list[str] = []
            char_bboxes: list = []
            for s in line.get('spans', []):
                for ch in s.get('chars', []):
                    c = ch.get('c', '')
                    if not c:
                        continue
                    char_list.append(c)
                    char_bboxes.append(None if c.isspace() else ch.get('bbox'))
            if not char_list:
                continue
            line_text = ''.join(char_list)
            ms = select_non_overlapping(detector.detect(line_text, use_ai=False, use_has=False))
            for m in ms:
                key = builder.add_match(m)
                matched_values.setdefault(m.text, key)
                rects = _char_rects_for_span(char_bboxes, m.start, m.end)
                if rects:
                    r = (min(x[0] for x in rects), min(x[1] for x in rects), max(x[2] for x in rects), max(x[3] for x in rects))
                    if not any(_rect_overlap(r, old[0]) > 0.5 for old in line_rects):
                        line_rects.append((r, key))

    # 用 PyMuPDF 全文精确检索补充同一实体在全文的所有出现位置及跨行/跨 span 完整四边形，防止漏框或只框一部分
    for val, key in matched_values.items():
        if len(val) < 2:
            continue
        try:
            for r in page.search_for(val):
                if r.width > 2 and r.height > 2:
                    rt = (r.x0 - 0.6, r.y0 - 0.5, r.x1 + 0.6, r.y1 + 0.5)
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
        src = fitz.open(str(input_path))
        page_entries: dict[int, dict] = {}
        text_lrects: dict[int, list] = {}
        page_flows: dict[int, dict] = {}
        local_ms_pages: dict[int, list[MatchItem]] = {}
        ai_texts_by_page: dict[int, str] = {}

        forced_ocr_logged = False
        protected_names: set[str] = set()
        protected_orgs: set[str] = set()
        try:
            # 第一阶段：本地 OCR 与本地规则（强制所有无文字层页面做 OCR）
            for i in range(len(src)):
                if cancel_event is not None and cancel_event.is_set():
                    raise RedactCancelled("用户取消 PDF 识别")
                page = src[i]
                plain_text = page.get_text("text").strip()
                is_scanned = len(plain_text) < 15
                if is_scanned and not settings.get("ocr_enabled", True) and not forced_ocr_logged:
                    forced_ocr_logged = True
                    if settings.get("_log_cb"):
                        settings["_log_cb"](f"{input_path.name}：检测到纯扫描图片页但 OCR 开关为关，已自动强制开启 OCR 识别（防止原样输出未脱敏文件）", "WARN")

                if is_scanned:
                    if page_progress_cb:
                        page_progress_cb(i / max(1, len(src)) * 0.8, 1.0, f"{input_path.name} 正在 OCR 识别扫描页 {i + 1}/{len(src)}")
                    pix = page.get_pixmap(dpi=PDF_SCAN_DPI, alpha=False)
                    arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
                    bgr = (arr[:, :, :3][:, :, ::-1]).copy()
                    s_cfg = dict(settings)
                    s_cfg["_ocr_force"] = True
                    flow = build_image_flow(bgr, s_cfg, cancel_event=cancel_event)
                    page_flows[i] = flow
                    ft = flow["flow_text"]
                    protected_names.update(find_lawyer_names(ft))
                    protected_orgs.update(find_kept_party_orgs(ft))
                    ai_texts_by_page[i] = ft
                    local_ms_pages[i] = select_non_overlapping(detector.detect(ft, use_ai=False, use_has=False)) if ft else []
                    if ft and "PERSON" in detector.entity_types:
                        extra_p = [MatchItem(s, e, "PERSON", ft[s:e], "context") for s, e in standalone_person_spans(flow)]
                        if extra_p:
                            local_ms_pages[i] = select_non_overlapping(list(local_ms_pages[i]) + extra_p)
                    page_entries[i] = {"page": i, "scanned": True, "flow": flow}
                    if page_progress_cb:
                        page_progress_cb((i + 1) / max(1, len(src)) * 0.8, 1.0, f"{input_path.name} 扫描页 {i + 1}/{len(src)} 识别完成")
                else:
                    protected_names.update(find_lawyer_names(page.get_text("text")))
                    protected_orgs.update(find_kept_party_orgs(page.get_text("text")))
                    lrects = _pdf_local_line_rects(page, detector, builder)
                    if settings.get("use_ai_vision") and settings.get("ai_vision_all_pdf"):
                        pix = page.get_pixmap(dpi=PDF_SCAN_DPI, alpha=False)
                        arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
                        bgr = (arr[:, :, :3][:, :, ::-1]).copy()
                        vb, ve = _run_ai_vision(bgr, detector, settings)
                        sx, sy = page.rect.width / max(1, pix.width), page.rect.height / max(1, pix.height)
                        for item in vb:
                            x0, y0, x1, y1 = item["box"]
                            lrects.append(((x0 * sx, y0 * sy, x1 * sx, y1 * sy), item["key"]))
                        text_lrects[i] = lrects
                        ai_texts_by_page[i] = page.get_text("text")
                        page_entries[i] = {"page": i, "scanned": False, "_ai_vis_entries": ve, "_ai_vis_boxes": vb}
                        continue
                    text_lrects[i] = lrects
                    ai_texts_by_page[i] = page.get_text("text")
                    page_entries[i] = {"page": i, "scanned": False}

            # 收集文本页本地规则结果（上面已运行 _pdf_local_line_rects 登记过文本页实体；文本页命中由 lrects 保留）

            # 第二阶段：全文件跨页跨段合并批量 AI 语义识别
            # 律师姓名全保留：跨页汇总所有已识别的律师姓名，过滤本地、独立签名框、AI 及扫尾匹配
            if protected_names or protected_orgs:
                for i in list(local_ms_pages.keys()):
                    local_ms_pages[i] = [
                        m for m in local_ms_pages[i]
                        if not (m.type_id == "PERSON" and m.text in protected_names)
                        and not (m.type_id in ORG_PROTECTED_TYPES and m.text in protected_orgs)
                    ]
                for i, rects_list in text_lrects.items():
                    text_lrects[i] = [(r, k) for r, k in rects_list if not _key_is_protected_person_or_org(k, protected_names, protected_orgs)]

            ordered_texts = [ai_texts_by_page[i] for i in sorted(ai_texts_by_page.keys())]
            ai_templates = detector.batch_ner_templates(ordered_texts, log_cb=settings.get("_log_cb")) if settings.get("use_ai_text") else []
            if protected_names or protected_orgs:
                ai_templates = [
                    t for t in ai_templates
                    if not (t.type_id == "PERSON" and t.text in protected_names)
                    and not (t.type_id in ORG_PROTECTED_TYPES and t.text in protected_orgs)
                ]

            # 第三阶段：跨页已知实体汇总（本地标签可信人名/机构 + AI 识别实体），全文扫尾补所有出现位置
            known_values: dict[tuple[str, str], str | None] = {}  # (type_id, val) -> group_key
            keep_all_names = bool(settings.get("keep_all_names", True))
            for i, ms in local_ms_pages.items():
                for m in ms:
                    if keep_all_names and m.type_id in NAME_KEEP_TYPES and m.fixed_rep is None:
                        continue
                    if m.type_id == "PERSON" and m.source == "context" and _is_plausible_person(m.text):
                        known_values[(m.type_id, m.text)] = m.group_key
                    elif m.type_id == "INSTITUTION_NAME" and _is_plausible_org(m.text):
                        known_values[(m.type_id, m.text)] = m.group_key
                    elif m.fixed_rep is not None:
                        known_values[(m.type_id, m.text)] = m.group_key
            if protected_names or protected_orgs:
                for (tid, val) in list(known_values.keys()):
                    if (tid == "PERSON" and val in protected_names) or (tid in ORG_PROTECTED_TYPES and val in protected_orgs):
                        del known_values[(tid, val)]
            # 银行简称扫尾：已从全称（如“华夏银行股份有限公司重庆分行”）确认的机构，提取“XX银行”简称覆盖全文提及处
            for (tid, val) in list(known_values.keys()):
                bpos = val.find("银行")
                if 0 <= bpos <= 10:
                    short = val[:bpos + 2]
                    if 4 <= len(short) <= 12 and not any(k in short for k in ORG_REJECT_KEYWORDS):
                        known_values.setdefault((tid, short), None)
            for t in ai_templates:
                known_values[(t.type_id, t.text)] = t.group_key

            if page_progress_cb:
                page_progress_cb(0.84, 1.0, f"{input_path.name} 正在映射脱敏位置…")
            page_final_ms: dict[int, list[MatchItem]] = {}
            page_boxes: dict[int, list[dict]] = {}

            for i in sorted(page_entries.keys()):
                if cancel_event is not None and cancel_event.is_set():
                    raise RedactCancelled("用户取消映射")
                entry = page_entries[i]
                if not entry.get("scanned"):
                    page = src[i]
                    if ai_templates:
                        _pdf_apply_ai_to_lines(page, text_lrects[i], ai_templates, builder)
                    # 跨页已知值扫尾补充到文本页（用 search_for 精确定位）
                    extra_k = {}
                    for (tid, val), gk in known_values.items():
                        if len(val) < 2:
                            continue
                        # 同类型已有出现则无需重复扫（但仍用 search_for 补缺漏出现）
                        for r in page.search_for(val):
                            rt = (r.x0 - 1, r.y0 - 1, r.x1 + 1, r.y1 + 1)
                            k = f"{tid}||{gk or val}"
                            if k not in builder.map:
                                continue
                            if not any(_rect_overlap(rt, old[0]) > 0.4 for old in text_lrects[i]):
                                text_lrects[i].append((rt, k))
                                extra_k[k] = extra_k.get(k, 0) + 1
                    for k, c in extra_k.items():
                        if k in builder.map:
                            builder.map[k]["count"] += c
                    vis_keys_added: dict[str, int] = {}
                    for item in entry.get("_ai_vis_boxes", []):
                        vis_keys_added[item["key"]] = vis_keys_added.get(item["key"], 0) + 1
                    for key, tid, lbl in entry.get("_ai_vis_entries", []):
                        if vis_keys_added.get(key):
                            builder.add_visual(key, tid, lbl, vis_keys_added.pop(key))
                    dedup_rects = []
                    for rect, key in text_lrects[i]:
                        if not any(_rect_overlap(rect, o["box"]) > 0.6 for o in dedup_rects):
                            is_v = key.startswith("VISUAL:")
                            if is_v and key not in builder.map:
                                builder.add_visual(key, "VISUAL", key, 1)
                            dedup_rects.append({"box": [round(v, 2) for v in rect], "key": key, "is_visual": is_v})
                    entry["rects"] = dedup_rects
                    entry.pop("_ai_vis_entries", None)
                    entry.pop("_ai_vis_boxes", None)
                    continue

                flow = entry["flow"]
                ft = flow["flow_text"]
                cand_ms = list(local_ms_pages.get(i, [])) + _ai_matches_in_text(ft, ai_templates)
                for (tid, val), gk in known_values.items():
                    if len(val) < 2:
                        continue
                    for m in re.finditer(re.escape(val), ft):
                        cand_ms.append(MatchItem(m.start(), m.end(), tid, val, "context", group_key=gk))

                fms = select_non_overlapping(cand_ms)
                page_final_ms[i] = fms
                emap_local: dict[str, str] = {}
                boxes = list(flow.get("visual_boxes", []))
                hcnt = Counter()
                occ_seq = 0
                for m in fms:
                    if m.fixed_rep is not None:
                        rep = m.fixed_rep
                    else:
                        rep = builder.context.get_replacement(m.type_id, m.text, m.group_key)
                    key = builder.key_for(m)
                    if key not in builder.map:
                        builder.map[key] = {
                            "key": key, "type_id": m.type_id, "text": m.text, "group_key": m.group_key,
                            "count": 0, "is_visual": False, "rep": rep, "enabled": True,
                        }
                    builder.map[key]["count"] += 1
                    hcnt[m.type_id] += 1
                    occ_seq += 1
                    rects = rects_for_flow_span(flow, m.start, m.end)
                    for r in rects:
                        boxes.append({"box": [int(x) for x in r], "key": key, "is_visual": False})

                for ve in flow.get("visual_entities", []):
                    builder.add_visual(ve["key"], ve["type_id"], ve["text"], ve["count"])

                if settings.get("use_ai_vision"):
                    page = src[i]
                    pix = page.get_pixmap(dpi=PDF_SCAN_DPI, alpha=False)
                    arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
                    page_bgr = (arr[:, :, :3][:, :, ::-1]).copy()
                    av_boxes, av_ents = _run_ai_vision(page_bgr, detector, settings)
                    av_counts: dict[str, int] = {}
                    for item in av_boxes:
                        boxes.append({"box": item["box"], "key": item["key"], "is_visual": True})
                        av_counts[item["key"]] = av_counts.get(item["key"], 0) + 1
                    for key, tid, lbl in av_ents:
                        if av_counts.get(key):
                            builder.add_visual(key, tid, lbl, av_counts.pop(key))

                entry["boxes"] = boxes

            pages = [page_entries[i] for i in sorted(page_entries.keys())]
            if protected_names or protected_orgs:
                used_keys = {b["key"] for p in pages for b in (p.get("boxes") or p.get("rects") or [])}
                for k in list(builder.map.keys()):
                    if _key_is_protected_person_or_org(k, protected_names, protected_orgs) and k not in used_keys:
                        del builder.map[k]
        finally:
            src.close()
        plan.update({"kind": "pdf", "pages": pages})

    elif ext in {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff"}:
        raw = input_path.read_bytes()
        arr = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_COLOR)
        if arr is None:
            raise ValueError("无法解码图片文件")
        s_cfg = dict(settings)
        s_cfg["_ocr_force"] = True
        flow = build_image_flow(arr, s_cfg, cancel_event=cancel_event)
        ft = flow["flow_text"]
        local_ms = select_non_overlapping(detector.detect(ft, use_ai=False, use_has=False)) if ft else []
        if ft and "PERSON" in detector.entity_types:
            extra_p = [MatchItem(s, e, "PERSON", ft[s:e], "context") for s, e in standalone_person_spans(flow)]
            if extra_p:
                local_ms = select_non_overlapping(list(local_ms) + extra_p)
        ai_tpl = detector.batch_ner_templates([ft], log_cb=settings.get("_log_cb")) if (settings.get("use_ai_text") and ft) else []
        ai_ms = _ai_matches_in_text(ft, ai_tpl) if ai_tpl else []
        fms = select_non_overlapping(local_ms + ai_ms)
        protected_names = find_lawyer_names(ft)
        protected_orgs = find_kept_party_orgs(ft)
        if protected_names or protected_orgs:
            fms = [
                m for m in fms
                if not (m.type_id == "PERSON" and m.text in protected_names)
                and not (m.type_id in ORG_PROTECTED_TYPES and m.text in protected_orgs)
            ]

        for ve in flow.get("visual_entities", []):
            builder.add_visual(ve["key"], ve["type_id"], ve["text"], ve["count"])
        boxes = list(flow.get("visual_boxes", []))
        av_boxes, av_ents = _run_ai_vision(arr, detector, settings)
        av_counts: dict[str, int] = {}
        for item in av_boxes:
            boxes.append({"box": item["box"], "key": item["key"], "is_visual": True})
            av_counts[item["key"]] = av_counts.get(item["key"], 0) + 1
        for key, tid, lbl in av_ents:
            if av_counts.get(key):
                builder.add_visual(key, tid, lbl, av_counts.pop(key))
        for m in fms:
            rep = m.fixed_rep if m.fixed_rep is not None else builder.context.get_replacement(m.type_id, m.text, m.group_key)
            key = builder.key_for(m)
            if key not in builder.map:
                builder.map[key] = {
                    "key": key, "type_id": m.type_id, "text": m.text, "group_key": m.group_key,
                    "count": 0, "is_visual": False, "rep": rep, "enabled": True,
                }
            builder.map[key]["count"] += 1
            for r in rects_for_flow_span(flow, m.start, m.end):
                boxes.append({"box": [int(x) for x in r], "key": key, "is_visual": False})
        plan.update({"kind": "image", "boxes": boxes, "flow": flow, "ocr_items": []})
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
                    if entry.get("flow"):
                        ft = entry["flow"]["flow_text"]
                        for m in re.finditer(re.escape(word), ft):
                            for r in rects_for_flow_span(entry["flow"], m.start(), m.end()):
                                if not any(_rect_overlap(r, tuple(o["box"])) > 0.5 for o in entry["boxes"]):
                                    entry["boxes"].append({"box": list(r), "key": key, "is_visual": False})
                                    emap[key]["count"] += 1
                    for oi in ([] if entry.get("flow") else entry.get("ocr_items", [])):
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
        if plan.get("flow"):
            ft = plan["flow"]["flow_text"]
            for m in re.finditer(re.escape(word), ft):
                for r in rects_for_flow_span(plan["flow"], m.start(), m.end()):
                    if not any(_rect_overlap(r, tuple(o["box"])) > 0.5 for o in plan["boxes"]):
                        plan["boxes"].append({"box": list(r), "key": key, "is_visual": False})
                        emap[key]["count"] += 1
        for oi in ([] if plan.get("flow") else plan.get("ocr_items", [])):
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
