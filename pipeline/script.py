from __future__ import annotations

import logging
import re
from pathlib import Path

from pipeline.models import AppConfig, EpisodeScript, SelectedItem, Segment
from pipeline.select import LLMProtocol

log = logging.getLogger(__name__)

SECTION_ORDER = ["ai_tech", "funding", "macro", "cn_finance"]
_URL_RE = re.compile(r"https?://\S+|www\.\S+")
_MD_RE = re.compile(r"[*_`#>~|]+")
_EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF️‍]"
)
_BRACKET_RE = re.compile(r"[\[\]【】]")
_PAREN_RE = re.compile(r"[（）()]")
_WS_RE = re.compile(r"\s+")
_LINK_RE = re.compile(r"https?://\S+")


class ScriptError(Exception):
    pass


def sanitize_tts_text(text: str) -> str:
    s = text or ""
    s = _URL_RE.sub("", s)
    s = _EMOJI_RE.sub("", s)
    s = _MD_RE.sub("", s)
    s = _BRACKET_RE.sub("", s)
    s = _PAREN_RE.sub("", s)
    s = s.replace("&nbsp;", " ").replace("&amp;", "&")
    s = _WS_RE.sub(" ", s)
    return s.strip()


def estimate_chars(segments: list[Segment]) -> int:
    return sum(len(s.text) for s in segments)


def total_chars(script: EpisodeScript) -> int:
    return estimate_chars(script.segments)


def fallback_section_segments(section_name: str, host: str, items: list[SelectedItem]) -> list[Segment]:
    first = "A" if host in ("A", "dialogue") else "B"
    second = "B" if first == "A" else "A"
    out: list[Segment] = [Segment(speaker=first, text=f"接下来是{section_name}。", section="")]
    for it in items:
        prefix = "此前我们报道过，"
        if it.is_followup:
            body = f"{prefix}据{it.source_name}报道，{it.headline}。{it.facts}"
        else:
            body = f"据{it.source_name}报道，{it.headline}。{it.facts}"
        out.append(Segment(speaker=first, text=sanitize_tts_text(body), section=""))
    if host == "dialogue" and len(out) > 2:
        out.append(Segment(speaker=second, text="以上就是这一板块的主要内容。", section=""))
    return out


def _parse_segments(raw: dict, key: str = "segments") -> list[Segment]:
    segs = []
    for s in raw.get(key, []) if isinstance(raw, dict) else []:
        if not isinstance(s, dict):
            continue
        speaker = str(s.get("speaker", "")).upper()
        if speaker not in ("A", "B"):
            raise ScriptError(f"bad speaker: {speaker!r}")
        text = sanitize_tts_text(str(s.get("text", "")))
        if text:
            segs.append(Segment(speaker=speaker, text=text, section=""))
    if not segs:
        raise ScriptError(f"no segments under key {key}")
    return segs


def _section_prompt(section_name: str, host: str, items: list[SelectedItem],
                    target_chars: int, prompts_dir: Path) -> tuple[str, str]:
    common = (prompts_dir / "script_common.md").read_text(encoding="utf-8")
    instr = (prompts_dir / "script_section.md").read_text(encoding="utf-8")
    lines = [f"板块：{section_name}", f"host：{host}",
             f"目标字数：约 {target_chars} 字（允许上下浮动 15%）", "", "条目："]
    for it in items:
        extra = ""
        if it.section == "funding":
            e = it.extra
            extra = (f" | 公司={e.get('company')} 领域={e.get('field')} 轮次={e.get('round')}"
                     f" 金额={e.get('amount')} 投资方={e.get('investors')} 业务={e.get('what_they_do')}")
        excerpt = (it.extra.get("excerpt") or "").replace("\n", " ")[:450]
        lines.append(f"- 标题：{it.headline}｜来源：{it.source_name}｜事实：{it.facts}"
                     f"｜后续：{it.is_followup}{extra}｜素材：{excerpt}")
    return common + "\n" + instr, "\n".join(lines)


