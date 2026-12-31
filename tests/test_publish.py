import json
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

from pipeline.config import load_config
from pipeline.models import EpisodeScript, Segment
from pipeline.publish import (episode_to_dict, estimate_chapters, list_episode_ids,
                              prune_episodes, publish_gh_pages, write_episodes_json,
                              write_feed, write_index_html)

IT = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"


def _cfg():
    cfg = load_config("pipeline/config/sources.yaml")
    cfg.publish["base_url"] = "https://example.github.io/pod"
    return cfg


def _ep(cfg, eid="2026-12-31-am", date="2026-12-31", slot="am"):
    script = EpisodeScript(episode_id=eid, date=date, slot=slot, title=f"title {eid}",
                           description="desc", segments=[Segment("A", "开场。", "intro")],
                           sources=[{"section": "ai_tech", "headline": "h",
                                     "source_name": "机器之心", "url": "https://e.com/1"}],
                           event_keys=["k"])
    return episode_to_dict(script, f"episodes/{eid}.mp3", 123.0, 4567,
                           estimate_chapters(script, 123.0, cfg))


def _make_snapshot(tmp_path, cfg, ids):
    for eid in ids:
        date, slot = eid.rsplit("-", 1)
        ep = _ep(cfg, eid, date, slot)
        (tmp_path / "episodes").mkdir(exist_ok=True)
        (tmp_path / f"episodes/{eid}.mp3").write_bytes(b"fake" * 10)
        yield ep


def test_feed_contains_itunes_and_enclosure(tmp_path):
    cfg = _cfg()
    eps = list(_make_snapshot(tmp_path, cfg, ["2026-12-31-am"]))
    write_episodes_json(eps, tmp_path, cfg)
    write_feed(eps, tmp_path, cfg)
    root = ET.parse(tmp_path / "feed.xml").getroot()
    ch = root.find("channel")
    assert ch.find("title").text == "AI 早晚报"
    assert ch.find(IT + "image").attrib["href"] == "https://example.github.io/pod/cover.jpg"
    item = ch.find("item")
    enc = item.find("enclosure")
    assert enc.attrib["url"] == "https://example.github.io/pod/episodes/2026-12-31-am.mp3"
    assert enc.attrib["type"] == "audio/mpeg" and enc.attrib["length"] == "4567"
    assert item.find(IT + "duration").text == "123"
    assert item.find("pubDate") is not None


def test_feed_and_index_only_reference_pruned_episodes(tmp_path):
    cfg = _cfg()
    ids = ["2026-12-29-am", "2026-12-30-am", "2026-12-31-am"]
    eps = list(_make_snapshot(tmp_path, cfg, ids))
    keep_ids = prune_episodes(tmp_path, keep=2)
    assert keep_ids == ["2026-12-31-am", "2026-12-30-am"]
    assert not (tmp_path / "episodes/2026-12-29-am.mp3").exists()
    eps_kept = [e for e in eps if e["id"] in keep_ids]
    write_episodes_json(eps_kept, tmp_path, cfg)
    write_feed(eps_kept, tmp_path, cfg)
    feed_text = (tmp_path / "feed.xml").read_text(encoding="utf-8")
    assert "2026-12-29-am" not in feed_text
    data = json.loads((tmp_path / "episodes.json").read_text(encoding="utf-8"))
    assert [e["id"] for e in data["episodes"]] == ["2026-12-31-am", "2026-12-30-am"]


def test_episodes_json_sorted_desc_and_immutable_per_episode_file(tmp_path):
    cfg = _cfg()
    eps = list(_make_snapshot(tmp_path, cfg, ["2026-12-30-pm", "2026-12-31-am", "2026-12-30-am"]))
    write_episodes_json(eps, tmp_path, cfg)
    data = json.loads((tmp_path / "episodes.json").read_text(encoding="utf-8"))
    assert [e["id"] for e in data["episodes"]] == ["2026-12-31-am", "2026-12-30-pm", "2026-12-30-am"]
    one = json.loads((tmp_path / "episodes/2026-12-31-am.json").read_text(encoding="utf-8"))
    assert one["id"] == "2026-12-31-am" and one["audio"] == "episodes/2026-12-31-am.mp3"


def test_index_html_copied(tmp_path):
    tpl = tmp_path / "tpl.html"
    tpl.write_text("<html>ok</html>", encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()
    write_index_html(out, tpl)
    assert (out / "index.html").read_text(encoding="utf-8") == "<html>ok</html>"


def test_orphan_push_is_single_commit(tmp_path):
    cfg = _cfg()
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    work = tmp_path / "work"
    work.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=work, check=True)
    subprocess.run(["git", "remote", "add", "origin", str(bare)], cwd=work, check=True)

    out1 = tmp_path / "out1"
    out1.mkdir()
    eps = list(_make_snapshot(out1, cfg, ["2026-12-30-am"]))
    write_episodes_json(eps, out1, cfg)
    write_feed(eps, out1, cfg)
    publish_gh_pages(out1, cfg, work, date_label="2026-12-30-am")

    out2 = tmp_path / "out2"
    out2.mkdir()
    eps = list(_make_snapshot(out2, cfg, ["2026-12-31-am"]))
    write_episodes_json(eps, out2, cfg)
    write_feed(eps, out2, cfg)
    publish_gh_pages(out2, cfg, work, date_label="2026-12-31-am")

    log = subprocess.run(["git", "log", "--oneline", "gh-pages"], cwd=bare,
                         capture_output=True, text=True, check=True).stdout.strip().splitlines()
    assert len(log) == 1
    tree = subprocess.run(["git", "ls-tree", "-r", "--name-only", "gh-pages"], cwd=bare,
                          capture_output=True, text=True, check=True).stdout
    assert "episodes/2026-12-31-am.mp3" in tree
    assert "episodes/2026-12-30-am.mp3" not in tree
    assert ".nojekyll" in tree
