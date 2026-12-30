from __future__ import annotations

import re

import regex as safe_regex

from .ai_client import AIClient, load_api_key
from .has_client import HaSClient
from .patterns import (
    NAME_KEEP_TYPES,
    NAME_STOPWORDS,
    ORG_PROTECTED_TYPES,
    find_kept_party_orgs,
    find_lawyer_names,
    filter_protected_person_matches,
    run_builtin_rules,
)
from .replacer import MatchItem, select_non_overlapping
from .cancel import RedactCancelled
from .schemas import load_entity_types


SEMANTIC_FOCUS_TYPES = {
    "PERSON", "INSTITUTION_NAME", "ORG", "COMPANY_NAME", "WORK_UNIT", "GOVERNMENT_AGENCY",
    "ADDRESS", "BANK_NAME", "MED_DEPARTMENT", "DEPARTMENT_NAME", "PROJECT_NAME",
    "LEGAL_CLAIM", "CRIMINAL_RECORD", "MED_DIAGNOSIS", "HEALTH_INFO",
}


class Detector:
    def __init__(self, settings: dict):
        self.settings = settings
        self.entity_types: set[str] = set(settings.get("entity_types") or [])
        self.mode: str = settings.get("replacement_mode", "smart")
        self.custom_template: str = settings.get("custom_template", "【{label}】")
        self.tag_overrides: dict = settings.get("tag_template_overrides", {}) or {}
        self.use_rules: bool = settings.get("use_rules", True)
        self.keep_all_names: bool = bool(settings.get("keep_all_names", True))
        self.use_has: bool = settings.get("use_has", False)
        self.has_base_url: str = settings.get("has_base_url", "http://127.0.0.1:8080/v1")
        self.has_model: str = settings.get("has_model", "HaS_Text")
        self.use_ai: bool = bool(settings.get("use_ai_text", False))
        self.ai_base_url: str = settings.get("ai_base_url", "")
        self.ai_model: str = settings.get("ai_model", "")
        self.ai_vision_model: str = settings.get("ai_vision_model", "") or self.ai_model
        self.ai_timeout: int = int(settings.get("ai_timeout", 60) or 60)
        self.ai_max_retries: int = int(settings.get("ai_max_retries", 3) or 3)
        self.ai_use_proxy: bool = bool(settings.get("ai_use_proxy", False))
        self.ai_chunk_chars: int = int(settings.get("ai_chunk_chars", 3000) or 3000)
        # 优先用内存中已传入的 api_key，否则从 Windows 凭据管理器读取
        self.ai_api_key: str = settings.get("ai_api_key") or load_api_key(settings.get("ai_provider", "custom"))

        self.custom_words: list[str] = [w.strip() for w in settings.get("custom_words", []) if w and w.strip()]
        self.custom_replacements: dict[str, str] = settings.get("custom_replacements", {}) or {}
        self.custom_entities: list[dict] = [c for c in (settings.get("custom_entities") or []) if c.get("enabled", True) and (c.get("name") or "").strip()]
        self.custom_regexes: list[dict] = settings.get("custom_regexes", []) or []
        self.regex_timeout: float = float(settings.get("regex_timeout", 1.0) or 1.0)

        self.cancel_event = settings.get("_cancel_event")
        self._has_client: HaSClient | None = None
        self._ai_client: AIClient | None = None
        self.errors: list[str] = []
        self.regex_timeouts: int = 0
        self._reported_tags: set[str] = set()

    def record_error_once(self, tag: str, msg: str) -> None:
        if tag not in self._reported_tags:
            self._reported_tags.add(tag)
            self.errors.append(msg)

    def make_context(self):
        from .replacer import RedactionContext
        return RedactionContext(mode=self.mode, custom_template=self.custom_template, tag_overrides=self.tag_overrides)

    @property
    def has_client(self) -> HaSClient:
        if self._has_client is None or self._has_client.base_url != self.has_base_url.rstrip("/"):
            self._has_client = HaSClient(self.has_base_url, self.has_model)
        return self._has_client

    def get_ai_client(self) -> AIClient:
        if self._ai_client is None:
            self._ai_client = AIClient(
                base_url=self.ai_base_url,
                api_key=self.ai_api_key,
                model=self.ai_model,
                timeout=self.ai_timeout,
                max_retries=self.ai_max_retries,
                use_proxy=self.ai_use_proxy,
                shared_state=self.settings.get("_ai_breaker_state"),
                cancel_event=self.cancel_event,
            )
        return self._ai_client

    def type_defs(self) -> list[dict]:
        et = load_entity_types()
        defs = []
        for tid in sorted(self.entity_types):
            cfg = et.get(tid)
            if cfg:
                defs.append({"id": tid, "name": cfg.get("name", tid), "description": cfg.get("description", "")})
        for c in self.custom_entities:
            name = c["name"].strip()
            defs.append({"id": f"CUSTOM_SEM:{name}", "name": name, "description": c.get("description", "")})
        return defs

    def resolve_ai_type(self, raw_type: str) -> str | None:
        raw = (raw_type or "").strip()
        if not raw:
            return None
        low = raw.lower()
        if raw in self.entity_types:
            return raw
        for d in self.type_defs():
            if raw == d["id"] or raw == d["name"] or low == d["id"].lower():
                return d["id"]
        # 若模型返回了 CUSTOM_SEM:xxx 前缀剥掉的情况
        if low.startswith("custom_sem:"):
            cand = raw.split(":", 1)[1].strip()
            for c in self.custom_entities:
                if c["name"].strip() == cand:
                    return f"CUSTOM_SEM:{cand}"
        return None

    def ai_type_defs(self) -> list[dict]:
        """AI 聚焦语义类标签（人名/机构/地址/自定义标签）；开启全部名字保留时自动剔除姓名与机构类标签。"""
        defs = self.type_defs()
        if self.keep_all_names:
            defs = [d for d in defs if d["id"] not in NAME_KEEP_TYPES]
        if not self.settings.get("ai_focus_semantic", True):
            return defs
        return [d for d in defs if d["id"].startswith("CUSTOM_SEM:") or d["id"] in SEMANTIC_FOCUS_TYPES]

    def filter_keep_all_names(self, matches: list[MatchItem]) -> list[MatchItem]:
        if not self.keep_all_names:
            return matches
        return [
            m for m in matches
            if not (m.type_id in NAME_KEEP_TYPES and m.source not in ("custom_word", "custom_regex"))
        ]

    def batch_ner_templates(self, texts: list[str], log_cb=None) -> list[MatchItem]:
        """跨段落/跨页合并后批量调用 AI，返回去重的实体模板（坐标由本地逐处精确查找）。"""
        defs = self.ai_type_defs()
        if not defs or not self.ai_base_url.strip() or not self.settings.get("use_ai_text"):
            return []
        from concurrent.futures import ThreadPoolExecutor

        uniq_texts = list(dict.fromkeys(t.strip() for t in texts if t and len(t.strip()) >= 2))
        chunks: list[str] = []
        cur: list[str] = []
        cur_len = 0
        for t in uniq_texts:
            if len(t) > self.ai_chunk_chars:
                if cur:
                    chunks.append("\n".join(cur))
                    cur, cur_len = [], 0
                for _, seg in self._chunk_text(t, self.ai_chunk_chars, overlap=0):
                    chunks.append(seg)
            elif cur and cur_len + len(t) + 1 > self.ai_chunk_chars:
                chunks.append("\n".join(cur))
                cur, cur_len = [t], len(t)
            else:
                cur.append(t)
                cur_len += len(t) + 1
        if cur:
            chunks.append("\n".join(cur))
        if not chunks:
            return []

        breaker = self.settings.get("_ai_breaker_state")
        if log_cb:
            log_cb(f"AI 极速批量识别：{len(uniq_texts)} 段去重文本合并为 {len(chunks)} 个批次调用 {self.ai_model}（非逐段/逐页调用）", "INFO")

        def _run_chunk(chunk_text: str) -> list[dict]:
            if self.cancel_event is not None and self.cancel_event.is_set():
                raise RedactCancelled("用户取消 AI 识别")
            if breaker and breaker.get("tripped"):
                return []
            try:
                client = AIClient(
                    base_url=self.ai_base_url, api_key=self.ai_api_key, model=self.ai_model,
                    timeout=self.ai_timeout, max_retries=self.ai_max_retries, use_proxy=self.ai_use_proxy,
                    shared_state=breaker, cancel_event=self.cancel_event,
                )
                return client.ner(chunk_text, defs, model=self.ai_model, legal_domain=self.settings.get("ai_domain_legal", True))
            except RedactCancelled:
                raise
            except Exception as exc:
                self.record_error_once("ai_batch_err", f"AI 批次识别请求异常（已回退本地结果）：{str(exc)[:140]}")
                return []

        all_raw: list[dict] = []
        pool = ThreadPoolExecutor(max_workers=min(2, len(chunks)))
        try:
            futs = [pool.submit(_run_chunk, ch) for ch in chunks]
            for fut in futs:
                if self.cancel_event is not None and self.cancel_event.is_set():
                    for f in futs:
                        f.cancel()
                    raise RedactCancelled("用户取消 AI 批次识别")
                try:
                    all_raw.extend(fut.result(timeout=60))
                except RedactCancelled:
                    raise
                except Exception:
                    continue
        finally:
            # 取消或结束时绝不等待未完成的后台 HTTP 请求
            pool.shutdown(wait=False, cancel_futures=True)

        protected_names: set[str] = set()
        protected_orgs: set[str] = set()
        for t in texts:
            protected_names.update(find_lawyer_names(t))
            protected_orgs.update(find_kept_party_orgs(t))

        uniq_templates: dict[tuple[str, str], MatchItem] = {}
        for it in all_raw:
            tid = self.resolve_ai_type(it["type"])
            val = (it.get("text") or "").strip()
            if not tid or not val:
                continue
            if self.keep_all_names and tid in NAME_KEEP_TYPES:
                continue
            if tid == "PERSON" and val in protected_names:
                continue
            if tid in ORG_PROTECTED_TYPES and val in protected_orgs:
                continue
            key = (tid, val)
            if key not in uniq_templates:
                uniq_templates[key] = MatchItem(0, len(val), tid, val, "ai", group_key=it.get("coref"))
        if breaker and breaker.get("tripped") and log_cb:
            log_cb(f"AI 接口异常已熔断，剩余内容由本地规则完成（{str(breaker.get('reason'))[:100]}）", "WARN")
        return list(uniq_templates.values())

    def detect_ai_only(self, text: str) -> list[MatchItem]:
        defs = self.ai_type_defs()
        if not defs or not self.ai_base_url.strip():
            return []
        client = self.get_ai_client()
        matches: list[MatchItem] = []
        for seg_start, seg_text in self._chunk_text(text, self.ai_chunk_chars, overlap=60):
            if self.cancel_event is not None and self.cancel_event.is_set():
                raise RedactCancelled('用户取消 AI 识别')
            items = client.ner(seg_text, defs, legal_domain=self.settings.get("ai_domain_legal", True))
            for it in items:
                type_id = self.resolve_ai_type(it["type"])
                if not type_id:
                    continue
                val = it["text"]
                cg = it.get("coref")
                if cg and type_id.startswith("CUSTOM_SEM"):
                    pass
                for m in re.finditer(re.escape(val), seg_text):
                    matches.append(MatchItem(seg_start + m.start(), seg_start + m.end(), type_id, val, "ai", group_key=cg or None))
        return matches

    def detect(
        self,
        text: str,
        use_has: bool | None = None,
        use_ai: bool | None = None,
        use_rules: bool | None = None,
    ) -> list[MatchItem]:
        if not text:
            return []
        matches: list[MatchItem] = []

        # 1. 自定义精确替换表（词 A -> 指定替换 B），最高优先级
        replace_pairs: set[tuple[str, str]] = set()
        for src_w, dst_w in self.custom_replacements.items():
            if src_w and src_w.strip():
                for m in re.finditer(re.escape(src_w.strip()), text):
                    matches.append(MatchItem(m.start(), m.end(), "CUSTOM_WORD", text[m.start():m.end()], "custom_word", fixed_rep=str(dst_w)))
                    replace_pairs.add((src_w.strip(), "1"))

        # 2. 自定义敏感词（不重复添加已被上面覆盖的纯位置）
        for word in self.custom_words:
            flags = re.IGNORECASE if self.settings.get("custom_word_ignore_case", True) else 0
            for m in re.finditer(re.escape(word), text, flags=flags):
                matches.append(MatchItem(m.start(), m.end(), "CUSTOM_WORD", text[m.start():m.end()], "custom_word"))

        # 3. 自定义正则（带超时保护，防止 ReDoS 卡死）
        for item in self.custom_regexes:
            if not item.get("enabled", True):
                continue
            pat = (item.get("pattern") or "").strip()
            label = (item.get("label") or "自定义").strip() or "自定义"
            if not pat:
                continue
            try:
                compiled = safe_regex.compile(pat)
                try:
                    iterator = compiled.finditer(text, timeout=self.regex_timeout)
                    for m in iterator:
                        if m.lastindex and m.group(1) is not None:
                            s, e = m.start(1), m.end(1)
                        else:
                            s, e = m.span()
                        if e > s:
                            matches.append(MatchItem(s, e, f"CUSTOM:{label}", text[s:e], "custom_regex"))
                except Exception as inner_exc:
                    if "Timeout" in type(inner_exc).__name__ or "timeout" in str(inner_exc).lower():
                        self.regex_timeouts += 1
                        self.errors.append(f"自定义正则「{label}」匹配超时，已自动跳过该规则保护系统")
            except Exception as exc:
                self.errors.append(f"自定义正则「{label}」编译失败：{exc}")

        # 4. 内置规则
        do_rules = self.use_rules if use_rules is None else use_rules
        if do_rules:
            matches.extend(run_builtin_rules(text, self.entity_types))

        # 5. HaS 语义 NER
        do_has = self.use_has if use_has is None else use_has
        if do_has and (self.entity_types or self.custom_entities):
            built_in = sorted(self.entity_types)
            sem_names = [c["name"].strip() for c in self.custom_entities]
            has_targets = built_in + sem_names
            extra_guidance = [
                {"type": c["name"].strip(), "label": c["name"].strip(), "description": c.get("description", "")}
                for c in self.custom_entities
            ]
            batch_size = 24
            for i in range(0, len(has_targets), batch_size):
                chunk = has_targets[i:i + batch_size]
                for seg_start, seg_text in self._chunk_text(text, 2200):
                    try:
                        result = self.has_client.ner(seg_text, chunk, extra_guidance=extra_guidance)
                    except Exception as exc:
                        self.errors.append(f"HaS NER 请求失败：{exc}")
                        continue
                    for t_key, values in result.items():
                        mapped_tid = t_key if t_key in self.entity_types else (f"CUSTOM_SEM:{t_key}" if t_key in sem_names else t_key)
                        for val in values:
                            val = val.strip()
                            if not val:
                                continue
                            for m in re.finditer(re.escape(val), seg_text):
                                matches.append(MatchItem(seg_start + m.start(), seg_start + m.end(), mapped_tid, val, "has"))

        # 6. AI 通用大模型 NER
        do_ai = self.use_ai if use_ai is None else use_ai
        if do_ai:
            breaker = self.settings.get("_ai_breaker_state") or {}
            if breaker.get("tripped"):
                self.record_error_once("ai_tripped", f"AI 接口不可用，已自动切换本地规则继续处理（{breaker.get('reason', '')[:120]}）")
            else:
                try:
                    matches.extend(self.detect_ai_only(text))
                except Exception as exc:
                    if breaker.get("tripped"):
                        self.record_error_once("ai_tripped", f"AI 接口连续失败已熔断，剩余内容使用本地规则完成（{str(exc)[:120]}）")
                    else:
                        self.record_error_once("ai_err", f"AI NER 请求失败（已回退本地规则结果）：{str(exc)[:160]}")

        # 7. 人名指代补全：上下文已确认的人名在全文其余位置一并识别
        if do_rules and "PERSON" in self.entity_types:
            known_names = {m.text for m in matches if m.type_id == "PERSON" and m.source == "context" and 2 <= len(m.text) <= 4}
            if known_names:
                existing_person = {(m.start, m.end) for m in matches if m.type_id == "PERSON"}
                for name in sorted(known_names):
                    if name in NAME_STOPWORDS:
                        continue
                    for m in re.finditer(re.escape(name), text):
                        if (m.start(), m.end()) not in existing_person:
                            matches.append(MatchItem(m.start(), m.end(), "PERSON", name, "context"))

        matches = self.filter_keep_all_names(matches)
        matches = filter_protected_person_matches(matches, find_lawyer_names(text), find_kept_party_orgs(text))
        return select_non_overlapping(matches)

    @staticmethod
    def _chunk_text(text: str, max_chars: int, overlap: int = 0):
        if len(text) <= max_chars:
            yield 0, text
            return
        start = 0
        n = len(text)
        while start < n:
            end = min(n, start + max_chars)
            if end < n:
                nl = max(text.rfind("\n", start + max_chars // 2, end), text.rfind("。", start + max_chars // 2, end))
                if nl > start:
                    end = nl + 1
            yield start, text[start:end]
            if end >= n:
                break
            start = max(start + 1, end - overlap)
