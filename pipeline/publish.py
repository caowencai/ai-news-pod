from __future__ import annotations

import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from pipeline.models import AppConfig, EpisodeScript

CST = ZoneInfo("Asia/Shanghai")


def _ep_key(ep: dict) -> tuple[str, str]:
    return (str(ep.get("date", "")), str(ep.get("slot", "")))


def episode_to_dict(script: EpisodeScript, audio_rel: str, duration_sec: float,
                    size: int, chapters: list[dict]) -> dict:
    return {
        "id": script.episode_id,
        "title": script.title,
        "date": script.date,
        "slot": script.slot,
        "description": script.description,
        "audio": audio_rel,
        "duration_sec": int(round(duration_sec)),
        "size": int(size),
        "chapters": chapters,
        "sources": script.sources,
    }


def estimate_chapters(script: EpisodeScript, duration_sec: float, cfg: AppConfig) -> list[dict]:
    names = {"intro": "开场", "outro": "收尾"}
    for sid, sec in cfg.sections.items():
        names[sid] = sec.display_name
    total_chars = sum(len(s.text) for s in script.segments) or 1
    chapters: list[dict] = []
    seen: set[str] = set()
    cum = 0
    for seg in script.segments:
        if seg.section not in seen:
            seen.add(seg.section)
            chapters.append({"title": names.get(seg.section, seg.section),
                             "start_sec": int(round(duration_sec * cum / total_chars))})
        cum += len(seg.text)
    return chapters


def write_episodes_json(episodes: list[dict], out_dir: Path, cfg: AppConfig) -> None:
    import json

    out_dir = Path(out_dir)
    ep_dir = out_dir / "episodes"
    ep_dir.mkdir(parents=True, exist_ok=True)
    ordered = sorted(episodes, key=_ep_key, reverse=True)
    payload = {
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "episodes": ordered,
    }
    (out_dir / "episodes.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    for ep in ordered:
        (ep_dir / f"{ep['id']}.json").write_text(
            json.dumps(ep, ensure_ascii=False, indent=2), encoding="utf-8")


def _fmt_duration(sec: int) -> str:
    h, rem = divmod(int(sec), 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def write_feed(episodes: list[dict], out_dir: Path, cfg: AppConfig) -> None:
    from xml.sax.saxutils import escape

    out_dir = Path(out_dir)
    pub = cfg.publish
    base = pub["base_url"].rstrip("/")
    ordered = sorted(episodes, key=_ep_key, reverse=True)
    e = lambda x: escape(str(x), {'"': "&quot;"})
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">',
        "<channel>",
        f"<title>{e(pub['show_title'])}</title>",
        f"<link>{e(base)}/</link>",
        f"<description>{e(pub.get('show_description', pub['show_title']))}</description>",
        f"<language>{e(pub.get('language', 'zh-cn'))}</language>",
        f"<itunes:author>{e(pub.get('author', pub['show_title']))}</itunes:author>",
        "<itunes:explicit>no</itunes:explicit>",
        f'<itunes:image href="{e(base)}/cover.jpg"/>',
    ]
    for ep in ordered:
        hour = 6 if ep.get("slot") == "am" else 18
        y, m, d = (int(x) for x in ep["date"].split("-"))
        pub_dt = datetime(y, m, d, hour, 0, 0, tzinfo=CST)
        url = f"{base}/episodes/{ep['id']}.mp3"
        desc = ep.get("description", "")
        parts += [
            "<item>",
            f"<title>{e(ep['title'])}</title>",
            f"<link>{e(url)}</link>",
            f'<guid isPermaLink="false">{e(url)}</guid>',
            f"<pubDate>{e(format_datetime(pub_dt))}</pubDate>",
            f"<description>{e(desc)}</description>",
            f'<enclosure url="{e(url)}" length="{int(ep.get("size", 0))}" type="audio/mpeg"/>',
            f"<itunes:duration>{int(ep.get('duration_sec', 0))}</itunes:duration>",
            f"<itunes:summary>{e(desc)}</itunes:summary>",
            "</item>",
        ]
    parts += ["</channel>", "</rss>", ""]
    (out_dir / "feed.xml").write_text("\n".join(parts), encoding="utf-8")


def write_index_html(out_dir: Path, template_path: Path) -> None:
    shutil.copyfile(template_path, Path(out_dir) / "index.html")


def list_episode_ids(out_dir: Path) -> list[str]:
    ep_dir = Path(out_dir) / "episodes"
    if not ep_dir.exists():
        return []
    ids = [p.stem for p in ep_dir.glob("*.mp3")]
    return sorted(ids, key=lambda i: (i.rsplit("-", 1)[0], i.rsplit("-", 1)[-1]), reverse=True)


def prune_episodes(out_dir: Path, keep: int) -> list[str]:
    out_dir = Path(out_dir)
    ids = list_episode_ids(out_dir)
    keep_ids = set(ids[:keep])
    ep_dir = out_dir / "episodes"
    for p in list(ep_dir.glob("*.mp3")) + list(ep_dir.glob("*.json")):
        ep_id = p.stem
        if ep_id not in keep_ids:
            p.unlink()
    return ids[:keep]


def _git(args: list[str], cwd: Path, check: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.run(["git"] + args, cwd=str(cwd), capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr.strip()[:400]}")
    return proc


def _origin_url(repo_dir: Path) -> str:
    proc = _git(["remote", "get-url", "origin"], repo_dir)
    return proc.stdout.strip()


def sync_from_gh_pages(out_dir: Path, repo_dir: Path, cfg: AppConfig) -> bool:
    """Copy the existing gh-pages snapshot into out_dir. Returns False if branch absent."""
    branch = cfg.publish.get("gh_pages_branch", "gh-pages")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    url = _origin_url(Path(repo_dir))
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        _git(["init", "-q"], tmp_path)
        _git(["remote", "add", "origin", url], tmp_path)
        fetch = _git(["fetch", "--depth", "1", "origin", branch], tmp_path, check=False)
        if fetch.returncode != 0:
            return False
        _git(["checkout", "-q", "FETCH_HEAD"], tmp_path)
        for entry in tmp_path.iterdir():
            if entry.name == ".git":
                continue
            dest = out_dir / entry.name
            if entry.is_dir():
                shutil.copytree(entry, dest, dirs_exist_ok=True)
            else:
                shutil.copy2(entry, dest)
    return True


def publish_gh_pages(out_dir: Path, cfg: AppConfig, repo_dir: Path,
                     date_label: str = "") -> None:
    branch = cfg.publish.get("gh_pages_branch", "gh-pages")
    out_dir = Path(out_dir)
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")
    url = _origin_url(Path(repo_dir))
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        _git(["init", "-q"], tmp_path)
        _git(["checkout", "-q", "--orphan", branch], tmp_path)
        for entry in out_dir.iterdir():
            dest = tmp_path / entry.name
            if entry.is_dir():
                shutil.copytree(entry, dest)
            else:
                shutil.copy2(entry, dest)
        _git(["add", "-A"], tmp_path)
        _git(["-c", "user.name=AI Pod Bot", "-c", "user.email=bot@localhost",
              "commit", "-q", "-m", f"publish {date_label}".strip()], tmp_path)
        _git(["remote", "add", "origin", url], tmp_path)
        last_err = ""
        for attempt in range(2):
            push = _git(["push", "--force", "origin", f"HEAD:refs/heads/{branch}"],
                        tmp_path, check=False)
            if push.returncode == 0:
                return
            last_err = push.stderr
            time.sleep(2)
        raise RuntimeError(f"git push gh-pages failed: {last_err[:400]}")
