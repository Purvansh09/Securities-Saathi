"""Insights response models (Phase 4). Numbers are decimal strings like everywhere else (rule 4):
percentages already x100, betas and correlations as plain ratios."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.security import SecurityType


class HoldingHealth(BaseModel):
    isin: str
    symbol: str | None
    name: str
    type: SecurityType
    weight_pct: str
    analysed: bool  # False: fewer than `min_observations` daily returns in the window
    observations: int
    excluded_returns: int  # days dropped because of a price flag (likely split/bonus, or a gap)
    volatility_pct: str | None
    beta: str | None
    max_drawdown_pct: str | None
    group: int | None  # index into clusters.groups
    forecast_volatility_pct: str | None  # next ~21 trading days (Phase 4 step 4)


class RiskSummary(BaseModel):
    volatility_pct: str | None
    beta: str | None
    max_drawdown_pct: str | None
    drawdown_peak: date | None
    drawdown_trough: date | None


class Weighted(BaseModel):
    key: str
    name: str | None = None
    weight_pct: str


class Concentration(BaseModel):
    holdings_count: int
    effective_holdings: str | None  # 1 / sum(w^2)
    largest_holding: Weighted | None
    top5_weight_pct: str
    largest_sector: Weighted | None  # among stocks; funds and ETFs aren't assigned a sector
    asset_classes: list[Weighted]


class CorrelationGroup(BaseModel):
    isins: list[str]
    weight_pct: str
    avg_correlation: str | None


class Clusters(BaseModel):
    min_correlation: str
    shrinkage: str | None  # Ledoit-Wolf intensity: 0 = plain sample correlation, 1 = all shrunk away
    holdings_analysed: int
    groups: list[CorrelationGroup]


class Finding(BaseModel):
    code: str
    isins: list[str]
    numbers: dict[str, str]


class VolForecastInfo(BaseModel):
    model: str  # the model with the best walk-forward QLIKE in the latest run
    as_of: date
    horizon_days: int
    run_id: str
    portfolio_volatility_pct: str | None
    # the run's walk-forward scores, so the page can say how good the forecast has been
    qlike: str | None
    qlike_vs_trailing_pct: str | None
    mae_vol_pts: str | None


class GrowthPoint(BaseModel):
    """Value of 100 invested at the start of the window. `portfolio` is today's analysed holdings
    at today's weights (not the user's actual past portfolio); None where there's too little data."""

    date: date
    portfolio: str | None
    benchmark: str | None


class HealthReport(BaseModel):
    as_of: date
    period: str
    start_date: date | None
    end_date: date | None
    trading_days: int
    min_observations: int
    value_covered_pct: str  # share of the portfolio with enough price history to measure
    portfolio: RiskSummary
    benchmark: RiskSummary
    benchmark_name: str
    concentration: Concentration
    clusters: Clusters
    holdings: list[HoldingHealth]
    findings: list[Finding]
    forecast: VolForecastInfo | None  # None until jobs/volatility.py has run
    growth: list[GrowthPoint] = []


# --- Tax timing (step 3) ------------------------------------------------------------------------


class TaxCostOut(BaseModel):
    fy: str
    tax: str  # flat-rate tax incl. cess; negative = lowers that year's tax
    slab_income: str  # change in income taxed at the person's slab


class LotTiming(BaseModel):
    isin: str
    symbol: str | None
    name: str
    type: SecurityType
    asset_basis: str
    classification_certain: bool
    position_in_fifo: int
    units_before: str
    acquired_on: date
    quantity: str
    cost: str
    value: str
    gain: str
    term_now: str
    rule_now: str
    rate_now_pct: str | None
    tax_if_sold_now: TaxCostOut
    long_term_on: date | None  # None: never long term (s.50AA)
    days_to_long_term: int | None
    rule_later: str | None
    tax_if_sold_later: TaxCostOut | None  # selling on long_term_on, at today's price
    saving_by_waiting: str | None
    code: str


class HarvestOut(BaseModel):
    isin: str
    symbol: str | None
    name: str
    units: str
    lots: int
    gain: str


class TaxTimingReport(BaseModel):
    as_of: date
    fy: str
    fy_end: date
    days_to_fy_end: int
    exemption_limit: str
    exemption_used: str
    exemption_left: str
    realised_tax: str
    lots: list[LotTiming]
    unpriced: list[str]  # names of holdings with no price, left out
    gain_harvest: list[HarvestOut]
    gain_harvest_total: str
    gain_harvest_tax: str
    loss_harvest: list[HarvestOut]
    loss_harvest_total: str
    loss_harvest_saving: str
    notes: list[str]
    rules_verified_on: date


# --- News sentiment (step 5) ------------------------------------------------------------------


class Headline(BaseModel):
    title: str
    url: str
    source: str | None
    published_at: datetime
    label: str | None  # 'positive' | 'negative' | 'neutral'; None until the sentiment job has run
    score: str | None  # P(positive) - P(negative), in [-1, 1]


class HoldingNews(BaseModel):
    isin: str
    symbol: str | None
    name: str
    type: SecurityType
    # NOT_TRACKED: ETF/fund/bond (no company news) or a stock outside the news universe.
    # NO_RECENT_NEWS: tracked, but no headline in the window (never shown as a neutral score).
    status: str  # 'OK' | 'NO_RECENT_NEWS' | 'NOT_TRACKED'
    headlines_in_window: int
    scored_in_window: int
    average_score: str | None
    positive: int
    negative: int
    neutral: int
    latest: list[Headline]


class NewsReport(BaseModel):
    as_of: date
    window_days: int
    model: str
    provider: str
    last_fetched_at: datetime | None
    holdings: list[HoldingNews]


