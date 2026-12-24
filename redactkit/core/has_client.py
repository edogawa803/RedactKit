from __future__ import annotations

import json
import re

import requests

from .schemas import load_entity_types

# 与上游 DataInfra-RedactionEverything has_client.py 完全一致的 HaS Text 提示词模板
PROMPT_TEMPLATE = """Recognize the following entity types in the text.
Specified types:{types_str}
{guidance_block}
Return strict JSON only. Include only entity types that have matches in the text.
Never output empty arrays. Do not return requested types with no matches. Do not explain.
If nothing matches, return {{}}.
<text>{text}</text>"""


def parse_ner_json(raw: str) -> dict[str, list[str]]:
    if not raw:
        return {}
    text = raw.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE | re.MULTILINE).strip()
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return {str(k): [str(x) for x in v] for k, v in obj.items() if isinstance(v, list) and v}
    except json.JSONDecodeError:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        chunk = text[start:end + 1]
        try:
            obj = json.loads(chunk)
            if isinstance(obj, dict):
                return {str(k): [str(x) for x in v] for k, v in obj.items() if isinstance(v, list) and v}
        except json.JSONDecodeError:
            last_close = chunk.rfind('"]')
            if last_close == -1:
                last_close = chunk.rfind('"}')
            if last_close != -1:
                prefix = chunk[:last_close + 2]
                repaired = prefix + "]" * max(0, prefix.count("[") - prefix.count("]")) + "}" * max(0, prefix.count("{") - prefix.count("}"))
                try:
                    obj = json.loads(repaired)
                    if isinstance(obj, dict):
                        return {str(k): [str(x) for x in v] for k, v in obj.items() if isinstance(v, list) and v}
                except Exception:
                    return {}
    return {}


class HaSClient:
    """对接 RedactionEverything 的 HaS Text vLLM 服务（OpenAI 兼容接口）。"""

    def __init__(self, base_url: str = "http://127.0.0.1:8080/v1", model: str = "HaS_Text", timeout: int = 60):
        self.base_url = (base_url or "http://127.0.0.1:8080/v1").rstrip("/")
        if self.base_url.endswith("/chat/completions"):
            self.base_url = self.base_url[: -len("/chat/completions")]
        self.model = model or "HaS_Text"
        self.timeout = timeout
        self.session = requests.Session()
        self.session.trust_env = False  # 本地内网请求不走系统代理

    def health(self) -> tuple[bool, str]:
        url = self.base_url
        root = url[:-3] if url.endswith("/v1") else url
        candidates = [f"{url}/models", f"{root}/health", f"{root}/healthz"]
        for u in candidates:
            try:
                r = self.session.get(u, timeout=5)
                if r.status_code < 500:
                    return True, f"服务可达 ({u}, HTTP {r.status_code})"
            except requests.RequestException as exc:
                last_err = str(exc)
                continue
        return False, f"无法连接 {self.base_url}：{locals().get('last_err', '连接超时或拒绝')}"

    def resolve_model(self) -> str:
        try:
            r = self.session.get(f"{self.base_url}/models", timeout=8)
            if r.ok:
                data = r.json().get("data") or []
                if data and data[0].get("id"):
                    return str(data[0]["id"])
        except Exception:
            pass
        return self.model

    def ner(self, text: str, entity_types: list[str], guidance: bool = True, extra_guidance: list[dict] | None = None) -> dict[str, list[str]]:
        if not text.strip() or not entity_types:
            return {}
        types_str = json.dumps(entity_types, ensure_ascii=False, separators=(",", ":"))
        et = load_entity_types()
        type_guidance = []
        for t in entity_types[:24]:
            cfg = et.get(t)
            if cfg and cfg.get("description"):
                type_guidance.append({"type": t, "label": cfg.get("name", t), "description": cfg["description"]})
        for g in (extra_guidance or []):
            if g.get("type") in entity_types:
                type_guidance.append(g)
        guidance_text = json.dumps(type_guidance, ensure_ascii=False, separators=(",", ":")) if guidance and type_guidance else ""
        guidance_block = f"\nType guidance:{guidance_text}" if guidance_text else ""
        prompt = PROMPT_TEMPLATE.format(types_str=types_str, guidance_block=guidance_block, text=text)

        max_tokens = min(2048, max(256, len(entity_types) * 80 + len(text) // 3))
        model = self.model if self.model != "HaS_Text" else self.resolve_model()
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.0,
            "max_tokens": max_tokens,
        }
        r = self.session.post(f"{self.base_url}/chat/completions", json=payload, timeout=self.timeout)
        r.raise_for_status()
        content = r.json()["choices"][0]["message"]["content"]
        result = parse_ner_json(content)
        # 只保留请求的桶，过滤空数组
        allowed = set(entity_types)
        return {k: [v for v in vals if v and v.strip()] for k, vals in result.items() if k in allowed and isinstance(vals, list) and vals}
