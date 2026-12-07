"""Phase 4 step 4: forecast next-month volatility, and evaluate the forecasts honestly.

    python -m jobs.volatility              # evaluate + write today's forecasts
    python -m jobs.volatility --no-write   # evaluate only, print the metrics

Target: realised volatility over the next 21 trading days, sqrt(252 * mean(r^2)) of daily log
returns (the usual zero-mean realised-volatility convention), annualised. Volatility, not returns:
rule 17 forbids predicting returns, and volatility is genuinely forecastable because it clusters.

Models, all scored on the SAME walk-forward origins (rule 19):
  trailing21  last 21 days' realised volatility, carried forward (the naive baseline)
  ewma        RiskMetrics exponentially weighted variance, lambda = 0.94 (J.P. Morgan, 1996)
  garch11     GARCH(1,1) per security (`arch`), refitted every 63 trading days on data up to the
              refit date, then rolled forward with those fixed parameters
  lgbm        LightGBM pooled across all securities, retrained every 21 trading days, on lagged
              realised volatility (5/21/63 days), recent returns, volume change and Nifty 50
              volatility; predicts log volatility (with a smearing correction back to levels)

No look-ahead: at origin t a model only sees returns up to and including day t. LightGBM only
trains on origins whose 21-day target window had ENDED by the retrain date, and GARCH parameters
come only from returns before each refit block. Origins are every 5th trading day; the targets of
neighbouring origins overlap (21-day windows), so the n reported overstates independent evidence.

Metrics: MAE in volatility points, and QLIKE on variance (Patton 2011: robust to noise in the
realised-volatility proxy, and penalises under-prediction more). Lower is better for both. The
model with the lowest QLIKE is recorded as `selected_model` and its forecasts are what the app
shows. Every run is logged in model_runs. If the gain over the trailing baseline is small, the
metrics say so; that is a valid result (CLAUDE.md step 4).

Returns use the same rules as the health check (app.services.insights.health.return_matrix):
consecutive Nifty 50 trading days only, no forward fill, days in price_flags dropped.
"""

from __future__ import annotations

import argparse
import bisect
import asyncio
import json
import math
import sys
import time
import warnings
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from datetime import time as dt_time
from decimal import Decimal
from uuid import UUID

import numpy as np

from jobs._backend import connect
from app.services.insights.health import return_matrix

ANN = 252
HORIZON = 21
MIN_FWD_OBS = 15  # a target needs at least this many of its 21 returns
MIN_HISTORY = 252  # returns before the first evaluated origin
EVAL_STEP = 5
GARCH_REFIT = 63
LGBM_RETRAIN = 21
EWMA_LAMBDA = 0.94
MODELS = ("trailing21", "ewma", "garch11", "lgbm")
FEATURES = ("log_rv5", "log_rv21", "log_rv63", "ret5", "ret21", "vol_chg", "mkt_log_rv21", "mkt_log_rv63", "is_etf")
LGBM_PARAMS = dict(
    n_estimators=300, learning_rate=0.05, num_leaves=31, min_child_samples=200,
    subsample=0.8, subsample_freq=1, colsample_bytree=0.8, random_state=7, verbose=-1,
)


# --- Realised volatility ------------------------------------------------------------------------


def _window_sums(x: np.ndarray, w: int) -> tuple[np.ndarray, np.ndarray]:
    """Sum of squares and count of valid values over rows t-w+1..t, for every t (axis 0)."""
    sq = np.where(np.isnan(x), 0.0, x * x)
    ok = (~np.isnan(x)).astype(float)
    pad = np.zeros((1,) + x.shape[1:])
    cs, cn = np.concatenate([pad, np.cumsum(sq, axis=0)]), np.concatenate([pad, np.cumsum(ok, axis=0)])
    t = np.arange(x.shape[0])
    lo = np.maximum(t - w + 1, 0)
    return cs[t + 1] - cs[lo], cn[t + 1] - cn[lo]


def trailing_rv(r: np.ndarray, w: int, min_obs: int) -> np.ndarray:
    """Annualised realised volatility over the w returns ending at each row; NaN if too few."""
    s, n = _window_sums(r, w)
    with np.errstate(invalid="ignore", divide="ignore"):
        out = np.sqrt(ANN * s / n)
    out[n < min_obs] = np.nan
    return out


