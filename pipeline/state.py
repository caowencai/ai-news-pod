from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pipeline.models import SelectedItem


def load_recent(path: Path, now: datetime, keep_days: int = 3) -> list[dict]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    cutoff = now - timedelta(days=keep_days)
    out = []
    for rec in data if isinstance(data, list) else []:
        try:
            ts = datetime.fromisoformat(rec["seen_at"])
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            if ts >= cutoff:
                out.append({
                    "event_key": rec["event_key"],
                    "headline": rec.get("headline", ""),
                    "episode_id": rec.get("episode_id", ""),
                    "date": rec.get("date", ""),
                    "seen_at": rec["seen_at"],
                })
        except (KeyError, TypeError, ValueError):
            continue
    return out


def update_recent(path: Path, episode_id: str, date: str,
                  selected: list[SelectedItem], now: datetime, keep_days: int = 3) -> None:
    path = Path(path)
    existing = load_recent(path, now, keep_days)
    existing = [r for r in existing if r["episode_id"] != episode_id]
    stamp = now.astimezone(timezone.utc).isoformat()
    for item in selected:
        existing.append({
            "event_key": item.event_key,
            "headline": item.headline,
            "episode_id": episode_id,
            "date": date,
            "seen_at": stamp,
        })
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
