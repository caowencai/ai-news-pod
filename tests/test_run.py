import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from pipeline.config import load_config
from pipeline.llm import LLMError
from pipeline.run import run_pipeline

FIX = Path(__file__).parent / "fixtures"
# 2026-12-30 12:00 UTC falls inside 2026-12-30-am window? am window for 12-30 is 12-29 10:00..12-29 22:00 UTC.
DATE, SLOT = "2026-12-31", "am"  # window: 2026-12-30 10:00..22:00 UTC (matches fixtures)


def _cfg():
    cfg = load_config("pipeline/config/sources.yaml")
    cfg.publish["base_url"] = "https://example.github.io/pod"
    cfg.itjuzi = {"enabled": False}
    return cfg


def _fake_fetch(url, timeout=15):
    if "jiqizhixin" in url or "ok" in url:
        return (FIX / "rss_sample.xml").read_bytes()
    if "news.google.com" in url:
        return (FIX / "gn_sample.xml").read_bytes()
    return b"<rss version='2.0'><channel></channel></rss>"


class FakeLLM:
    def __init__(self, fail_section_contains=None):
        self.fail_on = fail_section_contains

    def chat_json(self, system, user):
        if self.fail_on and self.fail_on in system:
            raise LLMError("simulated failure")
        if "候选列表" in user:
            n = 2
            idx = 0
            if self.fail_on == "funding" or "投融资" in system:
                return {"items": [
                    {"idx": idx, "headline": "某AI公司完成亿元融资",
                     "facts": "某AI公司完成A轮融资，金额1亿元。", "event_key": "某AI公司|融资",
                     "source_name": "36氪", "funding": {
                         "company": "某AI公司", "field": "AI", "round": "A轮",
                         "amount": "1亿元", "investors": "某基金", "what_they_do": "做模型"}},
                ]}
            return {"items": [{"idx": 0, "headline": "新闻标题", "facts": "关键事实。",
                               "event_key": "事件一"}]}
        if "开场和收尾" in system:
            return {"intro": [{"speaker": "A", "text": "大家好，欢迎收听。"}],
                    "outro": [{"speaker": "A", "text": "感谢收听，再见。"}]}
        return {"segments": [{"speaker": "A", "text": "据机器之心报道，" + "新闻内容" * 80}]}


def _fake_synth(duration=0.3):
    def synth(text, voice, rate, out_path):
        subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=24000",
                        "-t", str(duration), "-ac", "1", "-c:a", "libmp3lame", "-b:a", "48k",
                        str(out_path)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return synth


def _run(tmp_path, llm=None, fetch=_fake_fetch, cfg=None):
    cfg = cfg or _cfg()
    # only use the jiqizhixin feed so test is fast/deterministic
    for s in cfg.sections.values():
        s.queries = []
        s.feeds = [{"name": "机器之心", "url": "https://ok.example/rss"}]
    out = tmp_path / "dist"
    work = tmp_path / "work"
    state = tmp_path / "state" / "recent.json"
    rc = run_pipeline(cfg, DATE, SLOT, out, work, publish=False, llm=llm or FakeLLM(),
                      state_path=state, fetch=fetch, enrich=False, synth=_fake_synth())
    return rc, out, work, state


def test_run_pipeline_end_to_end_no_publish(tmp_path):
    rc, out, work, state = _run(tmp_path)
    assert rc == 0
    assert (out / "feed.xml").exists()
    assert (out / "episodes.json").exists()
    assert (out / "index.html").exists()
    assert (out / "cover.jpg").exists()
    assert (out / "episodes" / f"{DATE}-{SLOT}.mp3").exists()
    meta = json.loads((out / "episodes" / f"{DATE}-{SLOT}.json").read_text(encoding="utf-8"))
    assert meta["id"] == f"{DATE}-{SLOT}"
    assert meta["duration_sec"] >= 1
    assert meta["chapters"][0]["title"] == "开场"
    assert (work / "script.json").exists()
    recs = json.loads(state.read_text(encoding="utf-8"))
    assert len(recs) > 0


def test_run_pipeline_zero_items_returns_2_and_publishes_nothing(tmp_path):
    empty = b"<rss version='2.0'><channel></channel></rss>"
    rc, out, work, _ = _run(tmp_path, fetch=lambda url, timeout=15: empty)
    assert rc == 2
    assert not (out / "feed.xml").exists()
    assert "总入选 0 条" in (work / "run_summary.md").read_text(encoding="utf-8")


def test_run_pipeline_continues_when_one_section_llm_fails(tmp_path):
    rc, out, work, _ = _run(tmp_path, llm=FakeLLM(fail_section_contains="AI 技术圈"))
    assert rc == 0
    assert (out / "feed.xml").exists()
    summary = (work / "run_summary.md").read_text(encoding="utf-8")
    assert "筛选失败" in summary


def test_run_pipeline_skip_tts(tmp_path):
    cfg = _cfg()
    for s in cfg.sections.values():
        s.queries = []
        s.feeds = [{"name": "机器之心", "url": "https://ok.example/rss"}]
    out = tmp_path / "dist"
    work = tmp_path / "work"
    rc = run_pipeline(cfg, DATE, SLOT, out, work, publish=False, skip_tts=True,
                      llm=FakeLLM(), state_path=tmp_path / "state.json",
                      fetch=_fake_fetch, enrich=False)
    assert rc == 0
    assert (work / "script.json").exists()
    assert not (out / "feed.xml").exists()
