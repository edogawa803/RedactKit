from __future__ import annotations

import json
import sys
from functools import lru_cache
from pathlib import Path


def resource_path(rel: str) -> Path:
    if getattr(sys, "_MEIPASS", None):
        return Path(sys._MEIPASS) / "redactkit" / rel
    return Path(__file__).resolve().parents[1] / rel


def icon_path() -> Path:
    if getattr(sys, "_MEIPASS", None):
        return Path(sys._MEIPASS) / "assets" / "icon.png"
    return Path(__file__).resolve().parents[2] / "assets" / "icon.png"


def model_path(filename: str) -> Path:
    if getattr(sys, "_MEIPASS", None):
        return Path(sys._MEIPASS) / "redactkit" / "data" / "models" / filename
    return Path(__file__).resolve().parents[1] / "data" / "models" / filename


def is_local_or_private_url(url: str) -> bool:
    import ipaddress
    from urllib.parse import urlparse

    host = (urlparse(url or "").hostname or "").strip().lower()
    if not host:
        return False
    if host in ("localhost", "0.0.0.0", "::1") or host.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_private or ip.is_loopback or ip.is_link_local
    except ValueError:
        return False


@lru_cache(maxsize=1)
def load_entity_types() -> dict[str, dict]:
    path = resource_path("data/entity_types.json")
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_presets() -> list[dict]:
    path = resource_path("data/presets.json")
    presets = json.loads(path.read_text(encoding="utf-8"))
    known = load_entity_types()
    for p in presets:
        p["types"] = [t for t in p["types"] if t in known]
    return presets


def type_label(type_id: str) -> str:
    if type_id == "CUSTOM_WORD":
        return "敏感词"
    if type_id == "SEAL_VISUAL":
        return "印章区域"
    if type_id.startswith("CUSTOM:"):
        return type_id.split(":", 1)[1] or "自定义"
    if type_id.startswith("CUSTOM_SEM:"):
        return type_id.split(":", 1)[1] or "自定义语义"
    if type_id.startswith("VISUAL:"):
        return type_id.split(":", 1)[1] or "视觉区域"
    return load_entity_types().get(type_id, {}).get("name", type_id)


def tag_template(type_id: str) -> str:
    if type_id.startswith("CUSTOM") or type_id.startswith("VISUAL:"):
        return f"<{type_label(type_id)}[{{index}}]>"
    et = load_entity_types().get(type_id, {})
    return et.get("tag_template") or f"<{type_label(type_id)}[{{index}}]>"


CATEGORIES = [
    "基础身份", "联系方式", "账户财务", "机构组织",
    "法律合同", "医疗健康", "设备与凭证", "时间与属性", "其他",
]
