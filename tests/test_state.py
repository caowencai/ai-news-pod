from datetime import datetime, timedelta, timezone

from pipeline.models import SelectedItem
from pipeline.state import load_recent, update_recent

NOW = datetime(2026, 12, 31, 0, 0, tzinfo=timezone.utc)


def _sel(key):
    return SelectedItem(section="funding", rank=1, headline=key, facts="f",
                        source_name="s", url="https://e.com", event_key=key)


def test_load_recent_missing_and_corrupt(tmp_path):
    p = tmp_path / "recent.json"
    assert load_recent(p, NOW) == []
    p.write_text("{not json", encoding="utf-8")
    assert load_recent(p, NOW) == []


def test_update_recent_overwrites_same_episode_and_expires_old(tmp_path):
    p = tmp_path / "recent.json"
    update_recent(p, "2026-12-30-am", "2026-12-30", [_sel("old")], NOW - timedelta(days=4))
    update_recent(p, "2026-12-31-am", "2026-12-31", [_sel("a"), _sel("b")], NOW)
    recs = load_recent(p, NOW)
    assert {r["event_key"] for r in recs} == {"a", "b"}
    # Re-running same episode replaces its entries, not duplicates them
    update_recent(p, "2026-12-31-am", "2026-12-31", [_sel("c")], NOW)
    recs = load_recent(p, NOW)
    assert [r["event_key"] for r in recs] == ["c"]
    assert not list(tmp_path.glob("*.tmp"))
