from __future__ import annotations

from collections import Counter
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn
from docx.text.run import Run

from ..replacer import select_non_overlapping


def _all_runs(paragraph) -> list[Run]:
    return [Run(el, paragraph) for el in paragraph._p.iter(qn("w:r"))]


def iter_all_paragraphs(doc) -> list:
    """按固定顺序遍历正文、嵌套表格、页眉页脚的所有唯一段落（扫描与导出保持一致顺序）。"""
    out = []
    seen = set()

    def push_p(p):
        key = id(p._p)
        if key not in seen:
            seen.add(key)
            out.append(p)

    for p in doc.paragraphs:
        push_p(p)

    def walk_table(table):
        for row in table.rows:
            for cell in row.cells:
                for p in cell.paragraphs:
                    push_p(p)
                for t in cell.tables:
                    walk_table(t)

    for t in doc.tables:
        walk_table(t)

    for section in doc.sections:
        for hf in (section.header, section.footer, section.first_page_header, section.first_page_footer, section.even_page_header, section.even_page_footer):
            if hf is None:
                continue
            for p in hf.paragraphs:
                push_p(p)
            for t in hf.tables:
                walk_table(t)
    return out


def apply_text_edits_to_runs(runs: list[Run], edits: list[tuple[int, int, str]]) -> int:
    """edits: [(start, end, replacement)] 在段落拼接文本中的位置，返回应用条数。"""
    runs = [r for r in runs if r.text]
    if not runs or not edits:
        return 0
    spans = []
    pos = 0
    for r in runs:
        spans.append((pos, pos + len(r.text), r))
        pos += len(r.text)

    count = 0
    for ms, me, rep in sorted(edits, key=lambda x: -x[0]):
        overlapping = [(s, e, r) for (s, e, r) in spans if s < me and ms < e]
        if not overlapping:
            continue
        first_s, _, first_run = overlapping[0]
        last_s, _, last_run = overlapping[-1]
        if first_run is last_run:
            ls = ms - first_s
            le = me - first_s
            first_run.text = first_run.text[:ls] + rep + first_run.text[le:]
        else:
            ls = ms - first_s
            le = me - last_s
            first_run.text = first_run.text[:ls] + rep
            for _, _, r in overlapping[1:-1]:
                r.text = ""
            last_run.text = last_run.text[le:]
        count += 1
    return count


def redact_paragraph(paragraph, detector, context) -> list:
    runs = _all_runs(paragraph)
    full = "".join(r.text for r in runs)
    if not full:
        return []
    matches = select_non_overlapping(detector.detect(full))
    edits = [
        (m.start, m.end, m.fixed_rep if m.fixed_rep is not None else context.get_replacement(m.type_id, m.text, m.group_key))
        for m in matches
    ]
    apply_text_edits_to_runs(runs, edits)
    return matches


def process_docx_file(input_path: Path, output_path: Path, detector, context) -> dict:
    doc = Document(str(input_path))
    collected = []
    for p in iter_all_paragraphs(doc):
        collected.extend(redact_paragraph(p, detector, context))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
    return {"hits": len(collected), "by_type": dict(Counter(m.type_id for m in collected)), "chars": 0}
