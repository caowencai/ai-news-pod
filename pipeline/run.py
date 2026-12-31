from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from pipeline.config import CST, episode_id_for, load_config, window_for
from pipeline.fetch import enrich_content, fetch_feed, fetch_section
from pipeline.itjuzi import fetch_itjuzi
from pipeline.llm import LLMClient, LLMError
from pipeline.models import AppConfig, SelectedItem
from pipeline.publish import (episode_to_dict, estimate_chapters, prune_episodes,
                              publish_gh_pages, sync_from_gh_pages, write_episodes_json,
                              write_feed, write_index_html)
from pipeline.script import SECTION_ORDER, build_script
from pipeline.select import select_items
from pipeline.state import load_recent, update_recent
from pipeline.tts import build_audio, synth_text

log = logging.getLogger("pipeline.run")
PROMPTS_DIR = Path("pipeline/prompts")
WEB_DIR = Path("web")


def _load_dotenv(path: Path = Path(".env")) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())


def _write_summary(text: str, work_dir: Path) -> None:
    work_dir.mkdir(parents=True, exist_ok=True)
    (work_dir / "run_summary.md").write_text(text, encoding="utf-8")
    step_summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if step_summary:
        try:
            with open(step_summary, "a", encoding="utf-8") as fh:
                fh.write(text + "\n")
        except OSError:
            pass


