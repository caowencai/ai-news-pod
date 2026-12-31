from datetime import datetime, timezone
from pathlib import Path

from pipeline.config import load_config
from pipeline.fetch import (FetchError, build_gn_url, fetch_section, in_window,
                            parse_feed)

FIX = Path(__file__).parent / "fixtures"
START = datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)
END = datetime(2026, 12, 30, 22, 0, tzinfo=timezone.utc)


def test_in_window_boundaries():
    assert in_window(None, START, END) is False
    assert in_window(datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc), START, END) is True
    # tolerance: 09:20 UTC is within 60 min of 10:00 start
    assert in_window(datetime(2026, 12, 30, 9, 20, tzinfo=timezone.utc), START, END) is True
    assert in_window(datetime(2026, 12, 30, 8, 30, tzinfo=timezone.utc), START, END) is False
    assert in_window(datetime(2026, 12, 27, 8, 0, tzinfo=timezone.utc), START, END) is False


def test_parse_feed_drops_missing_date():
    items = parse_feed((FIX / "gn_sample.xml").read_text(encoding="utf-8"), "Google News", "funding")
    assert [it.title for it in items] == ["某AI公司完成亿元融资 - 36氪", "旧闻 - 财新"]


def test_parse_feed_google_news_source_name():
    items = parse_feed((FIX / "gn_sample.xml").read_text(encoding="utf-8"), "Google News", "funding")
    assert items[0].source == "36氪"
    assert items[0].published == datetime(2026, 12, 30, 16, 30, tzinfo=timezone.utc)
    assert "摘要内容" in items[0].snippet and "<a" not in items[0].snippet


def test_parse_feed_rss_timezone_and_source_fallback():
    items = parse_feed((FIX / "rss_sample.xml").read_text(encoding="utf-8"), "机器之心", "ai_tech")
    assert len(items) == 2
    assert items[0].source == "机器之心"
    assert items[1].published == datetime(2026, 12, 30, 16, 0, tzinfo=timezone.utc)


def test_build_gn_url_encodes_query():
    url = build_gn_url({"q": "AI 融资", "lang": "zh"})
    assert "news.google.com/rss/search" in url
    assert "AI%20%E8%9E%8D%E8%B5%84" in url and "hl=zh-CN" in url
    assert "hl=en-US" in build_gn_url({"q": "ai funding", "lang": "en"})


def test_fetch_section_continues_on_source_error():
    cfg = load_config("pipeline/config/sources.yaml")
    sec = cfg.sections["ai_tech"]
    sec.feeds = [{"name": "bad", "url": "https://bad.example/rss"},
                 {"name": "机器之心", "url": "https://ok.example/rss"}]
    sec.queries = []
    xml = (FIX / "rss_sample.xml").read_bytes()

    def fake_fetch(url, timeout=15):
        if "bad" in url:
            raise FetchError("boom")
        return xml

    items = fetch_section(sec, START, END, fetch=fake_fetch)
    assert len(items) == 2  # both fixture items fall in window
    assert all(it.section == "ai_tech" for it in items)


def test_fetch_section_dedups_same_story():
    cfg = load_config("pipeline/config/sources.yaml")
    sec = cfg.sections["ai_tech"]
    sec.queries = []
    xml = (FIX / "rss_sample.xml").read_bytes()
    sec.feeds = [{"name": "a", "url": "https://a.example/rss"},
                 {"name": "b", "url": "https://b.example/rss"}]
    items = fetch_section(sec, START, END, fetch=lambda url, timeout=15: xml)
    assert len(items) == 2
