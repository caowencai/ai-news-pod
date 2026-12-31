from __future__ import annotations

import html
import logging
import re
import time
from datetime import datetime, timezone
from urllib.parse import quote

import feedparser
import httpx

from pipeline.dedup import dedup_items
from pipeline.models import Item, SectionConfig

log = logging.getLogger(__name__)

UA = "Mozilla/5.0 (compatible; AIPodBot/1.0)"
_TAG_RE = re.compile(r"<[^>]+>")


class FetchError(Exception):
    pass


def build_gn_url(query: dict) -> str:
    q = quote(query["q"])
    if query.get("lang", "zh") == "en":
        return f"https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"
    return f"https://news.google.com/rss/search?q={q}&hl=zh-CN&gl=CN&ceid=CN:zh-Hans"


def _clean_html(text: str) -> str:
    return html.unescape(_TAG_RE.sub(" ", text or "")).strip()


def _to_utc(struct_time) -> datetime | None:
    if not struct_time:
        return None
    try:
        return datetime(*struct_time[:6], tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def in_window(published: datetime | None, start: datetime, end: datetime,
              tolerance_minutes: int = 60) -> bool:
    if published is None:
        return False
    if published.tzinfo is None:
        published = published.replace(tzinfo=timezone.utc)
    tol = tolerance_minutes * 60
    ts = published.timestamp()
    return (start.timestamp() - tol) <= ts <= (end.timestamp() + tol)


def parse_feed(xml: bytes | str, source_name: str, section: str) -> list[Item]:
    feed = feedparser.parse(xml)
    items: list[Item] = []
    for entry in feed.entries:
        title = (entry.get("title") or "").strip()
        link = (entry.get("link") or "").strip()
        published = _to_utc(entry.get("published_parsed") or entry.get("updated_parsed"))
        if not title or not link or published is None:
            continue
        src_obj = entry.get("source")
        src = source_name
        if isinstance(src_obj, dict) and src_obj.get("title"):
            src = src_obj["title"]
        snippet = _clean_html(entry.get("summary") or entry.get("description") or "")[:300]
        items.append(Item(section=section, title=title, url=link, source=src,
                          published=published, snippet=snippet))
    return items


def fetch_feed(url: str, timeout: float = 15) -> bytes:
    last_err: Exception | None = None
    for attempt in range(2):
        try:
            resp = httpx.get(url, headers={"User-Agent": UA}, timeout=timeout,
                             follow_redirects=True)
            resp.raise_for_status()
            return resp.content
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            if attempt == 0:
                time.sleep(1)
    raise FetchError(f"fetch failed {url}: {last_err}") from last_err


def fetch_section(section: SectionConfig, start: datetime, end: datetime,
                  tolerance_minutes: int = 60, *, fetch=fetch_feed, logger=log) -> list[Item]:
    collected: list[Item] = []
    targets: list[tuple[str, str, str]] = []
    for q in section.queries:
        targets.append(("query", build_gn_url(q), "Google News"))
    for f in section.feeds:
        targets.append(("feed", f["url"], f.get("name", f["url"])))
    for kind, url, name in targets:
        try:
            raw = fetch(url)
            items = parse_feed(raw, name, section.id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("source failed [%s] %s: %s", section.id, url, exc)
            continue
        n_before = len(items)
        items = [it for it in items if in_window(it.published, start, end, tolerance_minutes)]
        logger.info("source [%s] %s: %d fetched, %d in window",
                    section.id, name, n_before, len(items))
        collected.extend(items)
    return dedup_items(collected)


def enrich_content(item: Item, timeout: float = 10) -> None:
    try:
        import trafilatura
        resp = httpx.get(item.url, headers={"User-Agent": UA}, timeout=timeout,
                         follow_redirects=True)
        resp.raise_for_status()
        text = trafilatura.extract(resp.text, include_comments=False) or ""
        item.content = text.strip()[:800]
    except Exception:  # noqa: BLE001
        return
