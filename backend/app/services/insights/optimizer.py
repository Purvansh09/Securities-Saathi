"""Phase 4 step 6: "what to add next", as portfolio analysis over fixed categories (rule 18).

Question answered: if new money worth `add_share` of today's portfolio went into one broad category
(large caps, gold, government bonds, ...), how would the portfolio's estimated volatility,
diversification and past drawdown change? And which mix of categories would lower estimated
volatility the most?

Design choices (defended in CLAUDE.md, Phase 4 step 6):
- Volatility only. No expected returns anywhere, so no max-Sharpe: estimating returns is the
  return prediction rule 17 forbids. The objective is minimum variance.
- Categories, not securities. Each category's risk is measured with the price history of one
  liquid ETF tracking it (the "proxy"); the proxy is a data source, not a recommendation.
- Existing holdings are fixed: the user adds money, nothing is sold.
- Covariance = D C D: C is the health check's shrunk correlation over holdings + candidates,
  D the step-4 forecast volatility where one exists (else the historical one). Same definition as
  the health check's portfolio forecast; the "before" figure can differ from the Health tab's by a
  little, because here the shrinkage intensity is estimated over holdings and categories together
  (one consistent matrix is needed for the before/after comparison).
- The mix is a small convex QP (x >= 0, sum x = add_share, x <= cap), solved with projected
  gradient in numpy so the API stays light (rule 15 spirit: no cvxpy/scipy/PyPortfolioOpt in the
  API). jobs/tests cross-checks it against scipy's SLSQP.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date

import numpy as np

from app.services.insights import health

DEFAULT_ADD_SHARE = 0.10  # new money as a share of today's portfolio value (API offers 5/10/20/30%)
# Rule of thumb: no single category gets more than half of the new money in the mix, so the
# minimum-variance answer can't collapse into "put it all in the bond ETF".
MIX_CAP = 0.5


@dataclass(frozen=True)
class Candidate:
    isin: str  # the proxy ETF's ISIN (rule 3: ISIN identifies everything)
    proxy_symbol: str
    category: str
    asset_class: str  # EQUITY | GOLD | SILVER | DEBT | INTERNATIONAL


# Fixed candidate set, chosen 2026-12-07: one category per broad market segment, sector or asset
# class, each measured with the most liquid NSE ETF tracking it (median daily traded value,
# Nov 2025 - Dec 2026). Liquid/overnight ETFs are left out: their near-zero volatility makes
# "hold cash" the trivial minimum-variance answer.
CANDIDATES: tuple[Candidate, ...] = (
    Candidate("INF204KB14I2", "NIFTYBEES", "Large caps (Nifty 50)", "EQUITY"),
    Candidate("INF732E01045", "JUNIORBEES", "Next 50 large caps", "EQUITY"),
    Candidate("INF204KB1V68", "MID150BEES", "Mid caps (Midcap 150)", "EQUITY"),
    Candidate("INF179KC1FB2", "HDFCSML250", "Small caps (Smallcap 250)", "EQUITY"),
    Candidate("INF204KB15I9", "BANKBEES", "Banking sector", "EQUITY"),
    Candidate("INF204KB15V2", "ITBEES", "IT sector", "EQUITY"),
    Candidate("INF204KC1089", "PHARMABEES", "Pharma sector", "EQUITY"),
    Candidate("INF109KC19V3", "FMCGIETF", "FMCG sector", "EQUITY"),
    Candidate("INF204KC1337", "AUTOBEES", "Auto sector", "EQUITY"),
    Candidate("INF109KC19W1", "METALIETF", "Metals sector", "EQUITY"),
    Candidate("INF204KB17I5", "GOLDBEES", "Gold", "GOLD"),
    Candidate("INF204KC1402", "SILVERBEES", "Silver", "SILVER"),
    Candidate("INF247L01AP3", "MON100", "US tech (Nasdaq 100)", "INTERNATIONAL"),
    Candidate("INF204KB1882", "LTGILTBEES", "Government bonds (8-13 yr)", "DEBT"),
)


@dataclass(frozen=True)
class Series:
    """A holding or candidate's inputs: today's value (0 for a candidate), prices, flagged days."""

    key: str
    value: float
    prices: list
    flagged: set = field(default_factory=set)
    forecast_volatility: float | None = None


@dataclass
class PortfolioRisk:
    estimated_volatility: float | None  # sqrt(w' D C D w), forecast vols where available
    historical_volatility: float | None  # today's weights replayed over the window
    max_drawdown: float | None


@dataclass
class CandidateResult:
    candidate: Candidate
    analysed: bool
    volatility: float | None  # the category's own estimated volatility
    correlation_with_portfolio: float | None
    after: PortfolioRisk | None
    already_held_weight: float  # share of today's portfolio already in this proxy ETF
    code: str | None  # LOWERS_VOLATILITY | RAISES_VOLATILITY
    headline: bool = False  # the one category the page leads with; see headline_pick()


@dataclass
class MixResult:
    weights: dict[str, float]  # proxy ISIN -> share of the NEW money (sums to 1)
    after: PortfolioRisk


@dataclass
class SuggestionResult:
    add_share: float
    covered_weight: float  # share of today's value with enough history to be measured
    holdings_analysed: int
    shrinkage: float | None
    before: PortfolioRisk | None
    candidates: list[CandidateResult]
    mix: MixResult | None
    notes: list[str]


# --- Maths --------------------------------------------------------------------------------------


def project_capped_simplex(y: np.ndarray, total: float, cap: float) -> np.ndarray:
    """Euclidean projection of y onto {x : 0 <= x <= cap, sum x = total} (needs total <= n*cap).
    The projection is clip(y - tau, 0, cap) for the tau that makes the sum right; the sum falls
    monotonically in tau, so bisection finds it."""
    lo, hi = float(np.min(y)) - cap - 1.0, float(np.max(y)) + 1.0
    for _ in range(200):
        tau = (lo + hi) / 2
        s = np.clip(y - tau, 0.0, cap).sum()
        if s > total:
            lo = tau
        else:
            hi = tau
    return np.clip(y - (lo + hi) / 2, 0.0, cap)


def min_variance_addition(cov: np.ndarray, fixed: np.ndarray, total: float, cap: float, iters: int = 20000) -> np.ndarray:
    """Minimise w' cov w with w = [fixed, x] over x >= 0, sum x = total, x <= cap.

    f(x) = x' S x + 2 b' x + const, with S the candidates' block and b = cov[cand, held] @ fixed.
    Projected gradient with step 1/L (L = 2 * largest eigenvalue of S) never increases f and
    converges for this convex problem; n is ~14, so 20k iterations take milliseconds."""
    h = len(fixed)
    S = cov[h:, h:]
    b = cov[h:, :h] @ fixed if h else np.zeros(S.shape[0])
    n = S.shape[0]
    L = 2.0 * float(np.max(np.linalg.eigvalsh(S))) or 1.0
    x = project_capped_simplex(np.full(n, total / n), total, cap)
    for _ in range(iters):
        nxt = project_capped_simplex(x - (2.0 * (S @ x + b)) / L, total, cap)
        if np.max(np.abs(nxt - x)) < 1e-13:
            x = nxt
            break
        x = nxt
    return x


def _risk(r: np.ndarray, cov: np.ndarray, w: np.ndarray) -> PortfolioRisk:
    pr = health.portfolio_returns(r, w)
    dd = health.max_drawdown(pr)
    return PortfolioRisk(
        estimated_volatility=float(math.sqrt(max(w @ cov @ w, 0.0))),
        historical_volatility=health.annualised_volatility(pr),
        max_drawdown=dd.depth if dd else None,
    )


def headline_pick(results: list[CandidateResult]) -> CandidateResult | None:
    """The category the page leads with: the calmest one (lowest own estimated volatility) among those
    that lower the portfolio's estimated volatility.

    Changed 2026-12-08 (user's decision) on the step-8 backtest: leading with the lowest *estimated
    portfolio volatility after adding* (which also weighs correlation) agreed with this rule in 535 of
    600 replayed cases, and in the other 65 -- where past correlation favoured gold or silver over
    bonds -- it did worse 91% of the time (+0.82 pts realised volatility). Correlation still orders the
    full table, where it ranked categories better than own volatility did (Spearman 0.61 vs 0.44)."""
    eligible = [c for c in results if c.analysed and c.code == "LOWERS_VOLATILITY" and c.volatility is not None]
    return min(eligible, key=lambda c: (c.volatility, c.candidate.category), default=None)


def suggest(
    holdings: list[Series],
    candidates: list[tuple[Candidate, Series]],
    calendar: list[date],
    add_share: float = DEFAULT_ADD_SHARE,
    cap: float = MIX_CAP,
    returns: np.ndarray | None = None,
) -> SuggestionResult:
    """`returns`: an already-built return matrix (rows = days, columns = holdings then candidates),
    used instead of the Series' prices. jobs/backtest.py replays this same function as of past dates."""
    notes = [
        "Each category is measured with one ETF's price history; that ETF is the data source, not a pick.",
        "Estimated volatility uses the step-4 forecasts (next ~21 trading days) and past correlations; it is not a return forecast.",
        "Existing holdings stay as they are; only new money is added.",
    ]
    total = sum(h.value for h in holdings)
    series = [h for h in holdings] + [s for _, s in candidates]
    if (returns is None and len(calendar) < 2) or not series:
        return SuggestionResult(add_share, 0.0, 0, None, None, [], None, notes)
    r = returns if returns is not None else health.return_matrix(calendar, [s.prices for s in series], [s.flagged for s in series])
    ok = [health.observations(r[:, j]) >= health.MIN_OBSERVATIONS for j in range(len(series))]
    nh = len(holdings)
    held = [j for j in range(nh) if ok[j] and total > 0]
    cand = [j for j in range(nh, len(series)) if ok[j]]
    covered = sum(holdings[j].value for j in held) / total if total else 0.0

    cols = held + cand
    if not cols:
        return SuggestionResult(add_share, covered, 0, None, None, [], None, notes)
    sub = r[:, cols]
    corr, shrinkage = health.shrunk_correlation(sub) if len(cols) >= 2 else (np.eye(1), None)
    vols = np.array([series[j].forecast_volatility or health.annualised_volatility(r[:, j]) for j in cols])
    cov = np.outer(vols, vols) * corr

    w0 = np.array([holdings[j].value for j in held]) / (covered * total) if held else np.zeros(0)
    h = len(held)
    k = len(cand)
    before = _risk(sub[:, :h], cov[:h, :h], w0) if h else None
    if before is None:
        notes.append("None of your holdings has enough price history yet, so there is nothing to compare against.")

    held_by_isin = {holdings[j].key: holdings[j].value / total for j in range(nh)} if total else {}
    results: list[CandidateResult] = []
    analysed_pos = {j: i for i, j in enumerate(cand)}
    for i, (c, _) in enumerate(candidates):
        j = nh + i
        already = held_by_isin.get(c.isin, 0.0)
        if j not in analysed_pos:
            results.append(CandidateResult(c, False, None, None, None, already, None))
            continue
        q = h + analysed_pos[j]
        after = None
        rho = None
        code = None
        if h:
            w = np.zeros(h + k)
            w[:h] = (1 - add_share) * w0
            w[q] = add_share
            after = _risk(sub, cov, w)
            cov_cp = float(cov[q, :h] @ w0)
            rho = cov_cp / (vols[q] * before.estimated_volatility) if before.estimated_volatility else None
            code = "LOWERS_VOLATILITY" if after.estimated_volatility < before.estimated_volatility else "RAISES_VOLATILITY"
        results.append(CandidateResult(c, True, float(vols[q]), rho, after, already, code))

    pick = headline_pick(results)
    if pick is not None:
        pick.headline = True

    mix = None
    if h and k >= 2 and k * cap >= 1:
        x = min_variance_addition(cov, (1 - add_share) * w0, add_share, cap * add_share)
        w = np.concatenate([(1 - add_share) * w0, x])
        by_isin = {candidates[j - nh][0].isin: float(x[i] / add_share) for i, j in enumerate(cand)}
        mix = MixResult({isin: v for isin, v in by_isin.items() if v >= 0.005}, _risk(sub, cov, w))
    return SuggestionResult(add_share, covered, h, shrinkage, before, results, mix, notes)
