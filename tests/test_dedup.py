from datetime import datetime, timezone

from pipeline.dedup import canonical_url, dedup_items, title_similarity
from pipeline.models import Item

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)


def _item(title, url, section="ai_tech", snippet=""):
    return Item(section=section, title=title, url=url, source="s", published=NOW, snippet=snippet)


def test_canonical_url_strips_tracking_and_sorts_query():
    assert (canonical_url("HTTPS://Example.com/a/b/?utm_source=x&b=2&a=1&fbclid=z#frag")
            == "https://example.com/a/b?a=1&b=2")
    assert canonical_url("https://e.com/a/") == canonical_url("https://e.com/a")


def test_title_similarity():
    assert title_similarity("某AI公司完成亿元融资", "某AI公司完成亿元融资") == 1.0
    assert title_similarity("某AI公司完成亿元融资", "完全不同的话题标题") < 0.2
    assert title_similarity("某AI公司完成亿元融资", "某AI公司完成亿元融资，估值翻倍") >= 0.6


def test_dedup_merges_same_story_and_keeps_longer_text():
    items = [
        _item("某AI公司完成亿元融资", "https://a.com/1", snippet="短"),
        _item("某AI公司完成亿元融资", "https://b.com/2", snippet="更长的摘要内容"),
        _item("另一家机器人企业获投", "https://c.com/3"),
    ]
    out = dedup_items(items)
    assert len(out) == 2
    assert out[0].snippet == "更长的摘要内容"


def test_dedup_respects_section():
    items = [_item("同一标题", "https://a.com/1", section="ai_tech"),
             _item("同一标题", "https://a.com/2", section="macro")]
    assert len(dedup_items(items)) == 2
