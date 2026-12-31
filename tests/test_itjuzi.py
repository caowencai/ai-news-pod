from datetime import datetime, timezone

from pipeline.itjuzi import (date_to_published, fetch_itjuzi, parsed_row_to_dict,
                             row_to_item)


def _cells(date="2026-12-31", company="每刻深思\n常开型智能语音感知芯片研发商",
           industry="人工智能", rnd="战略投资", amount="未透露",
           investors="江城实验室基金\n纳源资本", valuation="5亿人民币"):
    return [date, company, industry, rnd, amount, investors, valuation, "详情"]


def test_date_to_published_is_6pm_cst():
    dt = date_to_published("2026-12-31")
    assert dt == datetime(2026, 12, 31, 10, 0, tzinfo=timezone.utc)
    assert date_to_published("bad") is None


def test_parsed_row_to_dict_drops_checkbox_column():
    row = [""] + _cells()  # Element UI table renders a leading selection cell
    d = parsed_row_to_dict(row, "https://www.itjuzi.com/investevent/1")
    assert d["company"] == "每刻深思" and d["date"] == "2026-12-31"
    assert d["industry"] == "人工智能"


def test_parsed_row_to_dict_splits_company_and_desc():
    d = parsed_row_to_dict(_cells(), "https://www.itjuzi.com/investevent/1")
    assert d["company"] == "每刻深思"
    assert "智能语音感知芯片" in d["desc"]
    assert d["industry"] == "人工智能" and d["round"] == "战略投资"
    assert d["url"].endswith("/investevent/1")


def test_row_to_item_in_am_and_pm_windows():
    row = parsed_row_to_dict(_cells(), "https://www.itjuzi.com/investevent/1")
    # pm 2026-12-31 window: 06:00..18:00 CST = 22:00(prev)..10:00 UTC
    am_start = datetime(2026, 12, 30, 22, 0, tzinfo=timezone.utc)
    am_end = datetime(2026, 12, 31, 10, 0, tzinfo=timezone.utc)
    item = row_to_item(row, am_start, am_end)
    assert item is not None and item.section == "funding"
    assert item.source == "IT桔子"
    assert "每刻深思" in item.title and "战略投资" in item.title
    assert "行业：人工智能" in item.snippet and "投资方：江城实验室基金" in item.snippet
    # next-day am window (2027-01-01 am): 2026-12-31 18:00..2027-01-01 06:00 CST
    nxt_start = datetime(2026, 12, 31, 10, 0, tzinfo=timezone.utc)
    nxt_end = datetime(2026, 12, 31, 22, 0, tzinfo=timezone.utc)
    assert row_to_item(row, nxt_start, nxt_end) is not None
    # way earlier window: excluded
    old_start = datetime(2026, 12, 20, 22, 0, tzinfo=timezone.utc)
    old_end = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
    assert row_to_item(row, old_start, old_end) is None


def test_row_to_item_skips_header_rows():
    row = parsed_row_to_dict(["时间", "公司名", "行业", "轮次", "金额", "投资方", "估值", "详情"], "")
    assert row_to_item(row, datetime(2026, 1, 1, tzinfo=timezone.utc),
                       datetime(2026, 12, 31, tzinfo=timezone.utc)) is None


def test_fetch_itjuzi_filters_dedups_and_caps():
    start = datetime(2026, 12, 30, 22, 0, tzinfo=timezone.utc)
    end = datetime(2026, 12, 31, 10, 0, tzinfo=timezone.utc)
    rows = [
        parsed_row_to_dict(_cells(company="A公司\n做芯片"), "https://e.com/1"),
        parsed_row_to_dict(_cells(company="A公司\n做芯片"), "https://e.com/1"),
        parsed_row_to_dict(_cells(company="B公司\n做机器人", industry="机器人"), "https://e.com/2"),
        parsed_row_to_dict(_cells(date="2026-12-01", company="旧公司"), "https://e.com/3"),
    ]
    cfg = {"enabled": True, "industries": ["人工智能"], "max_items": 1}
    items = fetch_itjuzi(cfg, start, end, scrape=lambda inds, url: rows)
    assert len(items) == 1 and "A公司" in items[0].title
    cfg2 = dict(cfg, max_items=10)
    items2 = fetch_itjuzi(cfg2, start, end, scrape=lambda inds, url: rows)
    assert {i.title.split("完成")[0] for i in items2} == {"A公司", "B公司"}


def test_fetch_itjuzi_disabled_and_scrape_error():
    start = datetime(2026, 12, 30, 22, 0, tzinfo=timezone.utc)
    end = datetime(2026, 12, 31, 10, 0, tzinfo=timezone.utc)
    assert fetch_itjuzi({"enabled": False}, start, end) == []

    def boom(inds, url):
        raise RuntimeError("blocked")

    assert fetch_itjuzi({"enabled": True, "industries": ["人工智能"]}, start, end,
                        scrape=boom) == []
