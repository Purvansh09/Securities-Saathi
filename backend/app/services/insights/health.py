"""Phase 4 step 2: portfolio health check. Pure functions, no DB and no clock.

What it measures, all from daily closing prices (jobs/prices_backfill.py) over a lookback window:
- concentration: largest holding, top 5, largest sector, asset classes, and the "effective
  number of holdings" 1 / sum(w^2) (the inverse Herfindahl index; 10 equal holdings -> 10,
  one 90% holding plus nine small ones -> about 1.2);
- risk: annualised volatility, beta against the Nifty 50, maximum drawdown;
- correlation clusters: holdings that move together, so "N holdings behave like M groups".

Conventions, chosen so every number can be defended:
- Daily log returns, annualised with sqrt(252) trading days.
- A return is only taken between two consecutive exchange trading days (the Nifty 50 calendar)
  that both have a price. Nothing is forward-filled: a security that didn't trade gets no return
  that day, rather than a fake 0%.
- Returns on days in price_flags (JUMP: likely an unadjusted split/bonus; GAP: after a long
  absence) are dropped. Otherwise a 1:1 bonus would show up as a -69% day.
- The portfolio series applies TODAY'S weights to past returns ("how would the current portfolio
  have behaved"), the usual basis for a risk report. It is not the investor's actual history.
- This is description, not prediction (rule 17): nothing here says what will happen next.

Correlation is shrunk (Ledoit & Wolf 2004; Schaefer & Strimmer 2005 for the correlation form, see
shrunk_correlation). With ~250 days and up to a few dozen holdings the plain sample correlation is
noisy; shrinking it toward "uncorrelated" by a data-chosen amount removes spurious structure.
Plain numpy, no scipy/scikit-learn, to keep the API light.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

import numpy as np

TRADING_DAYS = 252
MIN_OBSERVATIONS = 60  # fewer daily returns than this (about 3 months) is too little to measure
# Two groups merge while their average pairwise correlation is at least this. Two ETFs on the same
# index sit at ~0.99; large-cap stocks in one sector typically 0.5-0.7.
# Lowered from 0.7 to 0.6 on 2026-12-08 (user's decision) on the step-8 backtest: at 0.7 only 12 of
# 200 random 20-stock portfolios had any group (most groups were same-index ETFs); at 0.6, 49 did, and
# those groups still held up over the next 3 months (correlation 0.64 within vs 0.26 between).
CLUSTER_MIN_CORRELATION = 0.6

# Rules of thumb for the findings list. Not regulatory limits; named here so they're easy to find,
# explain in the viva, and change.
SINGLE_HOLDING_PCT = 20.0
SECTOR_PCT = 30.0
HIGH_BETA = 1.2
VOL_VS_MARKET = 1.25  # portfolio volatility above 1.25x the Nifty 50's
FEW_EFFECTIVE_HOLDINGS = 5.0


# --- Return series ------------------------------------------------------------------------------


def return_matrix(
    calendar: list[date],
    series: list[list[tuple[date, Decimal]]],
    flagged: list[set[date]] | None = None,
) -> np.ndarray:
    """(len(calendar)-1) x n matrix of daily log returns; NaN where there is no valid return.
    Row t is the return from calendar[t] to calendar[t+1]."""
    index = {d: i for i, d in enumerate(calendar)}
    T, n = len(calendar), len(series)
    prices = np.full((T, n), np.nan)
    for j, pts in enumerate(series):
        for d, p in pts:
            i = index.get(d)
            if i is not None and p > 0:
                prices[i, j] = float(p)
    with np.errstate(invalid="ignore", divide="ignore"):
        r = np.log(prices[1:] / prices[:-1])  # NaN if either side is missing
    for j, days in enumerate(flagged or []):
        for d in days:
            i = index.get(d)
            if i is not None and i > 0:
                r[i - 1, j] = np.nan
    return r


def index_returns(calendar: list[date], closes: dict[date, Decimal]) -> np.ndarray:
    return return_matrix(calendar, [[(d, closes[d]) for d in calendar if d in closes]])[:, 0]


def portfolio_returns(r: np.ndarray, weights: np.ndarray) -> np.ndarray:
    """Weighted daily return. On a day some holdings have no return, the others' weights are
    scaled up to sum to 1 (rather than counting the missing ones as 0%)."""
    valid = ~np.isnan(r)
    w = np.where(valid, weights, 0.0)
    total = w.sum(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        out = (np.where(valid, r, 0.0) * w).sum(axis=1) / total
    out[total == 0] = np.nan
    return out


# --- Risk measures ------------------------------------------------------------------------------


def observations(r: np.ndarray) -> int:
    return int(np.count_nonzero(~np.isnan(r)))


def annualised_volatility(r: np.ndarray) -> float | None:
    x = r[~np.isnan(r)]
    if len(x) < MIN_OBSERVATIONS:
        return None
    return float(np.std(x, ddof=1) * math.sqrt(TRADING_DAYS))


def beta(r: np.ndarray, market: np.ndarray) -> float | None:
    """cov(r, m) / var(m) over days where both have a return."""
    ok = ~np.isnan(r) & ~np.isnan(market)
    if ok.sum() < MIN_OBSERVATIONS:
        return None
    x, m = r[ok], market[ok]
    var_m = np.var(m, ddof=1)
    return None if var_m == 0 else float(np.cov(x, m, ddof=1)[0, 1] / var_m)


@dataclass(frozen=True)
class Drawdown:
    depth: float  # 0.25 = fell 25% from its peak
    peak_index: int  # index into the price path (0 = start of the window)
    trough_index: int


def max_drawdown(r: np.ndarray) -> Drawdown | None:
    """Largest fall from a running peak of the value path exp(cumsum(r)). Missing days count as
    no change, which is what a value path does on a day with no trade."""
    if observations(r) < MIN_OBSERVATIONS:
        return None
    path = np.exp(np.concatenate([[0.0], np.cumsum(np.nan_to_num(r))]))
    peaks = np.maximum.accumulate(path)
    dd = 1.0 - path / peaks
    trough = int(np.argmax(dd))
    peak = int(np.argmax(path[: trough + 1]))
    return Drawdown(float(dd[trough]), peak, trough)


def growth_path(r: np.ndarray, start: float = 100.0) -> list[float] | None:
    """Value of `start` invested at the first day of the window, on each day of the calendar
    (len(r) + 1 points), from the same log-return path max_drawdown uses."""
    if observations(r) < MIN_OBSERVATIONS:
        return None
    return [float(x) for x in start * np.exp(np.concatenate([[0.0], np.cumsum(np.nan_to_num(r))]))]


# --- Correlation and clustering -----------------------------------------------------------------


def shrunk_correlation(r: np.ndarray) -> tuple[np.ndarray, float]:
    """Correlation matrix of the columns of r (NaN allowed), shrunk toward zero correlation, and the
    shrinkage intensity in [0, 1] (0 = sample correlation kept, 1 = all correlation treated as noise).

    Intensity: the Ledoit-Wolf optimal formula in the form Schaefer & Strimmer (2005) give for
    correlation matrices, lambda = sum Var(r_ij) / sum r_ij^2 over the off-diagonal entries only.
    Plain Ledoit-Wolf toward a scaled identity also counts the diagonal's sampling noise, which
    for fat-tailed series (gold, silver, small caps) is large even though a correlation diagonal
    is exactly 1; with only a few holdings that swamped the signal and shrank everything to 0.

    Each column is standardised on its own valid days and missing days are set to 0 (its mean), so
    a security that didn't trade on a day neither adds nor removes co-movement."""
    p = r.shape[1]
    mean = np.nanmean(r, axis=0)
    std = np.nanstd(r, axis=0, ddof=1)
    std[std == 0] = 1.0
    z = np.nan_to_num((r - mean) / std)
    n = z.shape[0]
    if p < 2 or n < 3:
        return np.eye(p), 0.0
    w_bar = z.T @ z / n  # mean over days of z_ki * z_kj
    sample = n / (n - 1) * w_bar
    # sum_k (z_ki z_kj - w_bar_ij)^2, without building the n x p x p array
    spread = (z**2).T @ (z**2) - n * w_bar**2
    var = n / (n - 1) ** 3 * spread
    off = ~np.eye(p, dtype=bool)
    denom = float(np.sum(sample[off] ** 2))
    shrinkage = 1.0 if denom == 0 else float(min(1.0, max(0.0, np.sum(var[off]) / denom)))
    corr = (1 - shrinkage) * sample
    np.fill_diagonal(corr, 1.0)
    return corr, shrinkage