def forward_rv(r: np.ndarray, h: int = HORIZON, min_obs: int = MIN_FWD_OBS) -> np.ndarray:
    """Target at origin t: realised volatility of rows t+1..t+h. NaN where the window runs past
    the data or has too few returns."""
    back = trailing_rv(r, h, min_obs)  # row k covers k-h+1..k
    out = np.full_like(back, np.nan)
    out[: r.shape[0] - h] = back[h:]
    return out


def ewma_vol(r: np.ndarray, lam: float = EWMA_LAMBDA, warmup: int = 21) -> np.ndarray:
    """RiskMetrics: var_t = lam * var_{t-1} + (1 - lam) * r_t^2. A missing return leaves the
    variance unchanged. Seeded with the mean square of the first `warmup` returns."""
    T, N = r.shape
    out = np.full((T, N), np.nan)
    for j in range(N):
        col = r[:, j]
        valid = np.flatnonzero(~np.isnan(col))
        if len(valid) < warmup:
            continue
        start = valid[warmup - 1]
        var = float(np.mean(col[valid[:warmup]] ** 2))
        out[start, j] = var
        for t in range(start + 1, T):
            if not np.isnan(col[t]):
                var = lam * var + (1 - lam) * col[t] ** 2
            out[t, j] = var
    return np.sqrt(ANN * out)


# --- Features for LightGBM ----------------------------------------------------------------------


def _log(x: np.ndarray) -> np.ndarray:
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(x > 0, np.log(x), np.nan)


def _window_mean(x: np.ndarray, w: int, min_obs: int) -> np.ndarray:
    v = np.where(np.isnan(x), 0.0, x)
    ok = (~np.isnan(x)).astype(float)
    pad = np.zeros((1,) + x.shape[1:])
    cs, cn = np.concatenate([pad, np.cumsum(v, axis=0)]), np.concatenate([pad, np.cumsum(ok, axis=0)])
    t = np.arange(x.shape[0])
    lo = np.maximum(t - w + 1, 0)
    s, n = cs[t + 1] - cs[lo], cn[t + 1] - cn[lo]
    with np.errstate(invalid="ignore", divide="ignore"):
        out = s / n
    out[n < min_obs] = np.nan
    return out


def feature_tensor(r: np.ndarray, volume: np.ndarray, market: np.ndarray, is_etf: np.ndarray) -> np.ndarray:
    """(T, N, F) features known at the close of each row's day. Order = FEATURES."""
    T, N = r.shape
    m = market.reshape(-1, 1)
    sums5 = _window_mean(r, 5, 3) * 5
    sums21 = _window_mean(r, 21, 15) * 21
    with np.errstate(divide="ignore", invalid="ignore"):
        vol_chg = _log(_window_mean(volume, 5, 3) / _window_mean(volume, 63, 40))
    parts = [
        _log(trailing_rv(r, 5, 3)),
        _log(trailing_rv(r, 21, 15)),
        _log(trailing_rv(r, 63, 40)),
        sums5,
        sums21,
        vol_chg,
        np.broadcast_to(_log(trailing_rv(m, 21, 15)), (T, N)),
        np.broadcast_to(_log(trailing_rv(m, 63, 40)), (T, N)),
        np.broadcast_to(is_etf.astype(float), (T, N)),
    ]
    return np.stack(parts, axis=-1)


def training_rows(block_start: int) -> np.ndarray:
    """Origins whose whole target window (t+1..t+HORIZON) is known at block_start."""
    return np.arange(0, max(block_start - HORIZON + 1, 0))


LAST_LGBM_IMPORTANCE: dict[str, float] = {}


