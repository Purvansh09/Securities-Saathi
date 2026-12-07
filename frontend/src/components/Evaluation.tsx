import { formatDate } from "../lib/format";
import { useEvaluation } from "../lib/queries";
import type { BacktestEval, StrategyEval, VolatilityEval } from "../lib/types";

/** "How well it works" (Phase 4 step 8): the latest walk-forward results, reported whether or not
 *  they flatter the engine (rule 19). Market-wide, not about the user's own portfolio. */

const MODEL_NAMES: Record<string, string> = {
  trailing21: "Trailing 21-day volatility (baseline)",
  ewma: "EWMA (RiskMetrics)",
  garch11: "GARCH(1,1)",
  lgbm: "LightGBM",
};

const STRATEGY_NAMES: Record<string, string> = {
  best: "Engine: calmest category that lowers it (shown first)",
  lowest_estimate: "Engine before 8 Dec: lowest estimate",
  mix: "Engine: spread, at most 50% per category",
  nifty50: "Baseline: Nifty 50",
  lowest_own_vol: "Baseline: calmest category on its own",
  random_category: "Baseline: any category (average)",
  concentrated: "1-3 stocks",
  diversified: "10-15 stocks",
  one_sector: "4-6 stocks, one sector",
};

const KIND_ORDER = ["concentrated", "diversified", "one_sector"];

const pts = (v: string | null | undefined) => (v == null ? "—" : `${Number(v) > 0 ? "+" : ""}${Number(v).toFixed(2)} pts`);
const pct = (v: string | null | undefined, dp = 0) => (v == null ? "—" : `${Number(v).toFixed(dp)}%`);
const num = (v: string | null | undefined, dp = 2) => (v == null ? "—" : Number(v).toFixed(dp));
const range = (a: string | null, b: string | null) => (a && b ? `${formatDate(a)} to ${formatDate(b)}` : "");

