"""Phase 4 step 1: backfill ~2 years of daily prices for the insights universe, plus the Nifty 50.

    python -m jobs.prices_backfill                 # default window: same as the daily prune keeps
    python -m jobs.prices_backfill --start 2025-01-01 --end 2025-03-31
    python -m jobs.prices_backfill --no-mf         # skip mutual-fund NAV history
    python -m jobs.prices_backfill --flags-only    # recompute price_flags from what's stored

Sources (all verified 2026-12-07): NSE UDiFF bhavcopy archives (one file per trading day; the
format goes back to mid-2024, which covers the window), NSE `ind_close_all_DDMMYYYY.csv` for the
index, AMFI's NAV history report for held mutual funds (fetched per fund house). BSE files are only
downloaded if a held security trades on BSE alone.

Which securities: public.insights_universe() in Postgres, the one definition shared with the
daily prune. Safe to re-run: writes are upserts, and days already loaded are skipped.

Prices are NOT adjusted for splits or bonuses yet. Instead, every series is scanned and suspect
points go into price_flags (JUMP: an implausible one-day move; GAP: several trading days with no
price), so later steps can exclude those returns rather than use them silently.
"""

import argparse
import asyncio
import json
import math
import sys
import time
import zipfile
from bisect import bisect_left
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

import asyncpg
import httpx

from jobs._backend import connect
from app.services.securities_sync import fetch, merge, sources, store
from app.services.securities_sync.jobs import BENCHMARK_INDEXES, UNIVERSE_HISTORY_DAYS, today_ist

# |ln(p1/p0)| above this is a JUMP: about +28% / -22% in one day. A 1:2 split or 1:1 bonus is
# ln(0.5) = -0.69, far beyond it. Real moves this large do happen (results days, small caps), and
# get flagged too; that is the safe side, since a flagged return is left out rather than trusted.
JUMP_LOG = 0.25
# More than this many trading days with no price before an observation is a GAP.
MAX_GAP = 5
# A day counts as already loaded if it has the index close and at least this many universe
# prices with volume (the universe has ~900 NSE securities; holidays have none).
LOADED_MIN_ROWS = 200
CHUNK_DAYS = 20  # trading days downloaded, then written, per batch
AMFI_WINDOW_DAYS = 90  # AMFI's history report is fetched in windows of this length
MAX_AMC_CODE = 100  # AMFI fund-house codes are small integers; probed to map names to codes


# --- Pure helpers (unit-tested in jobs/tests) -------------------------------------------------


def weekdays(start: date, end: date) -> list[date]:
    """Candidate trading days. Exchange holidays are found by the file being absent."""
    out, d = [], start
    while d <= end:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def date_windows(start: date, end: date, days: int) -> list[tuple[date, date]]:
    out, d = [], start
    while d <= end:
        last = min(d + timedelta(days=days - 1), end)
        out.append((d, last))
        d = last + timedelta(days=1)
    return out


@dataclass(frozen=True)
class Flag:
    price_date: date
    kind: str  # JUMP | GAP
    prev_date: date
    prev_price: Decimal
    price: Decimal
    log_return: Decimal
    missing_days: int


def flag_series(
    points: list[tuple[date, Decimal]],
    trading_days: list[date],
    jump_log: float = JUMP_LOG,
    max_gap: int = MAX_GAP,
) -> list[Flag]:
    """Scan one security's (date, price) series for returns that shouldn't be trusted.

    Returns are taken between consecutive observed prices. Holidays don't count as missing: they
    aren't in `trading_days` (the dates the exchange actually published). A day the security
    simply didn't trade does count, and more than `max_gap` of them in a row is a GAP. A point
    can be both a GAP and a JUMP."""
    trading_days = sorted(trading_days)
    pts = sorted((d, p) for d, p in points if p > 0)
    flags = []
    for (d0, p0), (d1, p1) in zip(pts, pts[1:]):
        # trading days strictly between d0 and d1
        missing = max(0, bisect_left(trading_days, d1) - bisect_left(trading_days, d0 + timedelta(days=1)))
        r = math.log(float(p1) / float(p0))
        lr = Decimal(str(round(r, 6)))
        if missing > max_gap:
            flags.append(Flag(d1, "GAP", d0, p0, p1, lr, missing))
        if abs(r) > jump_log:
            flags.append(Flag(d1, "JUMP", d0, p0, p1, lr, missing))
    return flags


def amc_name_in_report(text: str) -> str | None:
    """The fund-house name in an AMFI history report: the first heading line that isn't a
    scheme-category heading (e.g. 'Open Ended Schemes ( Equity Scheme - Mid Cap Fund )')."""
    for line in text.splitlines()[1:]:
        line = line.strip()
        if not line or ";" in line:
            continue
        if line.lower().startswith(("open ended", "close ended", "interval fund")):
            continue
        return line
    return None


# --- Database -----------------------------------------------------------------------------------