def run_pipeline(cfg: AppConfig, date: str, slot: str, out_dir: Path, work_dir: Path,
                 *, publish: bool = True, skip_tts: bool = False, llm=None,
                 repo_dir: Path | None = None, state_path: Path | None = None,
                 fetch=fetch_feed, enrich=True, synth=None, log=log) -> int:
    out_dir = Path(out_dir)
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    episode_id = f"{date}-{slot}"
    now = datetime.now(timezone.utc)
    summary: list[str] = [f"# {episode_id} 运行摘要", ""]

    if llm is None:
        llm = LLMClient(cfg.llm)

    try:
        hours = int(cfg.window.get("hours", 12))
        tol = int(cfg.window.get("tolerance_minutes", 60))
        start, end = window_for(date, slot, hours)
        recent = load_recent(state_path, now, cfg.publish.get("recent_days", 3)) \
            if state_path else []
        logging.getLogger("pipeline.fetch").setLevel(logging.WARNING)

        selected: dict[str, list[SelectedItem]] = {}
        for sid in SECTION_ORDER:
            sec = cfg.sections[sid]
            try:
                items = fetch_section(sec, start, end, tol, fetch=fetch, logger=log)
            except Exception as exc:  # noqa: BLE001
                log.warning("fetch failed for %s: %s", sid, exc)
                summary.append(f"- {sid}: 抓取失败 {exc}")
                selected[sid] = []
                continue
            if sid == "funding" and cfg.itjuzi.get("enabled"):
                try:
                    jz = fetch_itjuzi(cfg.itjuzi, start, end, tol, log=log)
                    if jz:
                        from pipeline.dedup import dedup_items
                        items = dedup_items(items + jz)
                        summary.append(f"- funding: IT桔子补充 {len(jz)} 条")
                    else:
                        summary.append("- funding: IT桔子本次无新增/抓取失败")
                except Exception as exc:  # noqa: BLE001
                    log.warning("itjuzi failed: %s", exc)
                    summary.append(f"- funding: IT桔子失败 {exc}")
            if enrich and items:
                top = items[:10]
                with ThreadPoolExecutor(max_workers=4) as pool:
                    list(pool.map(enrich_content, top))
            try:
                chosen = select_items(sec, items, recent, llm, PROMPTS_DIR)
            except Exception as exc:  # noqa: BLE001
                log.warning("select failed for %s: %s", sid, exc)
                summary.append(f"- {sid}: 筛选失败 {exc}（候选 {len(items)} 条）")
                selected[sid] = []
                continue
            selected[sid] = chosen
            summary.append(f"- {sid}: 候选 {len(items)} 条，入选 {len(chosen)} 条")

        flat = [it for sid in SECTION_ORDER for it in selected.get(sid, [])]
        if not flat:
            summary.append("")
            summary.append("总入选 0 条，本次不生成、不发布。")
            _write_summary("\n".join(summary), work_dir)
            return 2

        script = build_script(episode_id, date, slot, selected, cfg, llm, PROMPTS_DIR, log)
        (work_dir / "script.json").write_text(json.dumps({
            "episode_id": episode_id, "title": script.title,
            "description": script.description,
            "segments": [{"speaker": s.speaker, "section": s.section, "text": s.text}
                         for s in script.segments],
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        summary.append(f"- 口播稿：{sum(len(s.text) for s in script.segments)} 字，"
                       f"{len(script.segments)} 段")

        if skip_tts:
            summary.append("- --skip-tts：跳过合成与发布。")
            _write_summary("\n".join(summary), work_dir)
            return 0

        if publish and repo_dir is not None and state_path is not None:
            try:
                synced = sync_from_gh_pages(out_dir, repo_dir, cfg)
                summary.append(f"- 同步旧发布物: {'成功' if synced else '无 gh-pages 分支'}")
            except Exception as exc:  # noqa: BLE001
                log.warning("sync from gh-pages failed: %s", exc)

        ep_audio = out_dir / "episodes" / f"{episode_id}.mp3"
        ep_audio.parent.mkdir(parents=True, exist_ok=True)
        duration = build_audio(script.segments, ep_audio, cfg, work_dir / "tts",
                               synth=synth or synth_text, log=log)
        size = ep_audio.stat().st_size
        chapters = estimate_chapters(script, duration, cfg)
        ep = episode_to_dict(script, f"episodes/{episode_id}.mp3", duration, size, chapters)
        summary.append(f"- 音频：{duration:.0f} 秒，{size / 1e6:.1f} MB")

        # Write this episode's JSON before pruning so prune keeps only recent ones.
        ep_meta_path = out_dir / "episodes" / f"{episode_id}.json"
        ep_meta_path.write_text(json.dumps(ep, ensure_ascii=False, indent=2), encoding="utf-8")
        keep = int(cfg.publish.get("keep_episodes", 8))
        kept_ids = prune_episodes(out_dir, keep)
        episodes: list[dict] = []
        for eid in kept_ids:
            meta = out_dir / "episodes" / f"{eid}.json"
            try:
                episodes.append(json.loads(meta.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
        write_episodes_json(episodes, out_dir, cfg)
        write_feed(episodes, out_dir, cfg)
        cover = WEB_DIR / "cover.jpg"
        if cover.exists():
            shutil.copyfile(cover, out_dir / "cover.jpg")
        write_index_html(out_dir, WEB_DIR / "index.html")

        if publish:
            if repo_dir is None:
                summary.append("- 发布跳过：未提供 repo_dir")
            else:
                publish_gh_pages(out_dir, cfg, repo_dir, date_label=episode_id)
                summary.append(f"- 已发布到 gh-pages（{episode_id}）")
        if state_path is not None:
            update_recent(state_path, episode_id, date, flat, now,
                          cfg.publish.get("recent_days", 3))
        summary.append(f"- 来源清单：{len(script.sources)} 条")
        _write_summary("\n".join(summary), work_dir)
        return 0
    except Exception as exc:  # noqa: BLE001
        log.exception("pipeline failed")
        summary.append(f"- 失败：{type(exc).__name__}: {exc}")
        _write_summary("\n".join(summary), work_dir)
        return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AI 早晚报 pipeline")
    parser.add_argument("--date", help="YYYY-MM-DD (default: today in Asia/Shanghai)")
    parser.add_argument("--slot", choices=["am", "pm"], help="am=06:00, pm=18:00 CST")
    parser.add_argument("--config", default="pipeline/config/sources.yaml")
    parser.add_argument("--out-dir", default="dist")
    parser.add_argument("--work-dir", default="work")
    parser.add_argument("--no-publish", action="store_true")
    parser.add_argument("--skip-tts", action="store_true")
    parser.add_argument("--state", default="state/recent.json")
    parser.add_argument("--repo-dir", default=".")
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args(argv)

    logging.basicConfig(level=getattr(logging, args.log_level.upper(), logging.INFO),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    _load_dotenv()
    cfg = load_config(args.config)
    now_local = datetime.now(CST)
    date, slot = episode_id_for(now_local)
    if args.date:
        date = args.date
    if args.slot:
        slot = args.slot

    try:
        llm = LLMClient(cfg.llm)
    except LLMError as exc:
        print(f"错误：{exc}（本地请设置 DEEPSEEK_API_KEY 或写入 .env）", file=sys.stderr)
        return 1

    publish = not args.no_publish
    return run_pipeline(cfg, date, slot, Path(args.out_dir), Path(args.work_dir),
                        publish=publish, skip_tts=args.skip_tts, llm=llm,
                        repo_dir=Path(args.repo_dir),
                        state_path=Path(args.state), log=log)


if __name__ == "__main__":
    raise SystemExit(main())
