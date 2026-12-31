from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pipeline.models import Item

TRACKING_PARAMS = {"utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
                   "fbclid", "gclid", "ref", "spm", "from"}
_PUNCT_RE = re.compile(r"[\s\W_]+", re.UNICODE)


def canonical_url(url: str) -> str:
    parts = urlsplit(url.strip())
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=False)
             if k.lower() not in TRACKING_PARAMS and not k.lower().startswith("utm_")]
    path = parts.path.rstrip("/") or "/"
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path,
                       urlencode(sorted(query)), ""))


def _normalize_title(s: str) -> str:
    return _PUNCT_RE.sub("", s.lower())


def _bigrams(s: str) -> set[str]:
    if len(s) < 2:
        return {s} if s else set()
    return {s[i:i + 2] for i in range(len(s) - 1)}


def title_similarity(a: str, b: str) -> float:
    na, nb = _normalize_title(a), _normalize_title(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    ba, bb = _bigrams(na), _bigrams(nb)
    union = ba | bb
    return len(ba & bb) / len(union) if union else 0.0


def dedup_items(items: list[Item], threshold: float = 0.6) -> list[Item]:
    kept: list[Item] = []
    seen_urls: set[tuple[str, str]] = set()
    for item in items:
        cu = canonical_url(item.url)
        key = (item.section, cu)
        if key in seen_urls:
            continue
        duplicate = None
        for k in kept:
            if k.section != item.section:
                continue
            if title_similarity(k.title, item.title) >= threshold:
                duplicate = k
                break
        if duplicate is not None:
            if len(item.content) > len(duplicate.content):
                duplicate.content = item.content
            if len(item.snippet) > len(duplicate.snippet):
                duplicate.snippet = item.snippet
            continue
        seen_urls.add(key)
        kept.append(item)
    return kept
