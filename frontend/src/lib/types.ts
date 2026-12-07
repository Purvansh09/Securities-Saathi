// Mirrors backend/app/schemas/*.py. Money, quantity and percentage fields are decimal
// strings (CLAUDE.md rule 4) and stay strings here -- they are only turned into numbers
// at the moment they are formatted for display (lib/format.ts).

export type SecurityType = "STOCK" | "ETF" | "MF" | "BOND";
export type TxnType = "BUY" | "SELL";

export interface Profile {
  id: string;
  full_name: string | null;
  preferences: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface SecuritySummary {
  isin: string;
  name: string;
  type: SecurityType;
  symbol: string | null;
  exchange: string | null;
  sector: string | null;
  is_custom: boolean;
}

export interface Page<T> {
  items: T[];
  next_cursor: string | null;
}

export interface LatestPrice {
  isin: string;
  price_date: string;
  price: string;
  source: string;
}

export interface Transaction {
  id: string;
  isin: string;
  txn_type: TxnType;
  quantity: string;
  price: string;
  charges: string;
  executed_at: string;
  notes: string | null;
  source: string;
  created_at: string;
  updated_at: string;
}

export interface TransactionCreate {
  isin: string;
  txn_type: TxnType;
  quantity: string;
  price: string;
  charges: string;
  executed_at: string; // ISO 8601 UTC
  notes: string | null;
}

export interface Holding {
  isin: string;
  symbol: string | null;
  name: string;
  type: SecurityType;
  sector: string | null;
  quantity: string;
  avg_cost: string | null;
  invested: string;
  price: string | null;
  price_date: string | null;
  price_estimated: boolean;
  market_value: string | null;
  unrealized_pnl: string | null;
  unrealized_pnl_pct: string | null;
  realized_pnl: string;
  weight_pct: string;
}

export interface OpenLot {
  buy_transaction_id: string;
  acquired_at: string;
  quantity: string;
  unit_cost: string;
  cost: string;
}

export interface RealizedLot {
  buy_transaction_id: string;
  sell_transaction_id: string;
  acquired_at: string;
  sold_at: string;
  quantity: string;
  cost: string;
  proceeds: string;
  gain: string;
  holding_days: number;
}

export interface HoldingDetail extends Holding {
  open_lots: OpenLot[];
  realized: RealizedLot[];
}

export interface PortfolioSummary {
  as_of: string;
  invested: string;
  current_value: string;
  unrealized_pnl: string;
  unrealized_pnl_pct: string | null;
  realized_pnl: string;
  holdings_count: number;
  unpriced_holdings: number;
  estimated_holdings: number;
}

export interface XirrResult {
  xirr_pct: string | null;
  invested: string;
  received: string;
  current_value: string;
  first_date: string | null;
  days: number;
  short_period: boolean;
  includes_unpriced: boolean;
}

export interface XirrHolding extends XirrResult {
  isin: string;
  symbol: string | null;
  name: string;
  type: SecurityType;
  is_open: boolean;
}

export interface XirrReport {
  as_of: string;
  portfolio: XirrResult;
  holdings: XirrHolding[];
}

export interface TaxLot {
  isin: string;
  symbol: string | null;
  name: string;
  type: SecurityType;
  asset_basis: string;
  classification_certain: boolean;
  acquired_on: string;
  sold_on: string;
  holding_days: number;
  quantity: string;
  cost: string;
  proceeds: string;
  gain: string;
  term: "SHORT" | "LONG";
  rule: string;
  rate_pct: string | null;
  notes: string[];
}

export interface TaxBucket {
  label: string;
  term: "SHORT" | "LONG";
  category: "EQUITY" | "OTHER";
  rate_pct: string | null;
  gains: string;
  losses: string;
  net: string;
  set_off: string;
  exemption: string;
  taxable: string;
  tax: string | null;
}

export interface TaxReport {
  fy: string;
  period_from: string;
  period_to: string;
  years_available: string[];
  rules_verified_on: string;
  sources: string[];
  lots: TaxLot[];
  buckets: TaxBucket[];
  summary: {
    exemption_limit: string;
    exemption_used: string;
    special_rate_tax: string;
    cess: string;
    total_estimated_tax: string;
    slab_income: string;
    short_term_loss_carried: string;
    long_term_loss_carried: string;
    notes: string[];
  };
}

export type ImportStatus = "UPLOADED" | "PARSING" | "PARSED" | "COMMITTED" | "FAILED" | "DISCARDED";
export type ImportRowStatus = "PENDING" | "CONFIRMED" | "REJECTED" | "COMMITTED";

export interface ImportRow {
  id: string;
  row_number: number;
  raw: Record<string, string>;
  isin: string | null;
  security_name: string | null;
  security_symbol: string | null;
  txn_type: TxnType | null;
  quantity: string | null;
  price: string | null;
  charges: string | null;
  executed_at: string | null;
  status: ImportRowStatus;
  issues: string[];
}

export interface ImportSummary {
  id: string;
  original_filename: string;
  status: ImportStatus;
  parser: "RULES" | "LLM" | null;
  profile: string | null;
  error: string | null;
  created_at: string;
  committed_at: string | null;
  counts: Partial<Record<ImportRowStatus, number>>;
}

export interface ImportDetail extends ImportSummary {
  rows: ImportRow[];
}

export interface ImportRowUpdate {
  isin?: string;
  txn_type?: TxnType;
  quantity?: string;
  price?: string;
  charges?: string;
  executed_at?: string;
  status?: "CONFIRMED" | "REJECTED" | "PENDING";
}

export type AllocationBy = "asset_class" | "sector";

export interface Allocation {
  by: AllocationBy;
  total_value: string;
  buckets: { key: string; value: string; weight_pct: string; holdings_count: number }[];
}

// --- Insights (Phase 4) ---------------------------------------------------------------------

export type HealthPeriod = "1y" | "2y";

export interface RiskSummary {
  volatility_pct: string | null;
  beta: string | null;
  max_drawdown_pct: string | null;
  drawdown_peak: string | null;
  drawdown_trough: string | null;
}

export interface Weighted {
  key: string;
  name: string | null;
  weight_pct: string;
}

export interface HoldingHealth {
  isin: string;
  symbol: string | null;
  name: string;
  type: SecurityType;
  weight_pct: string;
  analysed: boolean;
  observations: number;
  excluded_returns: number;
  volatility_pct: string | null;
  beta: string | null;
  max_drawdown_pct: string | null;
  group: number | null;
  forecast_volatility_pct: string | null;
}

export interface VolForecastInfo {
  model: string;
  as_of: string;
  horizon_days: number;
  run_id: string;
  portfolio_volatility_pct: string | null;
  qlike: string | null;
  qlike_vs_trailing_pct: string | null;
  mae_vol_pts: string | null;
}

export interface HealthFinding {
  code: string;
  isins: string[];
  numbers: Record<string, string>;
}

export interface PricePoint {
  price_date: string;
  price: string;
  source: string;
}

export interface PriceHistory {
  isin: string;
  points: PricePoint[];
}

/** Value of 100 at the start of the window: today's analysed holdings at today's weights
 *  (not the actual past portfolio) and the benchmark index. */
export interface GrowthPoint {
  date: string;
  portfolio: string | null;
  benchmark: string | null;
}

export interface HealthReport {
  as_of: string;
  period: HealthPeriod;
  start_date: string | null;
  end_date: string | null;
  trading_days: number;
  min_observations: number;
  value_covered_pct: string;
  portfolio: RiskSummary;
  benchmark: RiskSummary;
  benchmark_name: string;
  concentration: {
    holdings_count: number;
    effective_holdings: string | null;
    largest_holding: Weighted | null;
    top5_weight_pct: string;
    largest_sector: Weighted | null;
    asset_classes: Weighted[];
  };
  clusters: {
    min_correlation: string;
    shrinkage: string | null;
    holdings_analysed: number;
    groups: { isins: string[]; weight_pct: string; avg_correlation: string | null }[];
  };
  holdings: HoldingHealth[];
  findings: HealthFinding[];
  forecast: VolForecastInfo | null;
  growth: GrowthPoint[];
}

export interface TaxCost {
  fy: string;
  tax: string;
  slab_income: string;
}

export interface LotTiming {
  isin: string;
  symbol: string | null;
  name: string;
  type: SecurityType;
  asset_basis: string;
  classification_certain: boolean;
  position_in_fifo: number;
  units_before: string;
  acquired_on: string;
  quantity: string;
  cost: string;
  value: string;
  gain: string;
  term_now: "SHORT" | "LONG";
  rule_now: string;
  rate_now_pct: string | null;
  tax_if_sold_now: TaxCost;
  long_term_on: string | null;
  days_to_long_term: number | null;
  rule_later: string | null;
  tax_if_sold_later: TaxCost | null;
  saving_by_waiting: string | null;
  code: string;
}

export interface Harvest {
  isin: string;
  symbol: string | null;
  name: string;
  units: string;
  lots: number;
  gain: string;
}

export interface TaxTimingReport {
  as_of: string;
  fy: string;
  fy_end: string;
  days_to_fy_end: number;
  exemption_limit: string;
  exemption_used: string;
  exemption_left: string;
  realised_tax: string;
  lots: LotTiming[];
  unpriced: string[];
  gain_harvest: Harvest[];
  gain_harvest_total: string;
  gain_harvest_tax: string;
  loss_harvest: Harvest[];
  loss_harvest_total: string;
  loss_harvest_saving: string;
  notes: string[];
  rules_verified_on: string;
}

export interface Headline {
  title: string;
  url: string;
  source: string | null;
  published_at: string;
  label: "positive" | "negative" | "neutral" | null;
  score: string | null;
}

export interface HoldingNews {
  isin: string;
  symbol: string | null;
  name: string;
  type: SecurityType;
  status: "OK" | "NO_RECENT_NEWS" | "NOT_TRACKED";
  headlines_in_window: number;
  scored_in_window: number;
  average_score: string | null;
  positive: number;
  negative: number;
  neutral: number;
  latest: Headline[];
}

export interface NewsReport {
  as_of: string;
  window_days: number;
  model: string;
  provider: string;
  last_fetched_at: string | null;
  holdings: HoldingNews[];
}

export type AddPct = "5" | "10" | "20" | "30";

export interface PortfolioRiskOut {
  estimated_volatility_pct: string | null;
  historical_volatility_pct: string | null;
  max_drawdown_pct: string | null;
}

export interface CategoryOption {
  category: string;
  asset_class: string;
  proxy_isin: string;
  proxy_symbol: string;
  analysed: boolean;
  volatility_pct: string | null;
  correlation_with_portfolio: string | null;
  after: PortfolioRiskOut | null;
  estimated_volatility_change_pts: string | null;
  already_held_pct: string;
  code: "LOWERS_VOLATILITY" | "RAISES_VOLATILITY" | null;
  headline: boolean; // the calmest category that lowers estimated volatility: the page leads with it
}

export interface SuggestionsReport {
  as_of: string;
  period: HealthPeriod;
  start_date: string | null;
  end_date: string | null;
  add_pct: string;
  add_amount: string;
  value_covered_pct: string | null;
  holdings_analysed: number;
  shrinkage: string | null;
  forecast_model: string | null;
  before: PortfolioRiskOut | null;
  options: CategoryOption[];
  mix: {
    parts: { category: string; proxy_isin: string; share_of_new_money_pct: string }[];
    after: PortfolioRiskOut;
    estimated_volatility_change_pts: string | null;
    cap_per_category_pct: string;
  } | null;
  notes: string[];
}

// --- Plain-language explanations (Phase 4 step 7) ---

export type ExplainTopic = "health" | "suggestions" | "tax_timing" | "tax";

export interface ExplainRequest {
  topic: ExplainTopic;
  period?: HealthPeriod;
  add_pct?: AddPct;
  fy?: string;
}

export interface ExplainResponse {
  topic: ExplainTopic;
  status: "OK" | "NOTHING_TO_EXPLAIN" | "UNAVAILABLE" | "REJECTED";
  summary: string | null;
  points: string[];
  model: string | null;
  cached: boolean;
  created_at: string | null;
  attempts: number;
  facts: Record<string, unknown> | null;
}

// --- Evaluation (Phase 4 step 8) ---

export interface VolModelEval {
  model: string;
  qlike: string | null;
  qlike_median: string | null;
  qlike_vs_trailing_pct: string | null;
  mae_vol_pts: string | null;
  mae_vs_trailing_pct: string | null;
  stock_qlike: string | null;
  etf_qlike: string | null;
}

export interface VolatilityEval {
  run_id: string;
  finished_at: string;
  eval_from: string | null;
  eval_to: string | null;
  n: number | null;
  securities: number | null;
  origins: number | null;
  selected_model: string | null;
  models: VolModelEval[];
  sentiment_ablation: Record<string, unknown> | null;
}

export interface StrategyEval {
  key: string;
  n: number;
  vol_change_pts_mean: string;
  vol_change_pts_median: string;
  lowered_vol_pct: string;
  dd_change_pts_mean: string;
  lowered_dd_pct: string;
}

export interface ClusterEval {
  variant: string;
  portfolios: number;
  groups_mean: string | null;
  multi_member_groups: number;
  etf_only_groups: number;
  with_a_group: number;
  engine_within: string | null;
  engine_between: string | null;
  sector_within: string | null;
  sector_between: string | null;
  ari_next_window: string | null;
  ari_n: number;
}

export interface ThresholdEval {
  threshold: string;
  with_a_group: number;
  future_within: string | null;
  future_between: string | null;
}

export interface BacktestEval {
  run_id: string;
  finished_at: string;
  eval_from: string | null;
  eval_to: string | null;
  horizon_days: number;
  step_days: number;
  history_days: number;
  add_pct: string;
  cases: number;
  strategies: StrategyEval[];
  by_kind: StrategyEval[];
  best_beats_pct: Record<string, string | null>;
  ranking_engine: string | null;
  ranking_own_volatility: string | null;
  predicted_change_pts: string;
  realised_change_pts: string;
  prediction_mae_pts: string;
  disagree_n: number;
  disagree_estimate_better_pct: string | null;
  disagree_diff_pts: string | null;
  headline_missing: number;
  headline_rule_in_sample: boolean;
  chosen: Record<string, number>;
  volatility_input: string;
  cluster_portfolio_size: number;
  cluster_min_correlation: string;
  clustering: ClusterEval[];
  thresholds: ThresholdEval[];
}

export interface EvaluationReport {
  volatility: VolatilityEval | null;
  backtest: BacktestEval | null;
}
