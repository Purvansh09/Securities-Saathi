"""Phase 4 step 5a: fetch company headlines from the GDELT Project's DOC 2.0 API.

    python -m jobs.news                    # nightly: this week so far (and last week, if unfinished)
    python -m jobs.news --backfill-days 182  # one-off history (slow: ~1 min per stock-week, resumable)

Source and terms (checked 2026-12-07): https://www.gdeltproject.org/about.html grants
"unlimited and unrestricted use for any academic, commercial, or governmental use of any kind"
with a citation, which the app shows next to every headline. Google News RSS was rejected because
its feed limits use to "a personal feed reader for personal, non-commercial use".

Rate limit and speed: responses take 30-45 s, and the API answers 429 "Please limit requests to one every 5 seconds", so requests are
strictly sequential, at least REQUEST_GAP seconds apart, with a long back-off on 429. Each query
returns at most 250 articles, so history is fetched in weekly windows (a window that returns 250
was probably truncated; that is logged as articles_seen = 250).

News universe: stocks only (an ETF or fund has no company news): anything held, plus the Nifty 50.
Relevance: GDELT matches the company name anywhere in the article, so only articles whose HEADLINE
names the company are kept. Stored: headline, publisher domain, URL, time. Never article text.

Known limitation: companies whose name is an ordinary word (e.g. "Eternal", "Titan") match some
unrelated headlines; the headline filter is case-sensitive, which removes most but not all.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import ssl
import sys
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

import httpx

from jobs._backend import connect
from app.services.securities_sync import fetch, sources
from app.services.securities_sync.jobs import today_ist

API = "https://api.gdeltproject.org/api/v2/doc/doc"
NIFTY50_LIST = "https://nsearchives.nseindia.com/content/indices/ind_nifty50list.csv"
REQUEST_GAP = 7.0  # seconds between requests (the API asks for >= 5)
BACKOFF_429 = 45.0
MAX_RECORDS = 250

_SUFFIXES = re.compile(r"\s*\b(limited|ltd\.?|ltd|pvt\.?|private|plc|inc\.?|co\.)\s*$", re.I)


# --- Pure helpers -------------------------------------------------------------------------------


def clean_name(name: str) -> str:
    """'HDFC Bank Limited' -> 'HDFC Bank'. Repeated, since names like 'X Company Ltd.' exist."""
    out = name.strip()
    while True:
        new = _SUFFIXES.sub("", out).strip(" ,.")
        if new == out:
            return out
        out = new


def clean_title(title: str) -> str:
    """GDELT tokenises punctuation: 'Sensex , Nifty extend losses' / 'Rate - hike fears'."""
    t = re.sub(r"\s+([,.:;!?%)'’])", r"\1", title)
    t = re.sub(r"([(‘])\s+", r"\1", t)
    t = re.sub(r"(?<=[a-z]) - (?=[a-z])", "-", t)
    t = re.sub(r"(?<=\d)([,.]) (?=\d)", r"\1", t)  # 'Rs 1, 000 crore' / '9. 25%' (numbers only)
    return re.sub(r"\s{2,}", " ", t).strip()


def headline_matches(title: str, name: str, symbol: str | None) -> bool:
    """Does the headline name the company? Case-sensitive whole-phrase match on the cleaned name,
    or on the ticker symbol when it's at least 3 letters (e.g. 'TCS', 'HDFCBANK')."""
    if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", title):
        return True
    return bool(symbol and len(symbol) >= 3 and re.search(rf"(?<!\w){re.escape(symbol)}(?!\w)", title))


@dataclass(frozen=True)
class Article:
    url: str
    title: str
    domain: str | None
    seen_at: datetime