def cluster(corr: np.ndarray, min_correlation: float = CLUSTER_MIN_CORRELATION) -> list[list[int]]:
    """Average-linkage agglomerative clustering on correlation: repeatedly merge the two groups
    with the highest average pairwise correlation, until no pair reaches `min_correlation`.
    Deterministic and easy to explain; n is small (one row per holding)."""
    groups = [[i] for i in range(corr.shape[0])]
    while len(groups) > 1:
        best, pair = -2.0, None
        for a in range(len(groups)):
            for b in range(a + 1, len(groups)):
                avg = float(corr[np.ix_(groups[a], groups[b])].mean())
                if avg > best:
                    best, pair = avg, (a, b)
        if best < min_correlation:
            break
        a, b = pair
        groups[a] = sorted(groups[a] + groups[b])
        del groups[b]
    groups.sort(key=lambda g: (-len(g), g))
    return groups


def average_correlation(corr: np.ndarray, members: list[int]) -> float | None:
    if len(members) < 2:
        return None
    sub = corr[np.ix_(members, members)]
    k = len(members)
    return float((sub.sum() - k) / (k * (k - 1)))


def effective_holdings(weights: list[float]) -> float | None:
    s = sum(w * w for w in weights)
    return None if s == 0 else 1.0 / s


# --- The whole report ---------------------------------------------------------------------------


