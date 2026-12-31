"""IT桔子 投资事件抓取（Playwright）。

无登录状态下页面只展示最新几条且切换行业可能弹出登录框；提供 ITJUZI_COOKIE
环境变量（浏览器 Cookie 字符串）可提高可见条数。任何失败都只记录告警并返回
已有结果，不影响其他新闻源。
"""
from __future__ import annotations

import glob
import logging
import os
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from pipeline.fetch import in_window
from pipeline.models import Item

log = logging.getLogger(__name__)
CST = ZoneInfo("Asia/Shanghai")

DEFAULT_URL = ("https://www.itjuzi.com/investevent?location=in"
               "&located=%E5%9B%BD%E5%86%85&type=1")

ROWS_JS = r"""
() => {
  const out = [];
  const rows = [...document.querySelectorAll('tr')];
  for (const tr of rows) {
    const cells = [...tr.querySelectorAll('td')].map(td => td.innerText.trim());
    if (cells.length < 6) continue;
    const a = tr.querySelector('a[href*="/investevent/"]');
    out.push({cells: cells, url: a ? a.href : ''});
  }
  return out;
}
"""

CLICK_JS = r"""
(label) => {
  const spans = [...document.querySelectorAll('span.screen-radio')];
  const el = spans.find(s => s.textContent.trim() === label);
  if (!el) return false;
  const lab = el.closest('label');
  const input = lab ? lab.querySelector('input') : null;
  if (input) input.click(); else el.click();
  return true;
}
"""