function Volatility({ v }: { v: VolatilityEval }) {
  const ab = v.sentiment_ablation;
  return (
    <section className="card">
      <div>
        <h2>Next-month volatility forecast</h2>
        <p className="muted small">
          {v.n?.toLocaleString("en-IN")} forecasts ({v.securities} securities × {v.origins} dates, {range(v.eval_from, v.eval_to)}), each made
          only from prices before its date and scored on the 21 trading days after it. Lower is better. The model with the lowest
          average QLIKE is the one the Health tab shows.
        </p>
      </div>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Model</th>
              <th className="num" title="Quasi-likelihood loss: penalises under-forecasting risk more than over-forecasting">QLIKE</th>
              <th className="num">vs baseline</th>
              <th className="num">Median QLIKE</th>
              <th className="num" title="Mean absolute error, in volatility points">Avg error</th>
              <th className="num">Stocks</th>
              <th className="num">ETFs</th>
            </tr>
          </thead>
          <tbody>
            {v.models.map((m) => (
              <tr key={m.model}>
                <td>
                  {MODEL_NAMES[m.model] ?? m.model}
                  {m.model === v.selected_model && <span className="badge">used</span>}
                </td>
                <td className="num">{num(m.qlike, 3)}</td>
                <td className="num">{m.model === "trailing21" ? "—" : pct(m.qlike_vs_trailing_pct)}</td>
                <td className="num">{num(m.qlike_median, 3)}</td>
                <td className="num">{num(m.mae_vol_pts, 2)} pts</td>
                <td className="num">{num(m.stock_qlike, 3)}</td>
                <td className="num">{num(m.etf_qlike, 3)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="muted small">
        The averages are pulled up by a few near-zero-volatility debt and liquid ETFs; for the typical security (median) the models are
        close. Headline sentiment as an extra input:{" "}
        {ab && "skipped" in ab ? `not tested yet (${String(ab.skipped)}); it needs about 2-3 months of nightly headlines.` : "see the run log."}
      </p>
    </section>
  );
}

function StrategyRows({ rows }: { rows: StrategyEval[] }) {
  return (
    <>
      {rows.map((s) => (
        <tr key={s.key}>
          <td>{STRATEGY_NAMES[s.key] ?? s.key}</td>
          <td className="num">{pts(s.vol_change_pts_mean)}</td>
          <td className="num">{pts(s.vol_change_pts_median)}</td>
          <td className="num">{pct(s.lowered_vol_pct)}</td>
          <td className="num">{pts(s.dd_change_pts_mean)}</td>
        </tr>
      ))}
    </>
  );
}

function StrategyTable({ rows, first }: { rows: StrategyEval[]; first: string }) {
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th>{first}</th>
            <th className="num">Volatility change</th>
            <th className="num">Median</th>
            <th className="num">Lowered it</th>
            <th className="num">Worst-fall change</th>
          </tr>
        </thead>
        <tbody>
          <StrategyRows rows={rows} />
        </tbody>
      </table>
    </div>
  );
}

function Suggestions({ b }: { b: BacktestEval }) {
  const estimateWorse = b.disagree_diff_pts !== null && Number(b.disagree_diff_pts) > 0;
  const rankingHelps = Number(b.ranking_engine ?? 0) > Number(b.ranking_own_volatility ?? 0);
  return (
    <section className="card">
      <div>
        <h2>"What to add", replayed on past dates</h2>
        <p className="muted small">
          {b.cases} sample portfolios of Nifty 500 stocks, at dates {b.step_days} trading days apart ({range(b.eval_from, b.eval_to)}). At each date the
          engine saw only the {b.history_days} trading days before it and chose a category for +{b.add_pct}% new money; the result was
          measured over the next {b.horizon_days} trading days against the portfolio left unchanged.
        </p>
      </div>
      <StrategyTable rows={b.strategies} first="Where the new money went" />
      <div className="stack-tight">
        <p>
          <strong>Against simple rules.</strong> The category the page shows first lowered realised volatility more than the Nifty 50 in{" "}
          {pct(b.best_beats_pct.nifty50, 1)} of cases and more than a random category in {pct(b.best_beats_pct.random_category, 1)}.
        </p>
        <p>
          <strong>Why it leads with the calmest category.</strong> Until 8 Dec 2026 the page led with the category giving the lowest
          estimate, which also weighs how each category moves with the portfolio. That pick differed from the calmest category in{" "}
          {b.disagree_n} of {b.cases} cases, and in those it did better only {pct(b.disagree_estimate_better_pct)} of the time,{" "}
          {pts(b.disagree_diff_pts)} on average{estimateWorse ? " (worse)" : ""}.{" "}
          {b.headline_rule_in_sample && (
            <em>
              This rule was chosen by looking at these same dates, so this comparison is not an independent test of it; results for later
              months will be.
            </em>
          )}
        </p>
        <p>
          <strong>Ranking.</strong> How well the engine ordered all categories from calmest to roughest result (Spearman correlation with
          what happened, 1 = perfect): {num(b.ranking_engine)}, against {num(b.ranking_own_volatility)} for ordering by each category's own
          volatility.{rankingHelps ? " Taking correlation into account ordered them better." : " Correlation did not improve the ordering."}
        </p>
        <p>
          <strong>Size of the effect.</strong> Predicted change for the category shown first: {pts(b.predicted_change_pts)} on average; realised:{" "}
          {pts(b.realised_change_pts)}; average gap per case {num(b.prediction_mae_pts)} pts.
        </p>
        <p className="muted small">
          Category shown first:{" "}
          {Object.entries(b.chosen)
            .sort((x, y) => y[1] - x[1]) // jsonb doesn't keep the job's most-common-first order
            .map(([k, n]) => `${k} ${n}`)
            .join(", ")}
          . Every option lowered volatility in almost every case, because putting 10% into almost anything less tied to a stock portfolio
          does; the comparisons between options are what matter.
        </p>
      </div>
      <StrategyTable rows={KIND_ORDER.flatMap((k) => b.by_kind.filter((x) => x.key === k))} first="Category shown first, by portfolio" />
    </section>
  );
}

function Clustering({ b }: { b: BacktestEval }) {
  const gap = (w: string | null, d: string | null) => (w === null || d === null ? null : Number(w) - Number(d));
  const holds = b.clustering.every((c) => (gap(c.engine_within, c.engine_between) ?? 0) > (gap(c.sector_within, c.sector_between) ?? 0));
  const stocks = b.clustering.find((c) => c.variant === "stocks_only");
  const mixed = b.clustering.find((c) => c.variant !== "stocks_only");
  const rare = stocks !== undefined && stocks.with_a_group < stocks.portfolios / 4;
  const mostlyEtf = mixed !== undefined && mixed.etf_only_groups > mixed.multi_member_groups / 2;
  const label = (v: string) => (v === "stocks_only" ? `${b.cluster_portfolio_size} stocks` : `${b.cluster_portfolio_size - 4} stocks + 4 ETFs`);
  return (
    <section className="card">
      <div>
        <h2>"Holdings that move together", checked on the next 3 months</h2>
        <p className="muted small">
          Random portfolios grouped exactly as the Health tab does (average correlation at least {b.cluster_min_correlation}) on the past
          year, then checked on the following {b.horizon_days} trading days: are holdings in the same group still more correlated than
          holdings in different groups? Compared with grouping by NSE sector.
        </p>
      </div>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Portfolios</th>
              <th className="num">With a group</th>
              <th className="num">ETF-only groups</th>
              <th className="num" title="Average correlation in the next 3 months, same group / different groups">Engine: same / different</th>
              <th className="num">Sector: same / different</th>
              <th className="num" title="Adjusted Rand index between the grouping on the past year and on the next 3 months; 1 = identical, 0 = chance">Stability</th>
            </tr>
          </thead>
          <tbody>
            {b.clustering.map((c) => (
              <tr key={c.variant}>
                <td>{label(c.variant)}</td>
                <td className="num">
                  {c.with_a_group} of {c.portfolios}
                </td>
                <td className="num">
                  {c.etf_only_groups} of {c.multi_member_groups}
                </td>
                <td className="num">
                  {num(c.engine_within)} / {num(c.engine_between)}
                </td>
                <td className="num">
                  {num(c.sector_within)} / {num(c.sector_between)}
                </td>
                <td className="num">{num(c.ari_next_window)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="stack-tight">
        <p>
          {holds
            ? "Groups the engine finds hold up: in the next 3 months their holdings stay more correlated with each other than with the rest, with a wider gap than grouping by sector gives."
            : "Groups the engine finds do not separate next-period correlation better than grouping by sector."}{" "}
          {stocks && `At ${b.cluster_min_correlation} it finds a group in ${stocks.with_a_group} of ${stocks.portfolios} stock-only portfolios`}
          {stocks && rare && mostlyEtf && "; with ETFs included, most groups are ETFs that track the same thing"}
          {stocks && ". "}
          Stocks only, at other thresholds:
        </p>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Threshold</th>
                <th className="num">Portfolios with a group</th>
                <th className="num">Next 3 months: same / different group</th>
              </tr>
            </thead>
            <tbody>
              {b.thresholds.map((t) => (
                <tr key={t.threshold}>
                  <td>
                    {t.threshold}
                    {t.threshold === Number(b.cluster_min_correlation).toFixed(1) && <span className="badge">used</span>}
                  </td>
                  <td className="num">{t.with_a_group}</td>
                  <td className="num">
                    {num(t.future_within)} / {num(t.future_between)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </section>
  );
}

export function EvaluationPanel() {
  const q = useEvaluation();
  if (q.isPending) return <p className="muted">Loading results…</p>;
  if (q.isError) return <p className="alert alert-error">Couldn't load the evaluation: {q.error.message}</p>;
  const { volatility, backtest } = q.data;
  return (
    <>
      <p className="muted small">
        How the models behind these tabs have done on data they had not seen: each was run as of past dates and scored on what happened
        next. These are market-wide tests, not about your portfolio, and they cover about two years of one market, so they show how the
        methods behaved here, not a guarantee.
      </p>
      {volatility ? <Volatility v={volatility} /> : <p className="muted">The volatility job hasn't run yet.</p>}
      {backtest ? (
        <>
          <Suggestions b={backtest} />
          <Clustering b={backtest} />
          <ul className="muted small">
            <li>Sample portfolios are random, with random weights; real portfolios differ.</li>
            <li>
              Dates are {backtest.step_days} trading days apart but each result spans {backtest.horizon_days}, so neighbouring results overlap
              and are not independent.
            </li>
            <li>
              The replay measures each category's volatility from past prices, not with the step-4 forecasts the live tab uses (only the
              latest forecasts are kept).
            </li>
            <li>Run {backtest.run_id.slice(0, 8)}, {formatDate(backtest.finished_at.slice(0, 10))}.</li>
          </ul>
        </>
      ) : (
        <p className="muted">The backtest hasn't run yet (python -m jobs.backtest).</p>
      )}
    </>
  );
}
