from __future__ import annotations

from collections import Counter
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn
from docx.text.run import Run

from ..replacer import select_non_overlapping


def _all_runs(paragraph) -> list[Run]:
    return [Run(el, paragraph) for el in paragraph._p.iter(qn("w:r"))]


def redact_paragraph(paragraph, detector, context) -> list:
    runs = _all_runs(paragraph)
    runs = [r for r in runs if r.text]
    if not runs:
        return []
    full = "".join(r.text for r in runs)
    matches = select_non_overlapping(detector.detect(full))
    if not matches:
        return []

    # 计算每个 run 在段落全文中的区间
    spans = []
    pos = 0
    for r in runs:
        spans.append((pos, pos + len(r.text), r))
        pos += len(r.text)

    # 记录非重叠替换区间及替换文本（从后往前应用，保证坐标不失效）
    edits = [(m.start, m.end, context.get_replacement(m.type_id, m.text), m) for m in reversed(matches)]

    for ms, me, rep, _ in edits:
        overlapping = [(s, e, r) for (s, e, r) in spans if s < me and ms < e]
        if not overlapping:
            continue
        first_s, first_e, first_run = overlapping[0]
        last_s, last_e, last_run = overlapping[-1]
        if first_run is last_run:
            ls = ms - first_s
            le = me - first_s
            first_run.text = first_run.text[:ls] + rep + first_run.text[le:]
        else:
            ls = ms - first_s
            le = me - last_s
            first_run.text = first_run.text[:ls] + rep
            for s, e, r in overlapping[1:-1]:
                r.text = ""
            last_run.text = last_run.text[le:]

    return [m for _, _, _, m in edits]


def _iter_table_paragraphs(table):
    for row in table.rows:
        for cell in row.cells:
            for p in cell.paragraphs:
                yield p
            for t in cell.tables:
                yield from _iter_table_paragraphs(t)


def process_docx_file(input_path: Path, output_path: Path, detector, context) -> dict:
    doc = Document(str(input_path))
    collected = []

    for p in doc.paragraphs:
        collected.extend(redact_paragraph(p, detector, context))
    # 表格（含嵌套表格与合并单元格去重）
    seen_p = set()
    for t in doc.tables:
        for p in _iter_table_paragraphs(t):
            key = id(p._p)
            if key not in seen_p:
                seen_p.add(key)
                collected.extend(redact_paragraph(p, detector, context))

    seen_hf = set()
    for section in doc.sections:
        for hf in (section.header, section.footer, section.first_page_header, section.first_page_footer, section.even_page_header, section.even_page_footer):
            if hf is None:
                continue
            key = id(hf._element)
            if key in seen_hf:
                continue
            seen_hf.add(key)
            for p in hf.paragraphs:
                collected.extend(redact_paragraph(p, detector, context))
            for t in hf.tables:
                for p in _iter_table_paragraphs(t):
                    if id(p._p) not in seen_p:
                        seen_p.add(id(p._p))
                        collected.extend(redact_paragraph(p, detector, context))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
    return {"hits": len(collected), "by_type": dict(Counter(m.type_id for m in collected)), "chars": 0}
