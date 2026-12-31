from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from pipeline.config import episode_id_for, load_config, window_for

CST = ZoneInfo("Asia/Shanghai")


def test_window_for_am():
    start, end = window_for("2026-12-31", "am")
    assert start == datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)
    assert end == datetime(2026, 12, 30, 22, 0, tzinfo=timezone.utc)


def test_window_for_pm():
    start, end = window_for("2026-12-31", "pm")
    assert start == datetime(2026, 12, 30, 22, 0, tzinfo=timezone.utc)
    assert end == datetime(2026, 12, 31, 10, 0, tzinfo=timezone.utc)


def test_episode_id_for():
    assert episode_id_for(datetime(2026, 12, 31, 6, 0, tzinfo=CST)) == ("2026-12-31", "am")
    assert episode_id_for(datetime(2026, 12, 31, 18, 0, tzinfo=CST)) == ("2026-12-31", "pm")
    # 22:00 UTC on Dec 30 is 06:00 CST Dec 31
    assert episode_id_for(datetime(2026, 12, 30, 22, 0, tzinfo=timezone.utc)) == ("2026-12-31", "am")


def test_load_config_has_four_sections():
    cfg = load_config("pipeline/config/sources.yaml")
    assert set(cfg.sections) == {"ai_tech", "funding", "macro", "cn_finance"}
    assert cfg.sections["ai_tech"].host == "A"
    assert cfg.sections["funding"].host == "B"
    assert cfg.sections["macro"].host == "dialogue"
    for s in cfg.sections.values():
        assert s.quota_max >= s.quota_min
    assert cfg.publish["keep_episodes"] == 8
    assert cfg.tts["max_bytes"] == 20000000