def parse_articles(payload: dict) -> list[Article]:
    out = []
    for a in payload.get("articles", []) or []:
        try:
            seen = datetime.strptime(a["seendate"], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        except (KeyError, ValueError):
            continue
        if a.get("url") and a.get("title"):
            out.append(Article(a["url"], clean_title(a["title"]), a.get("domain"), seen))
    return out


def week_windows(start: date, end: date) -> list[tuple[date, date]]:
    """Monday-to-Sunday windows covering start..end. Only the last is clipped (to end): the first
    always starts on a Monday, so a finished week has the same key on every run and is skipped."""
    d = start - timedelta(days=start.weekday())
    out = []
    while d <= end:
        out.append((d, min(d + timedelta(days=6), end)))
        d += timedelta(days=7)
    return out


def query_for(name: str) -> str:
    return f'"{name}" sourcecountry:india sourcelang:english'


# --- Fetching -----------------------------------------------------------------------------------


class Gdelt:
    """Sequential client that never sends requests closer than REQUEST_GAP seconds apart."""

    def __init__(self, client: httpx.AsyncClient):
        self.client = client
        self.last = 0.0
        self.requests = 0
        self.refused = 0  # 429 answers

    async def articles(self, name: str, start: date, end: date) -> list[Article]:
        params = {
            "query": query_for(name),
            "mode": "artlist",
            "format": "json",
            "sort": "datedesc",
            "maxrecords": str(MAX_RECORDS),
            "startdatetime": f"{start:%Y%m%d}000000",
            "enddatetime": f"{end:%Y%m%d}235959",
        }
        for attempt in range(5):
            wait = self.last + REQUEST_GAP - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            self.last = time.monotonic()
            self.requests += 1
            try:
                resp = await self.client.get(API, params=params)
            except httpx.TransportError:
                await asyncio.sleep(10 * (attempt + 1))
                continue
            if resp.status_code == 429:
                self.refused += 1
                await asyncio.sleep(BACKOFF_429)
                continue
            resp.raise_for_status()
            text = resp.text.strip()
            if not text or not text.startswith("{"):
                return []  # GDELT answers an empty result with an empty body
            return parse_articles(json.loads(text))
        raise httpx.HTTPError(f"GDELT kept refusing {name} {start}..{end}")


async def news_universe(conn, client: httpx.AsyncClient, warnings: list[str]) -> list[dict]:
    nifty50: set[str] = set()
    try:
        nifty50 = set(sources.parse_nifty500_sectors(await fetch.fetch_text(client, NIFTY50_LIST)))  # same file layout
    except (httpx.HTTPError, sources.SourceFormatError) as exc:
        warnings.append(f"Nifty 50 list unavailable, held stocks only: {exc}")
    rows = await conn.fetch(
        """
        select s.id, s.isin, s.symbol, s.name from public.securities s
        where s.type = 'STOCK' and s.is_active
          and (s.isin = any($1::text[]) or exists (select 1 from public.transactions t where t.security_id = s.id))
        order by s.name
        """,
        sorted(nifty50),
    )
    return [dict(r) for r in rows]


async def run(backfill_days: int, limit: int | None) -> dict:
    started = time.monotonic()
    warnings: list[str] = []
    today = today_ist()
    start = today - timedelta(days=backfill_days)
    windows = week_windows(start, today)
    totals = {"queries": 0, "skipped_windows": 0, "articles_seen": 0, "kept": 0, "new": 0, "truncated_windows": 0}
    # A short-lived connection for each step: the fetch spends hours waiting on GDELT, and the
    # database pooler closes connections that sit idle that long.
    conn = await connect()
    try:
        async with fetch.make_client() as nse_client:
            universe = await news_universe(conn, nse_client, warnings)
        done = {
            (r["security_id"], r["window_start"], r["window_end"])
            for r in await conn.fetch("select security_id, window_start, window_end from public.news_fetches")
        }
    finally:
        await conn.close()
    if limit:
        universe = universe[:limit]
    print(f"news: {len(universe)} stocks x {len(windows)} weekly windows", file=sys.stderr)
    async with httpx.AsyncClient(
        timeout=120, verify=ssl.create_default_context(), headers={"User-Agent": "SecuritiesSaathi/0.1 (student project)"}
    ) as client:
        gd = Gdelt(client)
        # Newest week first, across every stock: if a long backfill is interrupted, all stocks
        # still have the same recent coverage (and a re-run resumes where it stopped).
        names = {sec["id"]: clean_name(sec["name"]) for sec in universe}
        for k, (w0, w1) in enumerate(reversed(windows), 1):
            complete = w1 == w0 + timedelta(days=6) and w1 < today - timedelta(days=1)
            for sec in universe:
                name = names[sec["id"]]
                # A finished week never changes; GDELT can lag a day, so the week only counts as
                # done when it was fetched after it ended. The current week is always refetched.
                if complete and (sec["id"], w0, w1) in done:
                    totals["skipped_windows"] += 1
                    continue
                try:
                    arts = await gd.articles(name, w0, w1)
                except httpx.HTTPError as exc:
                    warnings.append(f"{name} {w0}..{w1}: {exc} (re-run to retry)")
                    continue
                kept = [a for a in arts if headline_matches(a.title, name, sec["symbol"])]
                totals["queries"] += 1
                totals["articles_seen"] += len(arts)
                totals["kept"] += len(kept)
                totals["truncated_windows"] += len(arts) >= MAX_RECORDS
                await _store(sec["id"], w0, w1, arts, kept)
            print(f"  week {k}/{len(windows)} ({w0}..{w1}) done, {gd.requests} requests, {gd.refused} refused (429)", file=sys.stderr)
    totals["refused_429"] = gd.refused
    conn = await connect()
    try:
        totals["new"] = await conn.fetchval(
            "select count(*) from public.news_items where fetched_at >= now() - make_interval(secs => $1)",
            time.monotonic() - started + 5,
        )
    finally:
        await conn.close()
    return {
        "job": "news", "provider": "GDELT DOC 2.0", "window": [start.isoformat(), today.isoformat()],
        "stocks": len(universe), **totals, "warnings": warnings, "seconds": round(time.monotonic() - started, 1),
    }


async def _store(security_id, w0: date, w1: date, arts: list[Article], kept: list[Article]) -> None:
    conn = await connect()
    try:
        async with conn.transaction():
            if kept:
                await conn.executemany(
                    """
                    insert into public.news_items (security_id, url, title, source_domain, published_at)
                    values ($1, $2, $3, $4, $5)
                    on conflict (security_id, url) do nothing
                    """,
                    [(security_id, a.url, a.title, a.domain, a.seen_at) for a in kept],
                )
            await conn.execute(
                """
                insert into public.news_fetches (security_id, window_start, window_end, articles_seen, kept)
                values ($1, $2, $3, $4, $5)
                on conflict (security_id, window_start, window_end)
                do update set articles_seen = excluded.articles_seen, kept = excluded.kept, fetched_at = now()
                """,
                security_id, w0, w1, len(arts), len(kept),
            )
    finally:
        await conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m jobs.news")
    parser.add_argument("--backfill-days", type=int, default=1, help="how far back to fetch (default: 1, the nightly run)")
    parser.add_argument("--limit", type=int, help="only the first N stocks (testing)")
    args = parser.parse_args()
    try:
        print(json.dumps(asyncio.run(run(args.backfill_days, args.limit)), indent=2, default=str))
    except Exception as exc:  # noqa: BLE001
        print(f"FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
