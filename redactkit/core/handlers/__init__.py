from __future__ import annotations

from pathlib import Path

from .text_handler import SUPPORTED_TEXT_EXTS, process_text_file
from .docx_handler import process_docx_file
from .xlsx_handler import process_xlsx_file
from .pdf_handler import process_pdf_file
from .image_handler import SUPPORTED_IMAGE_EXTS, process_image_file

ALL_SUPPORTED_EXTS = SUPPORTED_TEXT_EXTS | {".docx", ".xlsx", ".pdf"} | SUPPORTED_IMAGE_EXTS


def process_file(input_path: Path, output_path: Path, detector, settings: dict, context, cancel_event, page_cb=None) -> dict:
    ext = input_path.suffix.lower()
    if ext in SUPPORTED_TEXT_EXTS:
        return process_text_file(input_path, output_path, detector, context)
    if ext == ".docx":
        return process_docx_file(input_path, output_path, detector, context)
    if ext == ".xlsx":
        return process_xlsx_file(input_path, output_path, detector, context)
    if ext == ".pdf":
        return process_pdf_file(input_path, output_path, detector, settings, context, cancel_event, page_cb)
    if ext in SUPPORTED_IMAGE_EXTS:
        return process_image_file(input_path, output_path, detector, settings, context)
    raise ValueError(f"不支持的文件格式：{ext}")