def date_to_published(date_str: str) -> datetime | None:
    m = re.match(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", date_str or "")
    if not m:
        return None
    try:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        # Use 18:00 CST so a dated deal falls in both the same-day pm window
        # and the next-morning am window (with the 60-minute tolerance).
        return datetime(y, mo, d, 18, 0, 0, tzinfo=CST)
    except ValueError:
        return None


_DATE_RE = re.compile(r"^\d{4}[-/.]\d{1,2}[-/.]\d{1,2}")


def parsed_row_to_dict(cells: list[str], url: str) -> dict:
    # Table columns: 时间 | 公司名(简介) | 行业 | 轮次 | 金额 | 投资方 | 最新估值 | 详情
    # The Element UI table has a leading checkbox column; drop it when present.
    c = [x.strip() for x in cells]
    if len(c) >= 8 and not _DATE_RE.match(c[0]) and _DATE_RE.match(c[1]):
        c = c[1:]
    c = c + [""] * 8
    company_raw = c[1]
    lines = [x.strip() for x in company_raw.split("\n") if x.strip()]
    company = lines[0] if lines else company_raw
    desc = " ".join(lines[1:]) if len(lines) > 1 else ""
    return {
        "date": c[0],
        "company": company,
        "desc": desc,
        "industry": c[2],
        "round": c[3],
        "amount": c[4],
        "investors": "，".join(x for x in c[5].splitlines() if x.strip()),
        "valuation": c[6],
        "url": url,
    }


def row_to_item(row: dict, start: datetime, end: datetime,
                tolerance_minutes: int = 60) -> Item | None:
    company = (row.get("company") or "").strip()
    if not company or company in ("公司名", "时间"):
        return None
    published = date_to_published(row.get("date", ""))
    if not in_window(published, start, end, tolerance_minutes):
        return None
    rnd = row.get("round") or "融资"
    amount = row.get("amount") or ""
    title = f"{company}完成{rnd}"
    if amount and amount not in ("未透露", "未披露"):
        title += f"，金额{amount}"
    parts = []
    if row.get("desc"):
        parts.append(row["desc"])
    parts.append(f"行业：{row.get('industry') or '未知'}")
    parts.append(f"轮次：{rnd}")
    parts.append(f"金额：{amount or '未透露'}")
    if row.get("investors"):
        parts.append(f"投资方：{row['investors']}")
    if row.get("valuation"):
        parts.append(f"最新估值：{row['valuation']}")
    snippet = "；".join(parts)[:300]
    url = row.get("url") or "https://www.itjuzi.com/investevent"
    return Item(section="funding", title=title, url=url, source="IT桔子",
                published=published, snippet=snippet)


def _find_chromium() -> str | None:
    env = os.environ.get("ITJUZI_CHROMIUM")
    if env and Path(env).exists():
        return env
    patterns = [
        str(Path.home() / ".cache/ms-playwright/chromium-*/chrome-linux*/chrome"),
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
        "/usr/bin/google-chrome",
    ]
    for pat in patterns:
        found = sorted(glob.glob(pat))
        if found:
            return found[-1]
    return None


def _scrape_rows(industries: list[str], url: str = DEFAULT_URL,
                 timeout_ms: int = 20000) -> list[dict]:
    from playwright.sync_api import sync_playwright

    ua = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
    executable = _find_chromium()
    headless = not bool(os.environ.get("DISPLAY"))
    cookie = os.environ.get("ITJUZI_COOKIE", "").strip()
    results: list[dict] = []
    with sync_playwright() as p:
        launch_kwargs = {
            "headless": headless,
            "args": ["--no-sandbox", "--disable-blink-features=AutomationControlled"],
        }
        if executable:
            launch_kwargs["executable_path"] = executable
        browser = p.chromium.launch(**launch_kwargs)
        try:
            ctx = browser.new_context(user_agent=ua, locale="zh-CN",
                                      viewport={"width": 1366, "height": 1000})
            if cookie:
                cookies = []
                for part in cookie.split(";"):
                    if "=" in part:
                        k, v = part.split("=", 1)
                        cookies.append({"name": k.strip(), "value": v.strip(),
                                        "domain": ".itjuzi.com", "path": "/"})
                if cookies:
                    ctx.add_cookies(cookies)
            page = ctx.new_page()
            loaded = False
            # Warm up on the homepage first: the anti-bot challenge sets cookies
            # there, after which the list page usually renders directly.
            try:
                page.goto("https://www.itjuzi.com/", timeout=30000, wait_until="domcontentloaded")
                page.wait_for_timeout(4000)
            except Exception as exc:  # noqa: BLE001
                log.info("itjuzi homepage warm-up failed: %s", exc)
            for nav_attempt in range(3):
                try:
                    resp = page.goto(url, timeout=45000, wait_until="domcontentloaded")
                    status = resp.status if resp is not None else None
                    try:
                        page.wait_for_function(
                            "document.body && document.body.innerText.includes('条投资事件')",
                            timeout=timeout_ms)
                        loaded = True
                        break
                    except Exception:
                        body_len = page.evaluate("document.body ? document.body.innerText.length : 0")
                        log.warning("itjuzi load attempt %d: status=%s title=%r body_len=%s",
                                    nav_attempt + 1, status, page.title(), body_len)
                        page.wait_for_timeout(3000)
                except Exception as exc:  # noqa: BLE001
                    log.warning("itjuzi load attempt %d failed: %s", nav_attempt + 1, exc)
                    page.wait_for_timeout(2000)
            if not loaded:
                log.warning("itjuzi list did not load; skipping IT桔子 this run")
                return results
            page.wait_for_timeout(1500)  # let hydration finish
            for industry in industries:
                try:
                    if industry:
                        clicked = page.evaluate(CLICK_JS, industry)
                        if clicked:
                            page.wait_for_timeout(2500)
                        else:
                            log.info("itjuzi industry label not found: %s", industry)
                    raw_rows = page.evaluate(ROWS_JS) or []
                    n = 0
                    for r in raw_rows:
                        d = parsed_row_to_dict(r.get("cells", []), r.get("url", ""))
                        if d["company"] and d["company"] not in ("公司名",):
                            results.append(d)
                            n += 1
                    log.info("itjuzi [%s]: %d rows", industry or "全部", n)
                except Exception as exc:  # noqa: BLE001
                    log.warning("itjuzi industry %s failed: %s", industry, exc)
        finally:
            browser.close()
    return results


def fetch_itjuzi(cfg: dict, start: datetime, end: datetime,
                 tolerance_minutes: int = 60, *, scrape=None, log=log) -> list[Item]:
    if not cfg.get("enabled", False):
        return []
    industries = cfg.get("industries") or [""]
    url = cfg.get("url", DEFAULT_URL)
    scrape = scrape or _scrape_rows
    try:
        rows = scrape(industries, url)
    except Exception as exc:  # noqa: BLE001
        log.warning("itjuzi scrape failed: %s", exc)
        return []
    items: list[Item] = []
    seen: set[tuple] = set()
    for row in rows:
        item = row_to_item(row, start, end, tolerance_minutes)
        if item is None:
            continue
        key = (row.get("company"), row.get("date"), row.get("round"))
        if key in seen:
            continue
        seen.add(key)
        items.append(item)
    max_items = int(cfg.get("max_items", 50))
    return items[:max_items]