# --- What to add next (step 6) ----------------------------------------------------------------


class PortfolioRiskOut(BaseModel):
    estimated_volatility_pct: str | None
    historical_volatility_pct: str | None
    max_drawdown_pct: str | None


class CategoryOption(BaseModel):
    category: str
    asset_class: str
    proxy_isin: str
    proxy_symbol: str
    analysed: bool
    volatility_pct: str | None
    correlation_with_portfolio: str | None
    after: PortfolioRiskOut | None
    estimated_volatility_change_pts: str | None  # after - before, in percentage points
    already_held_pct: str
    code: str | None  # LOWERS_VOLATILITY | RAISES_VOLATILITY
    # The category the page leads with: the calmest one that lowers estimated volatility (optimizer.headline_pick)
    headline: bool = False


class MixPart(BaseModel):
    category: str
    proxy_isin: str
    share_of_new_money_pct: str


class MixOut(BaseModel):
    parts: list[MixPart]
    after: PortfolioRiskOut
    estimated_volatility_change_pts: str | None
    cap_per_category_pct: str


class SuggestionsReport(BaseModel):
    as_of: date
    period: str
    start_date: date | None
    end_date: date | None
    add_pct: str  # new money as a share of today's portfolio value
    add_amount: str  # the same, in rupees
    value_covered_pct: str | None
    holdings_analysed: int
    shrinkage: str | None
    forecast_model: str | None
    before: PortfolioRiskOut | None
    options: list[CategoryOption]  # lowest estimated volatility after first
    mix: MixOut | None
    notes: list[str]


# --- Plain-language explanations (step 7) -------------------------------------------------------

ExplainTopic = Literal["health", "suggestions", "tax_timing", "tax"]


class ExplainRequest(BaseModel):
    topic: ExplainTopic
    # the same view options as the tab being explained
    period: Literal["1y", "2y"] = "1y"
    add_pct: Literal["5", "10", "20", "30"] = "10"
    fy: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}$")


class ExplainResponse(BaseModel):
    topic: ExplainTopic
    # OK; NOTHING_TO_EXPLAIN (no holdings / no sales); UNAVAILABLE (no API key, API error, refusal);
    # REJECTED (both answers contained a number not in the input, or trading advice: nothing shown)
    status: Literal["OK", "NOTHING_TO_EXPLAIN", "UNAVAILABLE", "REJECTED"]
    summary: str | None = None
    points: list[str] = []
    model: str | None = None
    cached: bool = False
    created_at: datetime | None = None
    attempts: int = 0
    facts: dict | None = None  # exactly what Claude was given (shown on request, for transparency)


# --- Evaluation (step 8): how well the engine holds up out of sample --------------------------------
# Shared market-wide results from model_runs (rule 21), not per user. Changes are in percentage
# points of annualised volatility / worst fall; shares are percentages.


class VolModelEval(BaseModel):
    model: str
    qlike: str | None
    qlike_median: str | None
    qlike_vs_trailing_pct: str | None
    mae_vol_pts: str | None
    mae_vs_trailing_pct: str | None
    stock_qlike: str | None
    etf_qlike: str | None


class VolatilityEval(BaseModel):
    run_id: str
    finished_at: datetime
    eval_from: date | None
    eval_to: date | None
    n: int | None
    securities: int | None
    origins: int | None
    selected_model: str | None
    models: list[VolModelEval]
    sentiment_ablation: dict | None  # step 5: either the comparison or {"skipped": reason}


class StrategyEval(BaseModel):
    key: str  # best | mix | nifty50 | lowest_own_vol | random_category, or a portfolio kind
    n: int
    vol_change_pts_mean: str
    vol_change_pts_median: str
    lowered_vol_pct: str
    dd_change_pts_mean: str
    lowered_dd_pct: str


class ClusterEval(BaseModel):
    variant: str  # stocks_and_etfs | stocks_only
    portfolios: int
    groups_mean: str | None
    multi_member_groups: int
    etf_only_groups: int
    with_a_group: int
    engine_within: str | None
    engine_between: str | None
    sector_within: str | None
    sector_between: str | None
    ari_next_window: str | None
    ari_n: int


class ThresholdEval(BaseModel):
    threshold: str
    with_a_group: int
    future_within: str | None
    future_between: str | None


class BacktestEval(BaseModel):
    run_id: str
    finished_at: datetime
    eval_from: date | None
    eval_to: date | None
    horizon_days: int
    step_days: int
    history_days: int
    add_pct: str
    cases: int
    strategies: list[StrategyEval]
    by_kind: list[StrategyEval]
    best_beats_pct: dict[str, str | None]
    ranking_engine: str | None
    ranking_own_volatility: str | None
    predicted_change_pts: str
    realised_change_pts: str
    prediction_mae_pts: str
    # Where the previous pick (lowest estimate, weighs correlation) and the calmest category differed:
    disagree_n: int
    disagree_estimate_better_pct: str | None
    disagree_diff_pts: str | None  # previous pick minus calmest; > 0 = the previous pick did worse
    headline_missing: int  # cases where no category lowered estimated volatility
    # True when every scored date is on or before the data the headline rule was chosen on
    headline_rule_in_sample: bool
    chosen: dict[str, int]
    volatility_input: str
    cluster_portfolio_size: int
    cluster_min_correlation: str
    clustering: list[ClusterEval]
    thresholds: list[ThresholdEval]  # stocks only


class EvaluationReport(BaseModel):
    volatility: VolatilityEval | None
    backtest: BacktestEval | None
