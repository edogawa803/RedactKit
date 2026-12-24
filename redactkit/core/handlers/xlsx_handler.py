from __future__ import annotations

from collections import Counter
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.comments import Comment


def process_xlsx_file(input_path: Path, output_path: Path, detector, context) -> dict:
    wb = load_workbook(str(input_path))
    all_matches = []
    chars = 0
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                val = cell.value
                if isinstance(val, str) and val and not val.startswith("="):
                    chars += len(val)
                    ms = detector.detect(val)
                    if ms:
                        new_val, _ = context.apply_to_text(val, ms)
                        cell.value = new_val
                        all_matches.extend(ms)
                if cell.comment and cell.comment.text:
                    cms = detector.detect(cell.comment.text)
                    if cms:
                        new_c, _ = context.apply_to_text(cell.comment.text, cms)
                        cell.comment = Comment(new_c, cell.comment.author or "")
                        all_matches.extend(cms)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(output_path))
    return {"hits": len(all_matches), "by_type": dict(Counter(m.type_id for m in all_matches)), "chars": chars}
