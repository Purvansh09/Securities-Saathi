"""Phase 4 step 8: does the insights engine hold up out of sample?

    python -m jobs.backtest              # evaluate and write a model_runs row (job = 'backtest')
    python -m jobs.backtest --no-write   # evaluate and print only

Two questions, both answered walk-forward (rule 19): everything the engine sees ends at an origin
date, and it is scored on the HORIZON trading days after it.

1. "What to add" (step 6). Synthetic portfolios drawn from the Nifty 500 (concentrated, diversified,
   one sector) are given to the real `optimizer.suggest` as of each origin, using the 252 trading days
   before it. Each strategy then holds its weights over the next HORIZON days and we measure realised
   volatility and the worst fall, against the unchanged portfolio and three naive baselines:
     - nifty50:        put the new money in the Nifty 50 (the obvious default)
     - lowest_own_vol: the category whose own past volatility is lowest (ignores correlation)
     - random_category: the average over all categories (what picking one blindly gives)
   Plus two checks of the engine's predictions: does its ranking of categories match the realised
   ranking (Spearman, vs ranking by own volatility), and how far is its predicted change from the
   realised change.
   Difference from the live app: the past step-4 forecasts aren't stored (vol_forecasts keeps only the
   latest), so the replay uses historical volatility for D, which is the engine's own fallback.

2. Correlation clustering (step 2). For random 20-security portfolios, cluster on the past window
   exactly as the health check does, then ask: in the NEXT window, are holdings in the same group still
   more correlated than holdings in different groups? Baseline: grouping by NSE sector (ETFs each on
   their own, since they have no sector). Also: stability (adjusted Rand index between the grouping
   found on the past and on the next window) and agreement with sectors.

Caveats reported with the numbers: origins are 21 trading days apart but outcomes span 63, so
consecutive cases overlap; the whole history is ~2 years, i.e. one market regime; portfolios are
synthetic. Steps 4 and 5 have their own evaluations in their own model_runs rows (job 'volatility').
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from collections import Counter
from datetime import datetime, timezone

import numpy as np

from jobs._backend import connect
from jobs.volatility import load
from app.services.insights import health, optimizer

HISTORY = 252  # returns the engine sees (its 1-year window)
HORIZON = 63  # trading days scored after each origin (~3 months)
STEP = 21  # trading days between origins
ADD_SHARE = 0.10  # the app's default "+10%"
PER_KIND = 20  # synthetic portfolios per kind per origin
CLUSTER_PORTFOLIOS = 20  # per origin
CLUSTER_SIZE = 20  # securities per clustering portfolio (16 stocks + 4 ETFs)
MIN_PAST = 240  # a security needs this many of the 252 past returns to be sampled...
MIN_FWD = 55  # ...and this many of the 63 forward returns (no gaps hiding the outcome)
SEED = 8
# The page's headline rule (optimizer.headline_pick) was chosen on 2026-12-08 by looking at this
# backtest over origins scored up to this date. Results up to it are in-sample for the rule; only
# later months test it fairly. Carried into params so the evaluation tab can say which it is.
HEADLINE_RULE_CHOSEN_ON_DATA_TO = "2026-11-26"
KINDS = ("concentrated", "diversified", "one_sector")
CLUSTER_VARIANTS = ("stocks_and_etfs", "stocks_only")
THRESHOLDS = (0.5, 0.6, 0.7)  # sensitivity of the stock-only result to the app's 0.7 (evidence only)


# --- Pure helpers (unit-tested) ------------------------------------------------------------------


def outcome(fwd: np.ndarray, w: np.ndarray) -> tuple[float, float]:
    """Realised annualised volatility and worst fall of a fixed-weight portfolio over `fwd`. Same
    definitions as the health check, computed directly: its helpers return None below 60
    observations (a 3-month minimum for *describing* a holding), which here would have been a
    silent 0 rather than a score."""
    pr = health.portfolio_returns(fwd, w)
    ok = pr[np.isfinite(pr)]
    vol = float(np.std(ok, ddof=1) * np.sqrt(health.TRADING_DAYS)) if len(ok) >= 2 else float("nan")
    path = np.exp(np.concatenate([[0.0], np.cumsum(np.nan_to_num(pr))]))
    dd = float(np.max(1.0 - path / np.maximum.accumulate(path)))
    return vol, dd


def ranks(x: np.ndarray) -> np.ndarray:
    """Ranks with ties sharing their average rank (as Spearman's coefficient requires)."""
    order = np.argsort(x, kind="stable")
    raw = np.empty(len(x))
    raw[order] = np.arange(len(x))
    _, inv = np.unique(x, return_inverse=True)
    return np.array([raw[inv == inv[i]].mean() for i in range(len(x))])


def spearman(a, b) -> float | None:
    a, b = np.asarray(a, float), np.asarray(b, float)
    if len(a) < 3:
        return None
    ra, rb = ranks(a), ranks(b)
    if ra.std() == 0 or rb.std() == 0:
        return None
    return float(np.corrcoef(ra, rb)[0, 1])


def sample_correlation(r: np.ndarray) -> np.ndarray:
    """Plain (unshrunk) correlation with the health check's missing-day handling: each column is
    standardised on its valid days and missing days count as 0. Used to SCORE groupings."""
    std = np.nanstd(r, axis=0, ddof=1)
    std[std == 0] = 1.0
    z = np.nan_to_num((r - np.nanmean(r, axis=0)) / std)
    c = z.T @ z / (z.shape[0] - 1)
    d = np.sqrt(np.clip(np.diag(c), 1e-12, None))
    c = c / np.outer(d, d)
    np.fill_diagonal(c, 1.0)
    return c


def labels_from(groups: list[list[int]], n: int) -> np.ndarray:
    lab = np.empty(n, dtype=int)
    for g, members in enumerate(groups):
        lab[members] = g
    return lab


def within_between(corr: np.ndarray, labels) -> tuple[float | None, float | None]:
    """Mean correlation over pairs in the same group, and over pairs in different groups."""
    labels = np.asarray(labels)
    iu = np.triu_indices(len(labels), 1)
    same = labels[iu[0]] == labels[iu[1]]
    vals = corr[iu]
    w = float(vals[same].mean()) if same.any() else None
    b = float(vals[~same].mean()) if (~same).any() else None
    return w, b


def adjusted_rand(a, b) -> float:
    """Adjusted Rand index (Hubert & Arabie 1985): 1 = same grouping, ~0 = no better than chance."""
    a, b = np.asarray(a), np.asarray(b)
    _, ai = np.unique(a, return_inverse=True)
    _, bi = np.unique(b, return_inverse=True)
    table = np.zeros((ai.max() + 1, bi.max() + 1))
    np.add.at(table, (ai, bi), 1)

    def c2(x):
        return x * (x - 1) / 2

    n = len(a)
    index = c2(table).sum()
    ra, rb = c2(table.sum(1)).sum(), c2(table.sum(0)).sum()
    expected = ra * rb / c2(n) if n > 1 else 0.0
    top = (ra + rb) / 2
    return 1.0 if top == expected else float((index - expected) / (top - expected))


def evaluate_case(past: np.ndarray, fwd: np.ndarray, weights: np.ndarray, cands: list[optimizer.Candidate]) -> dict | None:
    """One synthetic portfolio at one origin. Columns of past/fwd: holdings first, then `cands`.
    Returns realised volatility/drawdown changes (in percentage points) per strategy."""
    h = len(weights)
    holdings = [optimizer.Series(f"h{j}", float(w), []) for j, w in enumerate(weights)]
    res = optimizer.suggest(holdings, [(c, optimizer.Series(c.isin, 0.0, [])) for c in cands], [], ADD_SHARE, returns=past)
    if res.before is None or res.holdings_analysed != h:
        return None
    w0 = weights / weights.sum()
    base_vol, base_dd = outcome(fwd[:, :h], w0)

    def after(x: np.ndarray) -> tuple[float, float]:  # x: weights over cands, summing to ADD_SHARE
        return outcome(fwd, np.concatenate([(1 - ADD_SHARE) * w0, x]))

    rows = []
    for i, c in enumerate(res.candidates):
        if not c.analysed or c.after is None:
            continue
        x = np.zeros(len(cands))
        x[i] = ADD_SHARE
        vol, dd = after(x)
        rows.append((c.candidate, c.after.estimated_volatility, c.volatility, vol, dd, c.headline))
    if len(rows) < 3:
        return None
    pts = 100.0

    def change(vol, dd):
        return {"vol": (vol - base_vol) * pts, "dd": (dd - base_dd) * pts}

    # "best" = what the page leads with (optimizer.headline_pick: the calmest category that lowers
    # estimated volatility; since 2026-12-08). "lowest_estimate" = the pick before that change, kept
    # as a comparison so the evidence for the change stays visible.
    estimate = min(rows, key=lambda t: t[1])
    best = next((t for t in rows if t[5]), estimate)
    low_own = min(rows, key=lambda t: t[2])
    nifty = next((t for t in rows if t[0].proxy_symbol == "NIFTYBEES"), None)
    out = {
        "best": change(best[3], best[4]),
        "lowest_estimate": change(estimate[3], estimate[4]),
        "lowest_own_vol": change(low_own[3], low_own[4]),
        "random_category": {
            "vol": float(np.mean([(t[3] - base_vol) * pts for t in rows])),
            "dd": float(np.mean([(t[4] - base_dd) * pts for t in rows])),
        },
        "chosen": best[0].category,
        "lowest_own_vol_category": low_own[0].category,
        "lowest_estimate_category": estimate[0].category,
        "headline_missing": not any(t[5] for t in rows),
        "predicted_change": (best[1] - res.before.estimated_volatility) * pts,
        "spearman_engine": spearman([t[1] for t in rows], [t[3] for t in rows]),
        "spearman_own_vol": spearman([t[2] for t in rows], [t[3] for t in rows]),
    }
    if nifty:
        out["nifty50"] = change(nifty[3], nifty[4])
    if res.mix:
        x = np.array([res.mix.weights.get(c.isin, 0.0) for c in cands]) * ADD_SHARE
        x *= ADD_SHARE / x.sum()  # weights under 0.5% were dropped for display; re-scale the rest
        out["mix"] = change(*after(x))
    return out


def summarise(cases: list[dict]) -> dict:
    def stats(key):
        v = np.array([c[key]["vol"] for c in cases if key in c])
        d = np.array([c[key]["dd"] for c in cases if key in c])
        if not len(v):
            return None
        return {
            "n": int(len(v)),
            "vol_change_pts_mean": round(float(v.mean()), 3),
            "vol_change_pts_median": round(float(np.median(v)), 3),
            "lowered_vol_share": round(float((v < 0).mean()), 4),
            "dd_change_pts_mean": round(float(d.mean()), 3),
            "lowered_dd_share": round(float((d < 0).mean()), 4),
        }

    def win(a, b):
        pairs = [(c[a]["vol"], c[b]["vol"]) for c in cases if a in c and b in c]
        return round(float(np.mean([x < y for x, y in pairs])), 4) if pairs else None

    pred = np.array([c["predicted_change"] for c in cases])
    real = np.array([c["best"]["vol"] for c in cases])
    se = [c["spearman_engine"] for c in cases if c["spearman_engine"] is not None]
    so = [c["spearman_own_vol"] for c in cases if c["spearman_own_vol"] is not None]
    return {
        "cases": len(cases),
        "strategies": {k: stats(k) for k in ("best", "lowest_estimate", "mix", "nifty50", "lowest_own_vol", "random_category")},
        "best_beats": {k: win("best", k) for k in ("nifty50", "random_category", "lowest_own_vol", "lowest_estimate")},
        "headline_missing": int(sum(c["headline_missing"] for c in cases)),
        "ranking_spearman": {"engine": round(float(np.mean(se)), 4) if se else None,
                             "own_volatility": round(float(np.mean(so)), 4) if so else None},
        "prediction_pts": {"predicted_mean": round(float(pred.mean()), 3), "realised_mean": round(float(real.mean()), 3),
                           "mae": round(float(np.abs(pred - real).mean()), 3)},
        "chosen": dict(Counter(c["chosen"] for c in cases).most_common()),
        # The evidence behind the 2026-12-08 change: where the lowest-estimate pick (which weighs
        # correlation) and the calmest category differ. Elsewhere they are the same pick.
        "lowest_estimate_vs_calmest": _disagree(cases),
    }


def _disagree(cases: list[dict]) -> dict:
    diff = [c["lowest_estimate"]["vol"] - c["lowest_own_vol"]["vol"]
            for c in cases if c["lowest_estimate_category"] != c["lowest_own_vol_category"]]
    return {
        "n": len(diff),
        "estimate_better_share": round(float(np.mean([x < 0 for x in diff])), 4) if diff else None,
        "vol_diff_pts_mean": round(float(np.mean(diff)), 3) if diff else None,  # estimate minus calmest; < 0 = estimate better
    }


# --- Job ----------------------------------------------------------------------------------------


async def main_async(write: bool) -> dict:
    started = datetime.now(timezone.utc)
    t_start = time.monotonic()
    conn = await connect()
    try:
        d = await load(conn)
        meta = {
            r["id"]: r
            for r in await conn.fetch(
                "select id::text as id, isin, type::text as type, sector, coalesce((metadata->>'nifty500')::boolean, false) as n500 "
                "from public.securities where id = any($1::uuid[])",
                d.ids,
            )
        }
        T = d.r.shape[0]
        isins = [meta[i]["isin"] for i in d.ids]
        col_of = {isin: j for j, isin in enumerate(isins)}
        cands = [c for c in optimizer.CANDIDATES if c.isin in col_of]
        cand_cols = [col_of[c.isin] for c in cands]
        stock_cols = np.array([j for j, i in enumerate(d.ids) if meta[i]["type"] == "STOCK" and meta[i]["n500"]])
        etf_cols = np.array([j for j, i in enumerate(d.ids) if meta[i]["type"] == "ETF"])
        sector = np.array([meta[i]["sector"] or "" for i in d.ids], dtype=object)

        origins = list(range(HISTORY, T - HORIZON + 1, STEP))
        print(f"data: {len(d.ids)} securities, {T} returns; {len(origins)} origins, {len(cands)} categories", file=sys.stderr)
        rng = np.random.default_rng(SEED)
        by_kind: dict[str, list[dict]] = {k: [] for k in KINDS}
        clus: dict[str, list[dict]] = {v: [] for v in CLUSTER_VARIANTS}
        for t in origins:
            past, fwd = d.r[t - HISTORY:t], d.r[t:t + HORIZON]
            full = (np.sum(np.isfinite(past), 0) >= MIN_PAST) & (np.sum(np.isfinite(fwd), 0) >= MIN_FWD)
            stocks = stock_cols[full[stock_cols]]
            etfs = etf_cols[full[etf_cols]]
            sectors = {}
            for j in stocks:
                if sector[j]:
                    sectors.setdefault(sector[j], []).append(j)
            big_sectors = [s for s, js in sectors.items() if len(js) >= 6]

            # 1. What to add
            for kind in KINDS:
                for _ in range(PER_KIND):
                    if kind == "concentrated":
                        held = rng.choice(stocks, rng.integers(1, 4), replace=False)
                    elif kind == "diversified":
                        held = rng.choice(stocks, rng.integers(10, 16), replace=False)
                    else:
                        held = rng.choice(sectors[big_sectors[rng.integers(len(big_sectors))]], rng.integers(4, 7), replace=False)
                    w = rng.dirichlet(np.ones(len(held)))
                    cols = list(held) + cand_cols
                    case = evaluate_case(past[:, cols], fwd[:, cols], w, cands)
                    if case:
                        case["origin"] = d.calendar[t].isoformat()
                        by_kind[kind].append(case)

            # 2. Clustering: 16 stocks + 4 ETFs (like a real portfolio), and 20 stocks only (ETFs that
            # track the same index are trivially "one group", so this shows what it finds among stocks).
            for variant in CLUSTER_VARIANTS:
                for _ in range(CLUSTER_PORTFOLIOS):
                    n_etf = 4 if variant == "stocks_and_etfs" else 0
                    cols = np.concatenate([rng.choice(stocks, CLUSTER_SIZE - n_etf, replace=False),
                                           rng.choice(etfs, n_etf, replace=False)]).astype(int)
                    lab = labels_from(health.cluster(health.shrunk_correlation(past[:, cols])[0]), len(cols))
                    lab_next = labels_from(health.cluster(health.shrunk_correlation(fwd[:, cols])[0]), len(cols))
                    sec_lab = np.array([sector[j] if meta[d.ids[j]]["type"] == "STOCK" and sector[j] else f"own{k}"
                                        for k, j in enumerate(cols)])
                    future = sample_correlation(fwd[:, cols])
                    w_e, b_e = within_between(future, lab)
                    w_s, b_s = within_between(future, sec_lab)
                    sizes = np.bincount(lab)
                    sens = {}
                    if variant == "stocks_only":
                        corr_past = health.shrunk_correlation(past[:, cols])[0]
                        for th in THRESHOLDS:
                            lt = labels_from(health.cluster(corr_past, th), len(cols))
                            st = np.bincount(lt)
                            w_t, b_t = within_between(future, lt)
                            sens[th] = {"grouped": int(st[st > 1].sum()), "within": w_t, "between": b_t}
                    clus[variant].append({
                        "sens": sens,
                        # ARI is only informative when either grouping has a group of 2+: two all-
                        # singleton groupings score 1 by convention, which would flatter stability.
                        "has_group": bool((sizes > 1).any() or (np.bincount(lab_next) > 1).any()),
                        "groups": int(len(sizes)), "grouped": int(sizes[sizes > 1].sum()),
                        "etf_only_groups": int(sum(1 for g in range(len(sizes)) if sizes[g] > 1
                                                   and all(meta[d.ids[cols[k]]]["type"] == "ETF" for k in np.where(lab == g)[0]))),
                        "multi_groups": int(np.sum(sizes > 1)),
                        "engine_within": w_e, "engine_between": b_e, "sector_within": w_s, "sector_between": b_s,
                        "ari_next_window": adjusted_rand(lab, lab_next), "ari_vs_sector": adjusted_rand(lab, sec_lab),
                    })
            print(f"  origin {d.calendar[t]} done", file=sys.stderr)

        all_cases = [c for k in KINDS for c in by_kind[k]]
        suggestions = summarise(all_cases)
        suggestions["by_kind"] = {k: summarise(v)["strategies"]["best"] | {"cases": len(v)} for k, v in by_kind.items() if v}

        def mean(key, rows):
            v = [r[key] for r in rows if r[key] is not None]
            return round(float(np.mean(v)), 4) if v else None

        def clustering_summary(rows):
            with_groups = [c for c in rows if c["engine_within"] is not None]
            with_sectors = [c for c in rows if c["sector_within"] is not None]
            return {
                "portfolios": len(rows),
                "groups_mean": mean("groups", rows),
                "grouped_securities_mean": mean("grouped", rows),  # securities in a group of 2+
                "multi_member_groups": int(sum(c["multi_groups"] for c in rows)),
                "etf_only_groups": int(sum(c["etf_only_groups"] for c in rows)),
                "with_a_multi_member_group": len(with_groups),
                "future_correlation": {
                    "engine": {"within": mean("engine_within", with_groups), "between": mean("engine_between", with_groups),
                               "n": len(with_groups)},
                    "sector": {"within": mean("sector_within", with_sectors), "between": mean("sector_between", with_sectors),
                               "n": len(with_sectors)},
                },
                "ari_next_window_mean": mean("ari_next_window", [c for c in rows if c["has_group"]]),
                "ari_next_window_n": sum(1 for c in rows if c["has_group"]),
                "ari_vs_sector_mean": mean("ari_vs_sector", rows),
            }

        clustering = {"portfolio_size": CLUSTER_SIZE, "min_correlation": health.CLUSTER_MIN_CORRELATION,
                      **{v: clustering_summary(rows) for v, rows in clus.items()}}
        sens_rows = clus["stocks_only"]
        clustering["stocks_only_thresholds"] = {
            str(th): {
                "grouped_securities_mean": round(float(np.mean([r["sens"][th]["grouped"] for r in sens_rows])), 3),
                "with_a_group": sum(1 for r in sens_rows if r["sens"][th]["within"] is not None),
                "future_within": mean("within", [r["sens"][th] for r in sens_rows]),
                "future_between": mean("between", [r["sens"][th] for r in sens_rows if r["sens"][th]["within"] is not None]),
            }
            for th in THRESHOLDS
        }
        metrics = {"suggestions": suggestions, "clustering": clustering}
        params = {
            "history_days": HISTORY, "horizon_days": HORIZON, "step_days": STEP, "add_share": ADD_SHARE,
            "per_kind": PER_KIND, "kinds": list(KINDS), "cluster_portfolios": CLUSTER_PORTFOLIOS, "cluster_variants": list(CLUSTER_VARIANTS),
            "cluster_size": CLUSTER_SIZE, "min_past": MIN_PAST, "min_fwd": MIN_FWD, "seed": SEED,
            "volatility_input": "historical (past step-4 forecasts are not stored)",
            "mix_cap": optimizer.MIX_CAP,
            "headline_rule": "calmest category that lowers estimated volatility (since 2026-12-08)",
            "headline_rule_chosen_on_data_to": HEADLINE_RULE_CHOSEN_ON_DATA_TO,
        }
        eval_from, eval_to = d.calendar[origins[0]], d.calendar[origins[-1] + HORIZON]
        summary = {"job": "backtest", "origins": len(origins), "eval": [eval_from.isoformat(), eval_to.isoformat()],
                   "seconds": round(time.monotonic() - t_start, 1), "metrics": metrics}
        if write:
            run_id = await conn.fetchval(
                """
                insert into public.model_runs (job, started_at, data_from, data_to, eval_from, eval_to, params, metrics, notes)
                values ('backtest', $1, $2, $3, $4, $5, $6, $7, $8) returning id
                """,
                started, d.calendar[origins[0] - HISTORY], d.calendar[-1], eval_from, eval_to, params, metrics,
                f"{len(origins)} origins {STEP} trading days apart, {HORIZON}-day outcomes (overlapping); synthetic portfolios.",
            )
            summary["run_id"] = str(run_id)
        return summary
    finally:
        await conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m jobs.backtest")
    parser.add_argument("--no-write", action="store_true", help="evaluate and print, don't write to the database")
    args = parser.parse_args()
    try:
        print(json.dumps(asyncio.run(main_async(not args.no_write)), indent=2, default=str))
    except Exception as exc:  # noqa: BLE001
        print(f"FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
