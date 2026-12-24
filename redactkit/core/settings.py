from __future__ import annotations

import json
import sys
from pathlib import Path

from .schemas import load_presets

APP_DATA_DIRNAME = "RedactKit"


def portable_root() -> Path:
    """绿色软件根目录：打包后为 exe 所在目录，开发时为项目根目录。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def default_output_dir() -> str:
    out = portable_root() / "output"
    return str(out)


def default_config() -> dict:
    preset = load_presets()[0]
    return {
        "preset_id": preset["id"],
        "entity_types": list(preset["types"]),
        "replacement_mode": "smart",
        "custom_template": "【{label}】",
        "use_rules": True,
        "use_has": False,
        "has_base_url": "http://127.0.0.1:8080/v1",
        "has_model": "HaS_Text",
        "custom_words": [],
        "custom_word_ignore_case": True,
        "custom_regexes": [
            {"label": "内部项目代号", "pattern": r"PRJ-[A-Z]{2}-\d{4}", "enabled": False},
        ],
        "ocr_enabled": True,
        "redact_seals": True,
        "image_method": "fill",
        "image_color": "#000000",
        "pdf_label_mode": True,
        "watermark_text": "",
        "output_dir": default_output_dir(),
        "naming_mode": "suffix",
        "suffix_text": "_脱敏",
        "keep_structure": True,
        "write_report": True,
        "preset_seal_synced": True,
    }


class SettingsStore:
    def __init__(self, path: Path | None = None):
        self.config_dir = (path or portable_root() / "config")
        self.config_dir.mkdir(parents=True, exist_ok=True)
        self.file = self.config_dir / "settings.json"
        self.dict = self.load()

    def load(self) -> dict:
        cfg = default_config()
        if self.file.exists():
            try:
                saved = json.loads(self.file.read_text(encoding="utf-8"))
                if isinstance(saved, dict):
                    cfg.update(saved)
            except Exception:
                pass
        return cfg

    def save(self, data: dict | None = None) -> None:
        if data is not None:
            self.dict = data
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.dict, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.file)