@dataclass
class HoldingIn:
    key: str  # ISIN
    name: str
    type: str
    sector: str | None
    value: Decimal
    prices: list[tuple[date, Decimal]] = field(default_factory=list)
    flagged: set[date] = field(default_factory=set)


@dataclass
class HoldingRisk:
    key: str
    weight: float
    observations: int
    excluded_returns: int  # flagged days dropped
    volatility: float | None
    beta: float | None
    drawdown: Drawdown | None
    group: int | None = None  # index into HealthResult.groups
    analysed: bool = False
    forecast_volatility: float | None = None  # next ~21 trading days, from jobs/volatility.py


@dataclass
class Group:
    members: list[str]  # keys
    weight: float
    avg_correlation: float | None


@dataclass
class Finding:
    code: str
    keys: list[str]
    numbers: dict[str, float]


@dataclass
class HealthResult:
    calendar: list[date]
    holdings: list[HoldingRisk]
    total_value: Decimal
    covered_weight: float
    portfolio_volatility: float | None
    portfolio_beta: float | None
    portfolio_drawdown: Drawdown | None
    market_volatility: float | None
    market_drawdown: Drawdown | None
    effective_holdings: float | None
    top5_weight: float
    largest_sector: tuple[str, float] | None
    asset_classes: list[tuple[str, float]]
    groups: list[Group]
    shrinkage: float | None
    findings: list[Finding]
    # sqrt(w' D C D w): forecast volatilities D, the shrunk correlation C, today's weights w (over
    # the analysed holdings). None unless every analysed holding has a forecast.
    portfolio_forecast_volatility: float | None = None
    # Growth of 100 over the window: today's analysed holdings at today's weights, and the index.
    portfolio_growth: list[float] | None = None
    market_growth: list[float] | None = None


def portfolio_volatility_from(vols: np.ndarray, corr: np.ndarray, weights: np.ndarray) -> float:
    cov = np.outer(vols, vols) * corr
    return float(math.sqrt(max(weights @ cov @ weights, 0.0)))