def _write_section(section_id: str, section_name: str, host: str,
                   items: list[SelectedItem], target_chars: int,
                   llm: LLMProtocol, prompts_dir: Path, log=log) -> list[Segment]:
    system, user = _section_prompt(section_name, host, items, target_chars, prompts_dir)
    for attempt in range(2):
        try:
            raw = llm.chat_json(system, user)
            segs = _parse_segments(raw)
            if estimate_chars(segs) < 0.35 * target_chars and attempt == 0:
                log.warning("section %s script too short (%d < %d), retrying",
                            section_id, estimate_chars(segs), target_chars)
                continue
            for s in segs:
                s.section = section_id
            return segs
        except Exception as exc:  # noqa: BLE001
            log.warning("section %s script attempt %d failed: %s", section_id, attempt + 1, exc)
    log.warning("section %s falling back to template script", section_id)
    segs = fallback_section_segments(section_name, host, items)
    for s in segs:
        s.section = section_id
    return segs


def _intro_outro(date: str, slot: str, top_headlines: dict[str, str],
                 llm: LLMProtocol, prompts_dir: Path, log=log) -> tuple[list[Segment], list[Segment]]:
    system = (prompts_dir / "script_common.md").read_text(encoding="utf-8") + "\n" + \
             (prompts_dir / "script_intro_outro.md").read_text(encoding="utf-8")
    slot_cn = "早间版" if slot == "am" else "晚间版"
    lines = [f"日期：{date}；时段：{slot_cn}", "本期各板块头条："]
    lines += [f"- {name}：{h}" for name, h in top_headlines.items()]
    lines.append("请写开场和收尾。")
    try:
        raw = llm.chat_json(system, "\n".join(lines))
        intro = _parse_segments(raw, "intro")
        outro = _parse_segments(raw, "outro")
        for s in intro + outro:
            s.section = "intro" if s in intro else "outro"
        return intro, outro
    except Exception as exc:  # noqa: BLE001
        log.warning("intro/outro failed, using template: %s", exc)
    y, m, d = date.split("-")
    cn_date = f"{int(m)}月{int(d)}日"
    intro_text = (f"大家好，欢迎收听 AI 早晚报，今天是{cn_date}{slot_cn}。"
                  "下面我们来看过去十二小时的重要新闻。")
    if top_headlines:
        intro_text += "先看提要。" + "；".join(top_headlines.values()) + "。"
    intro = [Segment(speaker="A", text=sanitize_tts_text(intro_text), section="intro")]
    outro = [Segment(speaker="A", text="以上就是本期 AI 早晚报的全部内容，感谢收听，我们下次再见。",
                     section="outro")]
    return intro, outro


def build_script(episode_id: str, date: str, slot: str,
                 selected: dict[str, list[SelectedItem]], cfg: AppConfig,
                 llm: LLMProtocol, prompts_dir: Path, log=log) -> EpisodeScript:
    segments: list[Segment] = []
    top_headlines: dict[str, str] = {}
    sources: list[dict] = []
    event_keys: list[str] = []
    for sid in SECTION_ORDER:
        items = selected.get(sid) or []
        if not items:
            continue
        sec = cfg.sections[sid]
        top_headlines[sec.display_name] = items[0].headline
        target_chars = int(sec.target_minutes * 240)
        segments.extend(_write_section(sid, sec.display_name, sec.host, items,
                                       target_chars, llm, prompts_dir, log))
        for it in items:
            sources.append({"section": sid, "headline": it.headline,
                            "source_name": it.source_name, "url": it.url})
            event_keys.append(it.event_key)
    intro, outro = _intro_outro(date, slot, top_headlines, llm, prompts_dir, log)
    segments = intro + segments + outro
    y, m, d = date.split("-")
    slot_cn = "早间版" if slot == "am" else "晚间版"
    title = f"AI 早晚报 · {int(m)}月{int(d)}日{slot_cn}"
    desc_lines = []
    for sid in SECTION_ORDER:
        items = selected.get(sid) or []
        if not items:
            continue
        sec = cfg.sections[sid]
        desc_lines.append(f"【{sec.display_name}】")
        for it in items:
            desc_lines.append(f"- {it.headline}（{it.source_name}） {_LINK_RE.sub('', it.url)}")
    return EpisodeScript(episode_id=episode_id, date=date, slot=slot, title=title,
                         description="\n".join(desc_lines), segments=segments,
                         sources=sources, event_keys=event_keys)