@dataclass
class UniverseRow:
    id: str
    isin: str
    type: str
    exchange: str
    amc: str | None


async def load_universe(conn: asyncpg.Connection) -> list[UniverseRow]:
    rows = await conn.fetch(
        """
        select s.id::text, s.isin, s.type::text, s.exchange, s.metadata ->> 'amc' as amc
        from public.securities s
        where s.id in (select security_id from public.insights_universe())
        """
    )
    return [UniverseRow(r["id"], r["isin"], r["type"], r["exchange"], r["amc"]) for r in rows]


async def loaded_days(conn: asyncpg.Connection, start: date, end: date) -> set[date]:
    rows = await conn.fetch(
        """
        with u as (select security_id from public.insights_universe())
        select sp.price_date
        from public.security_prices sp
        join u using (security_id)
        where sp.price_date between $1 and $2 and sp.source in ('NSE', 'BSE') and sp.volume is not null
          and exists (select 1 from public.index_prices ip
                      where ip.price_date = sp.price_date and ip.index_name = 'Nifty 50')
        group by sp.price_date
        having count(*) >= $3
        """,
        start,
        end,
        LOADED_MIN_ROWS,
    )
    return {r["price_date"] for r in rows}


# --- Download stages ----------------------------------------------------------------------------


async def _fetch_day(client, sem, d: date, isins: set[str], need_bse: bool):
    """(prices, index closes, note) for one date. Missing files mean a holiday: empty result."""
    async with sem:
        nse_text = await fetch.fetch_bhavcopy_on(client, "NSE", d)
        if nse_text is None:
            return [], [], None
        nse_rows = [r for r in sources.parse_bhavcopy(nse_text, "NSE") if r.isin in isins]
        bse_rows = []
        if need_bse:
            bse_text = await fetch.fetch_bhavcopy_on(client, "BSE", d)
            if bse_text:
                bse_rows = [r for r in sources.parse_bhavcopy(bse_text, "BSE") if r.isin in isins]
        idx_text = await fetch.fetch_index_closes(client, d)
        closes = sources.parse_index_closes(idx_text, BENCHMARK_INDEXES) if idx_text else []
        note = None if closes else f"{d}: bhavcopy found but no Nifty 50 close"
    return merge.pick_prices(nse_rows, bse_rows, None), closes, note


async def backfill_equities(conn, client, universe: list[UniverseRow], start: date, end: date, warnings: list[str]) -> dict:
    isins = {u.isin for u in universe if u.type != "MF"}
    need_bse = any(u.exchange == "BSE" for u in universe if u.type != "MF")
    done = await loaded_days(conn, start, end)
    todo = [d for d in weekdays(start, end) if d not in done]
    print(f"equities: {len(isins)} securities, {len(todo)} days to fetch ({len(done)} already loaded)", file=sys.stderr)

    sem = asyncio.Semaphore(4)  # polite to NSE's archive host
    totals = {"days_with_data": 0, "prices_written": 0, "index_closes": 0}
    for i in range(0, len(todo), CHUNK_DAYS):
        chunk = todo[i : i + CHUNK_DAYS]
        results = await asyncio.gather(
            *(_fetch_day(client, sem, d, isins, need_bse) for d in chunk), return_exceptions=True
        )
        prices, closes = [], []
        for d, res in zip(chunk, results):
            if isinstance(res, (httpx.HTTPError, sources.SourceFormatError, zipfile.BadZipFile)):
                warnings.append(f"{d}: {type(res).__name__}: {res} (re-run to retry)")
                continue
            if isinstance(res, BaseException):
                raise res
            day_prices, day_closes, note = res
            if note:
                warnings.append(note)
            if day_prices:
                totals["days_with_data"] += 1
            prices += day_prices
            closes += day_closes
        if prices:
            r = await store.upsert_prices(conn, prices)
            totals["prices_written"] += r["inserted"] + r["updated"]
        totals["index_closes"] += await store.upsert_index_prices(conn, closes)
        print(f"  {chunk[0]}..{chunk[-1]}: {len(prices)} prices, {len(closes)} index closes", file=sys.stderr)
    return totals


async def discover_amc_codes(client, wanted: set[str], probe_end: date) -> dict[str, int]:
    """AMFI's history report filters by a numeric fund-house code, and there is no published
    code list in a stable format, so probe the codes with a tiny window and read the name."""
    sem = asyncio.Semaphore(4)
    start = probe_end - timedelta(days=6)

    async def probe(code: int):
        async with sem:
            try:
                text = (await client.get(fetch.amfi_history_url(code, start, probe_end))).text
            except httpx.HTTPError:
                return code, None
            return code, amc_name_in_report(text)

    found: dict[str, int] = {}
    for code, name in await asyncio.gather(*(probe(c) for c in range(1, MAX_AMC_CODE + 1))):
        if name and name in wanted:
            found.setdefault(name, code)
    return found


