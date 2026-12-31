from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class Item:
    section: str
    title: str
    url: str
    source: str
    published: datetime  # UTC-aware
    snippet: str = ""
    content: str = ""


@dataclass
class SelectedItem:
    section: str
    rank: int
    headline: str
    facts: str
    source_name: str
    url: str
    event_key: str
    event_date: str | None = None
    is_followup: bool = False
    extra: dict = field(default_factory=dict)


@dataclass
class Segment:
    speaker: str  # "A" | "B"
    text: str
    section: str


@dataclass
class EpisodeScript:
    episode_id: str
    date: str
    slot: str  # "am" | "pm"
    title: str
    description: str
    segments: list[Segment]
    sources: list[dict]
    event_keys: list[str]


@dataclass
class SectionConfig:
    id: str
    display_name: str
    quota_min: int
    quota_max: int
    target_minutes: int
    host: str  # "A" | "B" | "dialogue"
    queries: list[dict]  # [{"q": str, "lang": "zh"|"en"}]
    feeds: list[dict]  # [{"name": str, "url": str}]


@dataclass
class AppConfig:
    llm: dict
    window: dict
    tts: dict
    publish: dict
    sections: dict[str, SectionConfig]
    itjuzi: dict = field(default_factory=dict)