def analyse(
    holdings: list[HoldingIn],
    calendar: list[date],
    market_closes: dict[date, Decimal],
    forecasts: dict[str, float] | None = None,
) -> HealthResult:
    total = sum((h.value for h in holdings), Decimal(0))
    weights = [float(h.value / total) if total else 0.0 for h in holdings]

    market = index_returns(calendar, market_closes) if len(calendar) > 1 else np.array([])
    r = (
        return_matrix(calendar, [h.prices for h in holdings], [h.flagged for h in holdings])
        if len(calendar) > 1
        else np.empty((0, len(holdings)))
    )
    in_window = set(calendar[1:])

    risks: list[HoldingRisk] = []
    for j, h in enumerate(holdings):
        col = r[:, j]
        risk = HoldingRisk(
            key=h.key,
            weight=weights[j],
            observations=observations(col),
            excluded_returns=len(h.flagged & in_window),
            volatility=annualised_volatility(col),
            beta=beta(col, market) if len(market) else None,
            drawdown=max_drawdown(col),
        )
        risk.analysed = risk.observations >= MIN_OBSERVATIONS
        risks.append(risk)

    idx = [j for j, k in enumerate(risks) if k.analysed]
    covered = sum(weights[j] for j in idx)

    forecasts = forecasts or {}
    for k in risks:
        k.forecast_volatility = forecasts.get(k.key)

    p_vol = p_beta = p_dd = p_fc = p_growth = None
    groups: list[Group] = []
    shrinkage = None
    if idx and covered > 0:
        sub = r[:, idx]
        w = np.array([weights[j] for j in idx]) / covered
        pr = portfolio_returns(sub, w)
        p_vol = annualised_volatility(pr)
        p_beta = beta(pr, market) if len(market) else None
        p_dd = max_drawdown(pr)
        p_growth = growth_path(pr)
        corr = np.eye(1)
        if len(idx) >= 2:
            corr, shrinkage = shrunk_correlation(sub)
            for g, members in enumerate(cluster(corr)):
                keys = [holdings[idx[m]].key for m in members]
                for m in members:
                    risks[idx[m]].group = g
                groups.append(Group(keys, sum(weights[idx[m]] for m in members), average_correlation(corr, members)))
        else:
            risks[idx[0]].group = 0
            groups.append(Group([holdings[idx[0]].key], weights[idx[0]], None))
        fc = [risks[j].forecast_volatility for j in idx]
        if all(f is not None for f in fc):
            p_fc = portfolio_volatility_from(np.array(fc), corr, w)

    # Concentration (from values, not prices: holds even without price history).
    by_weight = sorted(range(len(holdings)), key=lambda j: -weights[j])
    sectors: dict[str, float] = {}
    classes: dict[str, float] = {}
    for j, h in enumerate(holdings):
        classes[h.type] = classes.get(h.type, 0.0) + weights[j]
        if h.type == "STOCK" and h.sector:  # funds and ETFs are already spread across sectors
            sectors[h.sector] = sectors.get(h.sector, 0.0) + weights[j]
    largest_sector = max(sectors.items(), key=lambda kv: (kv[1], kv[0])) if sectors else None

    result = HealthResult(
        calendar=calendar,
        holdings=risks,
        total_value=total,
        covered_weight=covered,
        portfolio_volatility=p_vol,
        portfolio_beta=p_beta,
        portfolio_drawdown=p_dd,
        market_volatility=annualised_volatility(market) if len(market) else None,
        market_drawdown=max_drawdown(market) if len(market) else None,
        effective_holdings=effective_holdings(weights),
        top5_weight=sum(weights[j] for j in by_weight[:5]),
        largest_sector=largest_sector,
        asset_classes=sorted(classes.items(), key=lambda kv: (-kv[1], kv[0])),
        groups=groups,
        shrinkage=shrinkage,
        findings=[],
        portfolio_forecast_volatility=p_fc,
        portfolio_growth=p_growth,
        market_growth=growth_path(market) if len(market) else None,
    )
    result.findings = findings(result, holdings)
    return result


def findings(res: HealthResult, holdings: list[HoldingIn]) -> list[Finding]:
    """Structured observations with a code and the numbers behind them. The explanation layer
    (step 7) turns these into sentences and may not add figures of its own (rule 16)."""
    out: list[Finding] = []
    for h, k in zip(holdings, res.holdings):
        if k.weight * 100 > SINGLE_HOLDING_PCT:
            out.append(Finding("SINGLE_HOLDING_CONCENTRATION", [h.key], {"weight_pct": k.weight * 100, "limit_pct": SINGLE_HOLDING_PCT}))
    if res.largest_sector and res.largest_sector[1] * 100 > SECTOR_PCT:
        name, w = res.largest_sector
        keys = [h.key for h in holdings if h.type == "STOCK" and h.sector == name]
        out.append(Finding("SECTOR_CONCENTRATION", keys, {"weight_pct": w * 100, "limit_pct": SECTOR_PCT}))
    for g in res.groups:
        if len(g.members) >= 2:
            out.append(
                Finding("CORRELATED_GROUP", g.members, {"weight_pct": g.weight * 100, "avg_correlation": g.avg_correlation or 0.0, "count": len(g.members)})
            )
    analysed = sum(1 for k in res.holdings if k.analysed)
    if analysed >= 3 and len(res.groups) < analysed:
        out.append(Finding("FEWER_GROUPS_THAN_HOLDINGS", [], {"holdings": analysed, "groups": len(res.groups)}))
    if res.effective_holdings is not None and len(holdings) >= 2 and res.effective_holdings < FEW_EFFECTIVE_HOLDINGS:
        out.append(Finding("FEW_EFFECTIVE_HOLDINGS", [], {"effective_holdings": res.effective_holdings, "holdings": len(holdings)}))
    if res.portfolio_beta is not None and res.portfolio_beta > HIGH_BETA:
        out.append(Finding("HIGH_BETA", [], {"beta": res.portfolio_beta, "limit": HIGH_BETA}))
    if res.portfolio_volatility and res.market_volatility and res.portfolio_volatility > VOL_VS_MARKET * res.market_volatility:
        out.append(
            Finding("MORE_VOLATILE_THAN_MARKET", [], {"volatility_pct": res.portfolio_volatility * 100, "market_volatility_pct": res.market_volatility * 100})
        )
    return out