async def backfill_funds(conn, client, universe: list[UniverseRow], start: date, end: date, warnings: list[str]) -> dict:
    funds = [u for u in universe if u.type == "MF"]
    if not funds:
        return {"funds": 0}
    by_amc: dict[str, set[str]] = {}
    for f in funds:
        if f.amc:
            by_amc.setdefault(f.amc, set()).add(f.isin)
        else:
            warnings.append(f"MF {f.isin}: no fund house in metadata, NAV history skipped")
    codes = await discover_amc_codes(client, set(by_amc), end)
    for amc in sorted(set(by_amc) - set(codes)):
        warnings.append(f"AMFI code not found for {amc!r}; its NAV history was skipped")
    print(f"funds: {len(funds)} held, fund houses {codes}", file=sys.stderr)

    written = 0
    for amc, code in codes.items():
        for w0, w1 in date_windows(start, end, AMFI_WINDOW_DAYS):
            try:
                text = await fetch.fetch_text(client, fetch.amfi_history_url(code, w0, w1))
                prices = sources.parse_amfi_nav_history(text, by_amc[amc])
            except (httpx.HTTPError, sources.SourceFormatError) as exc:
                warnings.append(f"{amc} {w0}..{w1}: {exc} (re-run to retry)")
                continue
            if prices:
                r = await store.upsert_prices(conn, prices)
                written += r["inserted"] + r["updated"]
    return {"funds": len(funds), "fund_houses": len(codes), "navs_written": written}


async def rebuild_flags(conn, universe: list[UniverseRow], start: date, end: date) -> dict:
    trading_days = [
        r["price_date"]
        for r in await conn.fetch(
            "select price_date from public.index_prices where index_name = 'Nifty 50' and price_date between $1 and $2",
            start,
            end,
        )
    ]
    rows = await conn.fetch(
        """
        select security_id::text as sid, price_date, price
        from public.security_prices
        where security_id = any($1::uuid[]) and price_date between $2 and $3
        order by security_id, price_date
        """,
        [u.id for u in universe],
        start,
        end,
    )
    series: dict[str, list[tuple[date, Decimal]]] = {}
    for r in rows:
        series.setdefault(r["sid"], []).append((r["price_date"], r["price"]))

    records = []
    for sid, pts in series.items():
        for f in flag_series(pts, trading_days):
            records.append((sid, f.price_date, f.kind, f.prev_date, f.prev_price, f.price, f.log_return, f.missing_days))

    async with conn.transaction():
        await conn.execute(
            "delete from public.price_flags where security_id = any($1::uuid[]) and price_date between $2 and $3",
            [u.id for u in universe],
            start,
            end,
        )
        await conn.executemany(
            """
            insert into public.price_flags
              (security_id, price_date, kind, prev_date, prev_price, price, log_return, missing_days)
            values ($1::uuid, $2, $3, $4, $5, $6, $7, $8)
            """,
            records,
        )
    kinds = {k: sum(1 for r in records if r[2] == k) for k in ("JUMP", "GAP")}
    return {"series": len(series), "trading_days": len(trading_days), **kinds}


# --- Entry point --------------------------------------------------------------------------------


async def run(start: date, end: date, include_mf: bool, flags_only: bool) -> dict:
    started = time.monotonic()
    warnings: list[str] = []
    conn = await connect()
    try:
        universe = await load_universe(conn)
        summary: dict = {
            "job": "prices-backfill",
            "window": [start.isoformat(), end.isoformat()],
            "universe": {t: sum(1 for u in universe if u.type == t) for t in ("STOCK", "ETF", "MF", "BOND")},
        }
        if not flags_only:
            async with fetch.make_client() as client:
                summary["equities"] = await backfill_equities(conn, client, universe, start, end, warnings)
                if include_mf:
                    summary["funds"] = await backfill_funds(conn, client, universe, start, end, warnings)
        summary["flags"] = await rebuild_flags(conn, universe, start, end)
    finally:
        await conn.close()
    summary["warnings"] = warnings
    summary["seconds"] = round(time.monotonic() - started, 1)
    return summary


def main() -> None:
    end_default = today_ist()
    parser = argparse.ArgumentParser(prog="python -m jobs.prices_backfill")
    parser.add_argument("--start", type=date.fromisoformat, default=end_default - timedelta(days=UNIVERSE_HISTORY_DAYS))
    parser.add_argument("--end", type=date.fromisoformat, default=end_default)
    parser.add_argument("--no-mf", action="store_true", help="skip mutual-fund NAV history")
    parser.add_argument("--flags-only", action="store_true", help="only recompute price_flags")
    args = parser.parse_args()
    if args.start > args.end:
        parser.error("--start is after --end")
    try:
        print(json.dumps(asyncio.run(run(args.start, args.end, not args.no_mf, args.flags_only)), indent=2, default=str))
    except Exception as exc:  # noqa: BLE001 -- report any failure clearly to the scheduler
        print(f"FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
