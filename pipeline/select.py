from __future__ import annotations

from pathlib import Path
from typing import Protocol

from pipeline.models import Item, SectionConfig, SelectedItem

FUNDING_KEYS = ("company", "field", "round", "amount", "investors", "what_they_do")


class LLMProtocol(Protocol):
    def chat_json(self, system: str, user: str) -> dict: ...


def load_prompts(section_id: str, prompts_dir: Path) -> str:
    common = (Path(prompts_dir) / "select_common.md").read_text(encoding="utf-8")
    specific_path = Path(prompts_dir) / f"select_{section_id}.md"
    specific = specific_path.read_text(encoding="utf-8") if specific_path.exists() else ""
    return common + "\n" + specific


def build_select_prompt(section: SectionConfig, items: list[Item],
                        recent: list[dict]) -> tuple[str, str]:
    lines = [f"板块：{section.display_name}；配额：{section.quota_min}-{section.quota_max} 条", ""]
    lines.append("候选列表：")
    for i, it in enumerate(items):
        text = (it.content or it.snippet or "").replace("\n", " ")[:400]
        lines.append(f"[{i}] {it.title} | {it.source} | {it.published.isoformat()} | {text}")
    if recent:
        lines.append("")
        lines.append("已报道事件（除非有实质新进展，否则不要重复选）：")
        for r in recent[-60:]:
            lines.append(f"- {r.get('event_key', '')}：{r.get('headline', '')}")
    return "", "\n".join(lines)


def _as_int(v, default: int = 999) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def validate_selected(section_id: str, raw: dict, items: list[Item],
                      quota_max: int, quota_min: int = 0) -> list[SelectedItem]:
    out: list[SelectedItem] = []
    seen_idx: set[int] = set()
    seen_keys: set[str] = set()
    for entry in raw.get("items", []) if isinstance(raw, dict) else []:
        if not isinstance(entry, dict):
            continue
        idx = _as_int(entry.get("idx"), -1)
        if idx < 0 or idx >= len(items) or idx in seen_idx:
            continue
        cand = items[idx]
        headline = str(entry.get("headline") or "").strip()
        facts = str(entry.get("facts") or "").strip()
        event_key = str(entry.get("event_key") or headline).strip()
        if not headline or not facts or not event_key:
            continue
        if event_key in seen_keys:
            continue
        extra: dict = {"excerpt": (cand.content or cand.snippet or "")[:600]}
        if section_id == "funding":
            raw_f = entry.get("funding") if isinstance(entry.get("funding"), dict) else {}
            extra.update({k: (raw_f.get(k) if raw_f.get(k) not in ("", "null", "未知", "未披露") else None)
                          for k in FUNDING_KEYS})
            if not extra.get("company"):
                continue
        source_name = str(entry.get("source_name") or cand.source).strip() or cand.source
        event_date = entry.get("event_date")
        if event_date in ("", "null", "未知"):
            event_date = None
        seen_idx.add(idx)
        seen_keys.add(event_key)
        out.append(SelectedItem(
            section=section_id,
            rank=_as_int(entry.get("rank")),
            headline=headline,
            facts=facts,
            source_name=source_name,
            url=cand.url,
            event_key=event_key,
            event_date=str(event_date) if event_date else None,
            is_followup=bool(entry.get("is_followup", False)),
            extra=extra,
        ))
    # Keep LLM order as importance order (rank defaults to 999); stable sort.
    out.sort(key=lambda x: x.rank)
    for i, item in enumerate(out):
        item.rank = i + 1
    return out[:quota_max]


def select_items(section: SectionConfig, items: list[Item], recent: list[dict],
                 llm: LLMProtocol, prompts_dir: Path) -> list[SelectedItem]:
    if not items:
        return []
    system, user = build_select_prompt(section, items, recent)
    system = (load_prompts(section.id, prompts_dir) + "\n" + system).strip()
    raw = llm.chat_json(system, user)
    return validate_selected(section.id, raw, items, section.quota_max, section.quota_min)
