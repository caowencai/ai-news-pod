from pathlib import Path

from pipeline.config import load_config
from pipeline.llm import LLMError
from pipeline.models import SelectedItem
from pipeline.script import (build_script, estimate_chars, fallback_section_segments,
                             sanitize_tts_text, total_chars)

PROMPTS = Path("pipeline/prompts")


def _sel(section="ai_tech", headline="某模型发布", url="https://e.com/1"):
    return SelectedItem(section=section, rank=1, headline=headline, facts="事实内容。",
                        source_name="机器之心", url=url, event_key=headline,
                        extra={"company": "C", "field": "AI", "round": "A轮",
                               "amount": "1亿元", "investors": "某基金", "what_they_do": "做机器人"}
                        if section == "funding" else {})


class ScriptLLM:
    def __init__(self, fail=False):
        self.fail = fail
        self.calls = []

    def chat_json(self, system, user):
        self.calls.append(user)
        if self.fail:
            raise LLMError("down")
        if "开场和收尾" in system:
            return {"intro": [{"speaker": "A", "text": "欢迎收听。"}],
                    "outro": [{"speaker": "A", "text": "下次再见。"}]}
        # long enough to pass length check for default sections
        return {"segments": [{"speaker": "A", "text": "据机器之心报道，" + "新闻内容" * 120}]}


def test_sanitize_strips_markdown_urls_emoji():
    s = sanitize_tts_text("**重磅** 🔥 详情见 https://e.com/x 【注】 （括号）\n\n 下一句")
    assert "*" not in s and "🔥" not in s and "http" not in s
    assert "【" not in s and "（" not in s
    assert "下一句" in s and "  " not in s


def test_fallback_section_segments_include_source():
    segs = fallback_section_segments("AI 技术圈", "A", [_sel()])
    assert any("据机器之心报道" in s.text for s in segs)


def test_build_script_orders_sections_and_skips_empty():
    cfg = load_config("pipeline/config/sources.yaml")
    llm = ScriptLLM()
    script = build_script("2026-12-31-am", "2026-12-31", "am",
                          {"funding": [_sel("funding", "某机器人公司完成A轮融资")],
                           "ai_tech": [], "macro": [], "cn_finance": []},
                          cfg, llm, PROMPTS)
    secs = [s.section for s in script.segments]
    assert secs[0] == "intro" and secs[-1] == "outro"
    assert "funding" in secs and "ai_tech" not in secs
    assert script.title == "AI 早晚报 · 12月31日早间版"
    assert script.sources[0]["url"] == "https://e.com/1"
    assert script.event_keys == ["某机器人公司完成A轮融资"]
    assert total_chars(script) > 100
    assert any("素材" in c for c in llm.calls)


def test_build_script_falls_back_on_llm_error():
    cfg = load_config("pipeline/config/sources.yaml")
    script = build_script("2026-12-31-am", "2026-12-31", "am",
                          {"ai_tech": [_sel()]}, cfg, ScriptLLM(fail=True), PROMPTS)
    texts = "".join(s.text for s in script.segments)
    assert "据机器之心报道" in texts
    assert "欢迎收听" in texts or "大家好" in texts


def test_build_script_rejects_bad_speaker_and_retries():
    cfg = load_config("pipeline/config/sources.yaml")

    class BadSpeakerLLM:
        def __init__(self):
            self.n = 0

        def chat_json(self, system, user):
            if "开场和收尾" in system:
                return {"intro": [{"speaker": "A", "text": "欢迎收听。"}],
                        "outro": [{"speaker": "A", "text": "再见。"}]}
            self.n += 1
            if self.n == 1:
                return {"segments": [{"speaker": "C", "text": "bad"}]}
            return {"segments": [{"speaker": "B", "text": "据机器之心报道，" + "内容" * 150}]}

    llm = BadSpeakerLLM()
    script = build_script("2026-12-31-pm", "2026-12-31", "pm",
                          {"ai_tech": [_sel()]}, cfg, llm, PROMPTS)
    assert llm.n == 2
    assert any(s.speaker == "B" for s in script.segments)


def test_intro_outro_failure_uses_template():
    cfg = load_config("pipeline/config/sources.yaml")

    class HalfFailLLM:
        def chat_json(self, system, user):
            if "开场和收尾" in system:
                return {"intro": [], "outro": []}
            return {"segments": [{"speaker": "A", "text": "据机器之心报道，" + "内容" * 150}]}

    script = build_script("2026-12-31-pm", "2026-12-31", "pm",
                          {"ai_tech": [_sel()]}, cfg, HalfFailLLM(), PROMPTS)
    assert script.segments[0].section == "intro"
    assert "AI 早晚报" in script.segments[0].text
    assert script.segments[-1].section == "outro"