def lgbm_forecasts(
    feats: np.ndarray, target: np.ndarray, origins: list[int], retrain: int = LGBM_RETRAIN, names: tuple[str, ...] = FEATURES
) -> dict[int, np.ndarray]:
    """{origin: (N,) forecast}. Retrained at the first origin of each block on every (t, j) whose
    target window ended by then: t + HORIZON <= block start. The last model's gain importances
    (share of total) are left in LAST_LGBM_IMPORTANCE for the run log."""
    import lightgbm as lgb

    T, N, F = feats.shape
    y = _log(target)
    out: dict[int, np.ndarray] = {}
    blocks: dict[int, list[int]] = {}
    for o in origins:
        blocks.setdefault(origins[0] + ((o - origins[0]) // retrain) * retrain, []).append(o)
    for start, block in sorted(blocks.items()):
        rows = training_rows(start)
        X = feats[rows].reshape(-1, F)
        Y = y[rows].reshape(-1)
        keep = ~np.isnan(Y)
        if keep.sum() < 1000:
            continue
        model = lgb.LGBMRegressor(**LGBM_PARAMS)
        model.fit(X[keep], Y[keep])
        smear = float(np.mean(np.exp(Y[keep] - model.predict(X[keep]))))  # Duan (1983) smearing
        gain = model.booster_.feature_importance(importance_type="gain")
        LAST_LGBM_IMPORTANCE.clear()
        LAST_LGBM_IMPORTANCE.update({f: round(float(g / gain.sum()), 4) for f, g in zip(names, gain)})
        for o in block:
            out[o] = np.exp(model.predict(feats[o])) * smear
    return out


# --- Sentiment ablation (step 5) ----------------------------------------------------------------

SENTIMENT_FEATURES = ("log_news21", "sent21")
SENTIMENT_MODEL = "ProsusAI/finbert"
IST = timezone(timedelta(hours=5, minutes=30))
MARKET_CLOSE = dt_time(15, 30)


def headline_row(published_at: datetime, calendar: list[date]) -> int | None:
    """Row t of the return matrix whose features may use this headline. Row t ends at the close of
    calendar[t+1]; a headline is known at a close if it was published at or before 15:30 IST that
    day. So: the first trading day d with (d, 15:30 IST) >= published_at, minus one. None if that
    day is past the calendar or is calendar[0] (no return row ends there)."""
    local = published_at.astimezone(IST)
    d = local.date() if local.time() <= MARKET_CLOSE else local.date() + timedelta(days=1)
    i = bisect.bisect_left(calendar, d)
    return i - 1 if 1 <= i < len(calendar) else None


def sentiment_tensor(calendar: list[date], ids: list[str], items, window: int = HORIZON) -> np.ndarray:
    """(T-1, N, 2): log(1 + headlines over the last `window` rows) and their mean FinBERT score
    (NaN when there were none, so 'no news' is never read as neutral). items: (sid, published_at,
    score) for scored headlines."""
    T, N = len(calendar) - 1, len(ids)
    pos = {sid: j for j, sid in enumerate(ids)}
    count = np.zeros((T, N))
    total = np.zeros((T, N))
    for sid, published_at, sc in items:
        j, t = pos.get(sid), headline_row(published_at, calendar)
        if j is not None and t is not None:
            count[t, j] += 1
            total[t, j] += float(sc)
    c = np.cumsum(count, axis=0)
    s = np.cumsum(total, axis=0)
    c[window:] -= c[:-window].copy()
    s[window:] -= s[:-window].copy()
    with np.errstate(invalid="ignore", divide="ignore"):
        mean = np.where(c > 0, s / c, np.nan)
    return np.stack([np.log1p(c), mean], axis=-1)


async def sentiment_ablation(conn, d: "Data", base_feats: np.ndarray, target: np.ndarray, origins: list[int]) -> dict | None:
    """LightGBM with vs without the two sentiment features, trained on identical rows and scored
    on news-universe stocks at origins whose whole 21-day sentiment window lies inside the news
    history. Reported whichever way it comes out (rule 19)."""
    tracked = {r["sid"] for r in await conn.fetch("select distinct security_id::text as sid from public.news_fetches")}
    since = await conn.fetchval("select min(window_start) from public.news_fetches")
    if not tracked or since is None:
        return None
    items = [
        (r["sid"], r["published_at"], r["score"])
        for r in await conn.fetch(
            """
            select n.security_id::text as sid, n.published_at, s.score
            from public.news_items n join public.sentiment_scores s on s.news_item_id = n.id and s.model = $1
            """,
            SENTIMENT_MODEL,
        )
    ]
    sent = sentiment_tensor(d.calendar, d.ids, items)
    feats = np.concatenate([base_feats, sent], axis=-1)
    first = bisect.bisect_left(d.calendar, since) + HORIZON  # sentiment window fully covered
    eval_origins = [o for o in origins if o >= first]
    if len(eval_origins) < 4:
        return {"skipped": f"only {len(eval_origins)} origins after the news history starts ({since})"}
    base = lgbm_forecasts(base_feats, target, eval_origins)
    with_sent = lgbm_forecasts(feats, target, eval_origins, names=FEATURES + SENTIMENT_FEATURES)
    importance = dict(LAST_LGBM_IMPORTANCE)
    in_news = np.array([sid in tracked for sid in d.ids])
    groups = np.where(in_news, "news_universe", "other")
    m = score({"lgbm": base, "lgbm_sentiment": with_sent}, target, eval_origins, groups)
    news = {k: v["by_type"].get("news_universe") for k, v in m["models"].items()}
    out = {
        "news_from": since.isoformat(),
        "eval_from": d.calendar[eval_origins[0] + 1].isoformat(),
        "eval_to": d.calendar[eval_origins[-1] + 1].isoformat(),
        "origins": len(eval_origins),
        "stocks_tracked": int(in_news.sum()),
        "headlines_scored": len(items),
        "news_universe": news,
        "all_securities": {k: {"n": m["n"], "mae_vol_pts": v["mae_vol_pts"], "qlike": v["qlike"]} for k, v in m["models"].items()},
        "importance_with_sentiment": {k: importance.get(k) for k in SENTIMENT_FEATURES},
    }
    if news["lgbm"] and news["lgbm_sentiment"]:
        b, w = news["lgbm"], news["lgbm_sentiment"]
        out["qlike_change_pct"] = round(100 * (w["qlike"] / b["qlike"] - 1), 2)
        out["mae_change_pct"] = round(100 * (w["mae_vol_pts"] / b["mae_vol_pts"] - 1), 2)
    return out


# --- GARCH(1,1) ---------------------------------------------------------------------------------


def garch_one(col: np.ndarray, origins: list[int], refit: int = GARCH_REFIT, min_fit: int = 250) -> dict[int, float]:
    """{origin: forecast} for one security. Parameters are fitted at the start of each refit block
    on returns up to that origin, then held fixed while the variance is filtered forward."""
    from arch import arch_model

    valid = np.flatnonzero(~np.isnan(col))
    x = 100 * col[valid]  # percent returns: better conditioned for the optimiser
    out: dict[int, float] = {}
    blocks: dict[int, list[int]] = {}
    for o in origins:
        blocks.setdefault(origins[0] + ((o - origins[0]) // refit) * refit, []).append(o)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for start, block in sorted(blocks.items()):
            n_fit = int(np.searchsorted(valid, start, side="right"))  # valid returns with row <= start
            if n_fit < min_fit:
                continue
            try:
                res = arch_model(x[:n_fit], mean="Zero", vol="GARCH", p=1, q=1, rescale=False).fit(disp="off", show_warning=False)
                n_all = int(np.searchsorted(valid, block[-1], side="right"))
                fixed = arch_model(x[:n_all], mean="Zero", vol="GARCH", p=1, q=1, rescale=False).fix(res.params)
                pos = {o: int(np.searchsorted(valid, o, side="right")) - 1 for o in block}
                first = min(pos.values())
                var = fixed.forecast(horizon=HORIZON, start=first, reindex=False).variance.to_numpy()
            except Exception:  # noqa: BLE001 -- a failed fit is a missing forecast, counted below
                continue
            for o, p in pos.items():
                out[o] = math.sqrt(ANN * float(np.mean(var[p - first])) / 1e4)
    return out


def _garch_task(args):
    j, col, origins = args
    return j, garch_one(col, origins)


def garch_forecasts(r: np.ndarray, origins: list[int], workers: int) -> dict[int, np.ndarray]:
    T, N = r.shape
    out = {o: np.full(N, np.nan) for o in origins}
    tasks = [(j, r[:, j], origins) for j in range(N)]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for j, fc in pool.map(_garch_task, tasks, chunksize=8):
            for o, v in fc.items():
                out[o][j] = v
    return out


# --- Evaluation ---------------------------------------------------------------------------------


def qlike(actual_vol: np.ndarray, forecast_vol: np.ndarray) -> np.ndarray:
    """Patton (2011) QLIKE on variances: a/f - ln(a/f) - 1. Zero for a perfect forecast."""
    ratio = (actual_vol**2) / (forecast_vol**2)
    return ratio - np.log(ratio) - 1


def score(forecasts: dict[str, dict[int, np.ndarray]], target: np.ndarray, origins: list[int], groups: np.ndarray) -> dict:
    """Metrics on the common set: (origin, security) pairs where every model and the target exist."""
    A = np.array([target[o] for o in origins])  # (O, N)
    F = {m: np.array([forecasts[m].get(o, np.full(A.shape[1], np.nan)) for o in origins]) for m in forecasts}
    common = ~np.isnan(A) & (A > 0)
    for f in F.values():
        common &= ~np.isnan(f) & (f > 0)
    out: dict = {"n": int(common.sum()), "origins": len(origins), "securities": int(common.any(axis=0).sum()), "models": {}}
    base = None
    for m, f in F.items():
        mae = float(np.mean(np.abs(f[common] - A[common])))
        q = qlike(A[common], f[common])
        ql = float(np.mean(q))
        entry = {
            "mae_vol_pts": round(mae * 100, 4),
            "qlike": round(ql, 5),
            # The mean QLIKE is pulled up by a few near-zero-volatility securities (liquid/debt
            # ETFs), where a tiny forecast makes the variance ratio explode; the median shows
            # the typical security.
            "qlike_median": round(float(np.median(q)), 5),
            "mae_vol_pts_median": round(float(np.median(np.abs(f[common] - A[common]))) * 100, 4),
            "by_type": {},
        }
        for g in np.unique(groups):
            mask = common & (groups == g)[None, :]
            if mask.sum():
                entry["by_type"][str(g)] = {
                    "n": int(mask.sum()),
                    "mae_vol_pts": round(float(np.mean(np.abs(f[mask] - A[mask]))) * 100, 4),
                    "qlike": round(float(np.mean(qlike(A[mask], f[mask]))), 5),
                }
        out["models"][m] = entry
        if m == "trailing21":
            base = entry
    if base:
        for m, e in out["models"].items():
            e["mae_vs_trailing_pct"] = round(100 * (e["mae_vol_pts"] / base["mae_vol_pts"] - 1), 2)
            e["qlike_vs_trailing_pct"] = round(100 * (e["qlike"] / base["qlike"] - 1), 2)
    return out


# --- Job ----------------------------------------------------------------------------------------


@dataclass
class Data:
    calendar: list[date]
    ids: list[str]
    types: np.ndarray
    r: np.ndarray  # (T-1, N) returns; row t = calendar[t] -> calendar[t+1]
    volume: np.ndarray  # (T-1, N) aligned with r (volume on the return's end day)
    market: np.ndarray  # (T-1,)


async def load(conn) -> Data:
    cal = [r["price_date"] for r in await conn.fetch("select price_date from public.index_prices where index_name = 'Nifty 50' order by price_date")]
    closes = {r["price_date"]: r["close"] for r in await conn.fetch("select price_date, close from public.index_prices where index_name = 'Nifty 50'")}
    secs = await conn.fetch(
        """
        select s.id::text as id, s.type::text as type from public.securities s
        where s.id in (select security_id from public.insights_universe()) and s.type::text <> 'BOND'
        order by s.id
        """
    )
    ids = [s["id"] for s in secs]
    pos = {sid: j for j, sid in enumerate(ids)}
    series: list[list] = [[] for _ in ids]
    vol = np.full((len(cal), len(ids)), np.nan)
    day = {d: i for i, d in enumerate(cal)}
    for row in await conn.fetch(
        "select security_id::text as sid, price_date, price, volume from public.security_prices where security_id = any($1::uuid[]) and price_date >= $2",
        ids,
        cal[0],
    ):
        j = pos[row["sid"]]
        series[j].append((row["price_date"], row["price"]))
        if row["volume"] is not None and row["price_date"] in day:
            vol[day[row["price_date"]], j] = float(row["volume"])
    flagged: list[set] = [set() for _ in ids]
    for row in await conn.fetch("select security_id::text as sid, price_date from public.price_flags where security_id = any($1::uuid[])", ids):
        flagged[pos[row["sid"]]].add(row["price_date"])
    r = return_matrix(cal, series, flagged)
    market = return_matrix(cal, [[(d, closes[d]) for d in cal]])[:, 0]
    return Data(cal, ids, np.array([s["type"] for s in secs]), r, vol[1:], market)


def run_models(d: Data, origins: list[int], workers: int) -> dict[str, dict[int, np.ndarray]]:
    trailing = trailing_rv(d.r, 21, MIN_FWD_OBS)
    ewma = ewma_vol(d.r)
    feats = feature_tensor(d.r, d.volume, d.market, d.types == "ETF")
    target = forward_rv(d.r)
    t0 = time.monotonic()
    garch = garch_forecasts(d.r, origins, workers)
    print(f"  garch: {time.monotonic() - t0:.0f}s", file=sys.stderr)
    t0 = time.monotonic()
    lgbm = lgbm_forecasts(feats, target, origins)
    print(f"  lgbm: {time.monotonic() - t0:.0f}s", file=sys.stderr)
    return {
        "trailing21": {o: trailing[o] for o in origins},
        "ewma": {o: ewma[o] for o in origins},
        "garch11": garch,
        "lgbm": lgbm,
    }


async def main_async(write: bool, workers: int) -> dict:
    started = datetime.now(timezone.utc)
    conn = await connect()
    try:
        d = await load(conn)
        T = d.r.shape[0]
        print(f"data: {len(d.ids)} securities, {T} returns ({d.calendar[0]}..{d.calendar[-1]})", file=sys.stderr)
        target = forward_rv(d.r)

        origins = list(range(MIN_HISTORY, T - HORIZON, EVAL_STEP))
        print(f"walk-forward: {len(origins)} origins", file=sys.stderr)
        forecasts = run_models(d, origins, workers)
        metrics = score(forecasts, target, origins, d.types)
        selected = min(metrics["models"], key=lambda m: metrics["models"][m]["qlike"])

        # Today's forecasts: the same code at the last origin (row T-1), fitted on everything.
        print("forecasting from the latest date", file=sys.stderr)
        latest = run_models(d, [T - 1], workers)
        metrics["lgbm_feature_importance"] = dict(LAST_LGBM_IMPORTANCE)  # model trained on all data
        # Step 5: does headline sentiment help? Evaluation only; the shown forecasts stay as selected.
        print("sentiment ablation", file=sys.stderr)
        ablation = await sentiment_ablation(conn, d, feature_tensor(d.r, d.volume, d.market, d.types == "ETF"), target, origins)
        if ablation is not None:
            metrics["sentiment_ablation"] = ablation
        as_of = d.calendar[-1]
        params = {
            "horizon_days": HORIZON, "min_fwd_obs": MIN_FWD_OBS, "min_history": MIN_HISTORY, "eval_step": EVAL_STEP,
            "garch_refit": GARCH_REFIT, "lgbm_retrain": LGBM_RETRAIN, "ewma_lambda": EWMA_LAMBDA,
            "features": list(FEATURES), "lgbm": LGBM_PARAMS, "target": "sqrt(252*mean(r^2)) over next 21 trading days",
        }
        summary = {
            "job": "volatility", "as_of": as_of.isoformat(), "selected_model": selected,
            "eval": {"from": d.calendar[origins[0] + 1].isoformat(), "to": d.calendar[origins[-1] + 1].isoformat()},
            "metrics": metrics,
        }
        if write:
            rows = []
            for m in MODELS:
                vals = latest[m][T - 1]
                rows += [
                    (UUID(d.ids[j]), as_of, m, HORIZON, Decimal(f"{float(v):.6f}"))
                    for j, v in enumerate(vals)
                    if np.isfinite(v) and v > 0
                ]
            async with conn.transaction():
                run_id = await conn.fetchval(
                    """
                    insert into public.model_runs
                      (job, started_at, data_from, data_to, eval_from, eval_to, params, metrics, selected_model, notes)
                    values ('volatility', $1, $2, $3, $4, $5, $6, $7, $8, $9)
                    returning id
                    """,
                    started, d.calendar[0], as_of, d.calendar[origins[0] + 1], d.calendar[origins[-1] + 1],
                    params, metrics, selected,
                    "Walk-forward; origins every 5 trading days, overlapping 21-day targets.",
                )
                # Keep only the latest forecasts per model; the history of evaluation lives in model_runs.
                await conn.execute("delete from public.vol_forecasts where as_of <= $1", as_of)
                await conn.copy_records_to_table(
                    "vol_forecasts",
                    records=[(sid, a, m, h, v, run_id) for sid, a, m, h, v in rows],
                    columns=["security_id", "as_of", "model", "horizon_days", "vol_annual", "run_id"],
                )
            summary["run_id"] = str(run_id)
            summary["forecasts_written"] = len(rows)
        return summary
    finally:
        await conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m jobs.volatility")
    parser.add_argument("--no-write", action="store_true", help="evaluate and print, don't write to the database")
    parser.add_argument("--workers", type=int, default=4, help="processes for the GARCH fits")
    args = parser.parse_args()
    try:
        print(json.dumps(asyncio.run(main_async(not args.no_write, args.workers)), indent=2))
    except Exception as exc:  # noqa: BLE001
        print(f"FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
