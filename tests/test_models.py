from datetime import datetime, timezone

from pipeline.models import AppConfig, EpisodeScript, Item, SectionConfig, SelectedItem, Segment


def test_item_defaults():
    it = Item(section="ai_tech", title="t", url="https://e.com/1", source="s",
              published=datetime(2026, 1, 1, tzinfo=timezone.utc))
    assert it.snippet == "" and it.content == ""


def test_selected_item_defaults():
    s = SelectedItem(section="funding", rank=1, headline="h", facts="f",
                     source_name="36氪", url="https://e.com", event_key="k")
    assert s.extra == {} and s.is_followup is False and s.event_date is None


def test_script_dataclasses():
    seg = Segment(speaker="A", text="hi", section="intro")
    ep = EpisodeScript(episode_id="2026-12-31-am", date="2026-12-31", slot="am",
                       title="t", description="d", segments=[seg], sources=[], event_keys=[])
    assert ep.segments[0].speaker == "A"


def test_app_config_sections_types():
    sec = SectionConfig(id="s", display_name="S", quota_min=1, quota_max=2,
                        target_minutes=3, host="A", queries=[], feeds=[])
    cfg = AppConfig(llm={}, window={}, tts={}, publish={}, sections={"s": sec})
    assert isinstance(cfg.sections["s"], SectionConfig)
