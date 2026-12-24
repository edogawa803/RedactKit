from __future__ import annotations

from collections import Counter
from pathlib import Path

SUPPORTED_TEXT_EXTS = {".txt", ".md", ".csv", ".tsv", ".json", ".log", ".xml", ".html", ".htm", ".ini", ".yaml", ".yml", ".sql"}


def read_text_with_encoding(path: Path) -> tuple[str, str]:
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig"), "utf-8-sig"
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16"), "utf-16"
    for enc in ("utf-8", "gb18030"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8"


def process_text_file(input_path: Path, output_path: Path, detector, context) -> dict:
    text, enc = read_text_with_encoding(input_path)
    matches = detector.detect(text)
    new_text, count = context.apply_to_text(text, matches)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(new_text.encode(enc, errors="replace"))
    return {"hits": count, "by_type": dict(Counter(m.type_id for m in matches)), "chars": len(text)}
