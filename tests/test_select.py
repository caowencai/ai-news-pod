from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from pipeline.config import load_config
from pipeline.llm import LLMClient, LLMError, extract_json
from pipeline.models import Item, SectionConfig
from pipeline.select import select_items, validate_selected

PROMPTS = Path("pipeline/prompts")
NOW = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)


def _items():
    return [
        Item(section="funding", title="某机器人公司完成A轮融资", url="https://a.com/1",
             source="36氪", published=NOW, snippet="融资1亿元"),
        Item(section="funding", title="另一家AI公司获投", url="https://b.com/2",
             source="投资界", published=NOW, snippet="金额未披露"),
    ]


class FakeLLM:
    def __init__(self, response):
        self.response = response
        self.calls = 0

    def chat_json(self, system, user):
        self.calls += 1
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


def test_extract_json_handles_code_fence():
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('前缀 {"a": {"b": 2}} 后缀') == {"a": {"b": 2}}
    with pytest.raises(LLMError):
        extract_json("no json here")
    with pytest.raises(LLMError):
        extract_json('[1, 2]')


def test_validate_drops_unknown_idx():
    raw = {"items": [{"idx": 99, "headline": "编造", "facts": "x", "event_key": "k"}]}
    assert validate_selected("ai_tech", raw, _items(), 10) == []


def test_validate_funding_missing_amount_kept_with_null():
    raw = {"items": [{"idx": 1, "headline": "另一家AI公司获投", "facts": "完成新一轮融资",
                      "event_key": "某AI公司|融资", "source_name": "投资界",
                      "funding": {"company": "某AI公司", "field": "AI", "round": None,
                                  "amount": None, "investors": None, "what_they_do": "做模型"}}]}
    out = validate_selected("funding", raw, _items(), 10)
    assert len(out) == 1
    assert out[0].extra["amount"] is None
    assert out[0].url == "https://b.com/2"
    assert "excerpt" in out[0].extra


def test_validate_funding_missing_company_dropped():
    raw = {"items": [{"idx": 0, "headline": "融资", "facts": "完成融资", "event_key": "k",
                      "funding": {"amount": "1亿元"}}]}
    assert validate_selected("funding", raw, _items(), 10) == []


def test_validate_sorts_and_truncates_to_quota():
    items = [Item(section="ai_tech", title=f"t{i}", url=f"https://e.com/{i}", source="s",
                  published=NOW) for i in range(5)]
    raw = {"items": [
        {"idx": i, "headline": f"h{i}", "facts": "f", "event_key": f"k{i}", "rank": 10 - i}
        for i in range(5)
    ]}
    out = validate_selected("ai_tech", raw, items, quota_max=3)
    assert [o.headline for o in out] == ["h4", "h3", "h2"]
    assert [o.rank for o in out] == [1, 2, 3]


def test_test_validate_dedups_event_key():
    raw = {"items": [
        {"idx": 0, "headline": "a", "facts": "f", "event_key": "same"},
        {"idx": 1, "headline": "b", "facts": "f", "event_key": "same"},
    ]}
    assert len(validate_selected("ai_tech", raw, _items(), 10)) == 1


def test_select_items_empty_candidates_skips_llm():
    cfg = load_config("pipeline/config/sources.yaml")
    llm = FakeLLM({})
    assert select_items(cfg.sections["ai_tech"], [], [], llm, PROMPTS) == []
    assert llm.calls == 0


def test_select_items_uses_prompts():
    cfg = load_config("pipeline/config/sources.yaml")
    llm = FakeLLM({"items": [{"idx": 0, "headline": "h", "facts": "f", "event_key": "k",
                              "funding": {"company": "C"}}]})
    out = select_items(cfg.sections["funding"], _items(), [], llm, PROMPTS)
    assert len(out) == 1 and llm.calls == 1


def test_llm_client_retries_then_raises(monkeypatch):
    calls = {"n": 0}

    def boom(*a, **kw):
        calls["n"] += 1
        raise httpx.ConnectError("down")

    monkeypatch.setattr("pipeline.llm.httpx.post", boom)
    client = LLMClient({"base_url": "https://api.test", "model": "m"}, api_key="k")
    with pytest.raises(LLMError):
        client.chat_json("s", "u")
    assert calls["n"] == 3


def test_llm_client_parses_response(monkeypatch):
    class R:
        status_code = 200
        text = ""
        def json(self):
            return {"choices": [{"message": {"content": '{"items": [{"idx": 0}]}'}}]}

    monkeypatch.setattr("pipeline.llm.httpx.post", lambda *a, **kw: R())
    client = LLMClient({"base_url": "https://api.test", "model": "m"}, api_key="k")
    assert client.chat_json("s", "u") == {"items": [{"idx": 0}]}
