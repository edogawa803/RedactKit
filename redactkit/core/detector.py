from __future__ import annotations

import re

from .has_client import HaSClient
from .patterns import run_builtin_rules
from .replacer import MatchItem, select_non_overlapping


class Detector:
    def __init__(self, settings: dict):
        self.settings = settings
        self.entity_types: set[str] = set(settings.get("entity_types") or [])
        self.mode: str = settings.get("replacement_mode", "smart")
        self.custom_template: str = settings.get("custom_template", "【{label}】")
        self.use_rules: bool = settings.get("use_rules", True)
        self.use_has: bool = settings.get("use_has", False)
        self.has_base_url: str = settings.get("has_base_url", "http://127.0.0.1:8080/v1")
        self.has_model: str = settings.get("has_model", "HaS_Text")
        self.custom_words: list[str] = [w.strip() for w in settings.get("custom_words", []) if w and w.strip()]
        self.custom_regexes: list[dict] = settings.get("custom_regexes", []) or []
        self._has_client: HaSClient | None = None

    @property
    def has_client(self) -> HaSClient:
        if self._has_client is None or self._has_client.base_url != self.has_base_url.rstrip("/"):
            self._has_client = HaSClient(self.has_base_url, self.has_model)
        return self._has_client

    def detect(self, text: str, use_has: bool | None = None) -> list[MatchItem]:
        if not text:
            return []
        matches: list[MatchItem] = []

        # 1. 自定义敏感词（字面精确匹配，支持忽略大小写）
        for word in self.custom_words:
            flags = re.IGNORECASE if self.settings.get("custom_word_ignore_case", True) else 0
            for m in re.finditer(re.escape(word), text, flags=flags):
                matches.append(MatchItem(m.start(), m.end(), "CUSTOM_WORD", text[m.start():m.end()], "custom_word"))

        # 2. 自定义正则（捕获组 1 作为脱敏范围，无捕获组则整体脱敏）
        for item in self.custom_regexes:
            if not item.get("enabled", True):
                continue
            pat = (item.get("pattern") or "").strip()
            label = (item.get("label") or "自定义").strip() or "自定义"
            if not pat:
                continue
            try:
                compiled = re.compile(pat)
            except re.error:
                continue
            for m in compiled.finditer(text):
                if m.lastindex and m.group(1) is not None:
                    s, e = m.start(1), m.end(1)
                else:
                    s, e = m.span()
                if e > s:
                    matches.append(MatchItem(s, e, f"CUSTOM:{label}", text[s:e], "custom_regex"))

        # 3. 内置规则
        if self.use_rules:
            matches.extend(run_builtin_rules(text, self.entity_types))

        # 4. HaS 语义 NER（可选）
        do_has = self.use_has if use_has is None else use_has
        if do_has and self.entity_types:
            has_targets = sorted(self.entity_types)
            # 分批，避免单次 prompt 类型过多导致输出截断（与上游 pre-batching 思路一致）
            batch_size = 24
            for i in range(0, len(has_targets), batch_size):
                chunk = has_targets[i:i + batch_size]
                # 长文本切块，保持上下文窗口安全
                for seg_start, seg_text in self._chunk_text(text, 2200):
                    result = self.has_client.ner(seg_text, chunk)
                    for type_id, values in result.items():
                        for val in values:
                            val = val.strip()
                            if not val:
                                continue
                            for m in re.finditer(re.escape(val), seg_text):
                                matches.append(MatchItem(seg_start + m.start(), seg_start + m.end(), type_id, val, "has"))

        # 5. 人名指代补全：上下文已确认的人名（如“原告：张伟”），在全文其余位置一并识别
        if self.use_rules and "PERSON" in self.entity_types:
            known_names = {m.text for m in matches if m.type_id == "PERSON" and m.source == "context" and 2 <= len(m.text) <= 4}
            if known_names:
                from .patterns import NAME_STOPWORDS
                existing_person = {(m.start, m.end) for m in matches if m.type_id == "PERSON"}
                for name in sorted(known_names):
                    if name in NAME_STOPWORDS:
                        continue
                    for m in re.finditer(re.escape(name), text):
                        if (m.start(), m.end()) not in existing_person:
                            matches.append(MatchItem(m.start(), m.end(), "PERSON", name, "context"))

        return select_non_overlapping(matches)

    @staticmethod
    def _chunk_text(text: str, max_chars: int):
        if len(text) <= max_chars:
            yield 0, text
            return
        start = 0
        n = len(text)
        while start < n:
            end = min(n, start + max_chars)
            if end < n:
                # 优先在段落或句号后切分
                nl = max(text.rfind("\n", start + max_chars // 2, end), text.rfind("。", start + max_chars // 2, end))
                if nl > start:
                    end = nl + 1
            yield start, text[start:end]
            start = end
