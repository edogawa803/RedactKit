from __future__ import annotations

from dataclasses import dataclass

from .schemas import tag_template, type_label

CHINESE_NUMS = ["零", "一", "二", "三", "四", "五", "六", "七", "八", "九", "十"]

MODES = {
    "blackbox": "黑框覆盖（黑色遮挡条 / ███ 黑块）",
    "smart": "标签编号 [姓名一]",
    "mask": "部分掩码 张* / 138****5678",
    "structured": "结构化标签 <姓名[001]>",
    "custom": "自定义模板",
}


@dataclass
class MatchItem:
    start: int
    end: int
    type_id: str
    text: str
    source: str = "rule"
    group_key: str | None = None
    fixed_rep: str | None = None


class RedactionContext:
    """同一实体（或同一 coref 指代组）在整个文件内映射为同一替换值。"""

    def __init__(self, mode: str = "smart", custom_template: str = "【{label}】", tag_overrides: dict | None = None):
        self.mode = mode
        self.custom_template = custom_template or "【{label}】"
        self.tag_overrides = tag_overrides or {}
        self.entity_map: dict[str, str] = {}
        self.type_counters: dict[str, int] = {}

    def _next_index(self, type_id: str) -> int:
        self.type_counters[type_id] = self.type_counters.get(type_id, 0) + 1
        return self.type_counters[type_id]

    def get_replacement(self, type_id: str, text: str, group_key: str | None = None) -> str:
        if group_key:
            key = f"{type_id}\x00g:{group_key}"
        else:
            key = f"{type_id}\x00{text}"
        if key in self.entity_map:
            return self.entity_map[key]

        if self.mode == "blackbox":
            # 文本中的“黑色涂抹条”：用全宽实心黑方块模拟黑框覆盖
            replacement = "█" * min(max(len(text), 2), 28)
        elif self.mode == "mask":
            replacement = self._mask(type_id, text)
        elif self.mode == "structured":
            idx = self._next_index(type_id)
            tpl = self.tag_overrides.get(type_id) or tag_template(type_id)
            replacement = tpl.replace("{index}", f"{idx:03d}").replace("{label}", type_label(type_id))
        elif self.mode == "custom":
            idx = self._next_index(type_id)
            replacement = (
                self.custom_template
                .replace("{label}", type_label(type_id))
                .replace("{index}", str(idx))
            )
        else:
            idx = self._next_index(type_id)
            num = CHINESE_NUMS[idx] if idx <= 10 else str(idx)
            replacement = f"[{type_label(type_id)}{num}]"

        self.entity_map[key] = replacement
        return replacement

    @staticmethod
    def _mask(type_id: str, text: str) -> str:
        length = len(text)
        if type_id == "PERSON":
            return text[0] + "*" * (length - 1) if length >= 2 else "*"
        if type_id == "PHONE":
            return text[:3] + "****" + text[-4:] if length >= 11 else "*" * length
        if type_id == "ID_CARD":
            return text[:6] + "********" + text[-4:] if length >= 18 else "*" * length
        if type_id == "BANK_CARD":
            return "*" * (length - 4) + text[-4:] if length >= 16 else "*" * length
        return "*" * max(length, 1)

    def apply_to_text(self, text: str, matches: list[MatchItem]) -> tuple[str, int]:
        non_overlap = select_non_overlapping(matches)
        reps = [
            m.fixed_rep if m.fixed_rep is not None else self.get_replacement(m.type_id, m.text, m.group_key)
            for m in non_overlap
        ]
        for m, rep in zip(reversed(non_overlap), reversed(reps)):
            text = text[:m.start] + rep + text[m.end:]
        return text, len(non_overlap)


def select_non_overlapping(matches: list[MatchItem]) -> list[MatchItem]:
    """优先保留更长、更具体的匹配，去除区间重叠。"""
    priority = {"custom_word": 0, "custom_regex": 1, "context": 2, "rule": 3, "ai": 3, "has": 4}
    ordered = sorted(
        matches,
        key=lambda m: (-(m.end - m.start), priority.get(m.source, 5), m.start),
    )
    accepted: list[MatchItem] = []
    for cand in ordered:
        if cand.start >= cand.end:
            continue
        if any(cand.start < a.end and a.start < cand.end for a in accepted):
            continue
        accepted.append(cand)
    return sorted(accepted, key=lambda m: m.start)
