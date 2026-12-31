from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from pipeline.models import AppConfig, SectionConfig

CST = ZoneInfo("Asia/Shanghai")


def load_config(path: str | Path = "pipeline/config/sources.yaml") -> AppConfig:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    sections = {
        sid: SectionConfig(
            id=sid,
            display_name=s["display_name"],
            quota_min=int(s["quota_min"]),
            quota_max=int(s["quota_max"]),
            target_minutes=int(s["target_minutes"]),
            host=s.get("host", "A"),
            queries=list(s.get("queries", [])),
            feeds=list(s.get("feeds", [])),
        )
        for sid, s in data["sections"].items()
    }
    return AppConfig(
        llm=data["llm"],
        window=data.get("window", {"hours": 12, "tolerance_minutes": 60}),
        tts=data["tts"],
        publish=data["publish"],
        sections=sections,
        itjuzi=data.get("itjuzi", {}),
    )


def episode_id_for(dt: datetime) -> tuple[str, str]:
    """Return (date_str, slot) for a datetime interpreted in Asia/Shanghai."""
    if dt.tzinfo is None:
        local = dt.replace(tzinfo=CST)
    else:
        local = dt.astimezone(CST)
    slot = "am" if local.hour < 12 else "pm"
    return local.strftime("%Y-%m-%d"), slot


def window_for(date: str, slot: str, hours: int = 12) -> tuple[datetime, datetime]:
    """Return UTC-aware (start, end) for an episode.

    am: ends at Beijing 06:00 of `date`; pm: ends at Beijing 18:00 of `date`.
    """
    year, month, day = (int(x) for x in date.split("-"))
    hour = 6 if slot == "am" else 18
    end_local = datetime(year, month, day, hour, 0, 0, tzinfo=CST)
    start_local = end_local - timedelta(hours=hours)
    return start_local.astimezone(ZoneInfo("UTC")), end_local.astimezone(ZoneInfo("UTC"))
