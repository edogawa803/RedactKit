from __future__ import annotations

import json
import sys
from pathlib import Path

from .schemas import load_presets


def portable_root() -> Path:
    """绿色软件根目录：打包后为 exe 所在目录，开发时为项目根目录。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def default_output_dir() -> str:
    out = portable_root() / "output"
    return str(out)


def default_config() -> dict:
    preset = next((p for p in load_presets() if p["id"] == "legal"), load_presets()[0])
    return {
        "keep_all_names": True,
        "keep_all_names_migrated": True,
        "preset_id": "legal",
        "entity_types": list(preset["types"]),
        "replacement_mode": "blackbox",
        "custom_template": "【{label}】",
        "tag_template_overrides": {},
        "use_rules": True,
        "use_has": False,
        "has_base_url": "http://127.0.0.1:8080/v1",
        "has_model": "HaS_Text",
        "custom_words": [],
        "custom_replacements": {},
        "custom_word_ignore_case": True,
        "custom_entities": [],
        "custom_regexes": [
            {"label": "内部项目代号", "pattern": r"PRJ-[A-Z]{2}-\d{4}", "enabled": False},
        ],
        "regex_timeout": 1.0,
        "ocr_enabled": True,
        "redact_seals": True,
        "blue_seal_enabled": True,
        "red_ink_suppress": False,
        "seal_speed_migrated": True,
        "face_detect_enabled": False,
        "qr_detect_enabled": False,
        "image_method": "fill",
        "image_color": "#000000",
        "pdf_label_mode": True,
        "watermark_text": "",
        "output_dir": default_output_dir(),
        "naming_mode": "suffix",
        "suffix_text": "_脱敏",
        "keep_structure": True,
        "write_report": False,
        "workflow_mode": "direct",
        "scan_concurrency": 2,
        # AI 接口设置（注意：ai_api_key 永不写入此文件）
        "ai_provider": "deepseek",
        "ai_base_url": "https://api.deepseek.com",
        "ai_model": "deepseek-flash",
        "ai_vision_model": "deepseek-flash",
        "ai_timeout": 25,
        "ai_max_retries": 2,
        "ai_use_proxy": False,
        "use_ai_text": False,
        "use_ai_vision": False,
        "ai_vision_all_pdf": False,
        "ai_vision_labels": ["人脸", "手写签名", "身份证", "银行卡", "二维码"],
        "ai_chunk_chars": 4000,
        "ai_focus_semantic": True,
        "ai_domain_legal": True,
        "legal_default_migrated": True,
        "direct_default_migrated": True,
        "ocr_force_default_migrated": True,
        "ai_privacy_consent": False,
        "ai_verified": False,
        "ai_verified_sig": "",
        "ai_verified_note": "",
    }


def ai_config_signature(s: dict) -> str:
    return "|".join([
        str(s.get("ai_provider", "custom")),
        str(s.get("ai_base_url", "")).strip().rstrip("/"),
        str(s.get("ai_model", "")).strip(),
        str(s.get("ai_vision_model", "") or s.get("ai_model", "")).strip(),
    ])


def _migrate_old_ai_settings(cfg: dict) -> None:
    from .ai_client import AI_PROVIDERS

    pid = cfg.get("ai_provider", "kimi")
    info = AI_PROVIDERS.get(pid, AI_PROVIDERS["custom"])
    url = str(cfg.get("ai_base_url", "")).lower()
    if cfg.get("ai_timeout") == 60:
        cfg["ai_timeout"] = 25
    m = str(cfg.get("ai_model", "") or "")
    vm = str(cfg.get("ai_vision_model", "") or "")

    if "deepseek" in url:
        if m in ("", "deepseek-chat", "deepseek-reasoner"):
            cfg["ai_model"] = "deepseek-flash"
        if vm in ("", "deepseek-chat", "deepseek-reasoner"):
            cfg["ai_vision_model"] = "deepseek-flash"
    elif "moonshot" in url or "kimi" in url:
        # 优先采用 kimi-k2.6 非推理极速模型（默认不会向不支持它的 Key 硬塞 moonshot-v1 旧模型，点一键接入还会实时按列表再选）
        if m in ("", "moonshot-v1-8k", "moonshot-v1-auto", "kimi-k2.5"):
            cfg["ai_model"] = info.get("default_model", "kimi-k2.6")
        if vm in ("", "moonshot-v1-8k-vision-preview", "moonshot-v1-32k-vision-preview"):
            cfg["ai_vision_model"] = info.get("default_vision", "kimi-k2.6")
    elif "openai" in url:
        if m == "":
            cfg["ai_model"] = info.get("default_model", "gpt-4o-mini")
        if vm == "":
            cfg["ai_vision_model"] = info.get("default_vision", "gpt-4o-mini")
    if not vm and pid in AI_PROVIDERS and "ai_vision_model" in AI_PROVIDERS[pid]:
        if not cfg.get("ai_vision_model"):
            cfg["ai_vision_model"] = AI_PROVIDERS[pid].get("default_vision", "")


def _migrate_saved_config(cfg: dict) -> None:
    """对磁盘读取的旧 settings.json 一次性升级默认值；必须在合并进 default_config() 之前执行。"""
    if not cfg.get("legal_default_migrated"):
        if cfg.get("preset_id") in ("general", None, ""):
            legal_p = next((p for p in load_presets() if p["id"] == "legal"), None)
            if legal_p:
                cfg["preset_id"] = "legal"
                cfg["entity_types"] = list(legal_p["types"])
        if cfg.get("replacement_mode") in ("smart", None, ""):
            cfg["replacement_mode"] = "blackbox"
        cfg["legal_default_migrated"] = True
    if not cfg.get("direct_default_migrated"):
        cfg["workflow_mode"] = "direct"
        cfg["direct_default_migrated"] = True
    if not cfg.get("ocr_force_default_migrated"):
        cfg["ocr_enabled"] = True
        cfg["redact_seals"] = True
        cfg["use_rules"] = True
        cfg["ocr_force_default_migrated"] = True
    if not cfg.get("seal_speed_migrated"):
        cfg["red_ink_suppress"] = False
        cfg["seal_speed_migrated"] = True
    if not cfg.get("keep_all_names_migrated"):
        cfg["keep_all_names"] = True
        cfg["keep_all_names_migrated"] = True


SENSITIVE_SETTINGS_KEYS = ("ai_api_key",)


class SettingsStore:
    def __init__(self, path: Path | None = None):
        self.config_dir = (path or portable_root() / "config")
        self.config_dir.mkdir(parents=True, exist_ok=True)
        self.file = self.config_dir / "settings.json"
        self.dict = self.load()

    def load(self) -> dict:
        cfg = default_config()
        saved = None
        if self.file.exists():
            try:
                data = json.loads(self.file.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    saved = data
            except Exception:
                pass
        if saved is not None:
            for k in SENSITIVE_SETTINGS_KEYS:
                saved.pop(k, None)
            _migrate_saved_config(saved)
            cfg.update(saved)
        _migrate_old_ai_settings(cfg)
        if cfg.get("ai_verified_sig") != ai_config_signature(cfg):
            cfg["ai_verified"] = False
        return cfg

    def save(self, data: dict | None = None) -> None:
        if data is not None:
            self.dict = data
        clean = {k: v for k, v in self.dict.items() if k not in SENSITIVE_SETTINGS_KEYS}
        if clean.get("ai_verified") and clean.get("ai_verified_sig") != ai_config_signature(clean):
            clean["ai_verified"] = False
            self.dict["ai_verified"] = False
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.file)
