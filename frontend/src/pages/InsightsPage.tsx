import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { EvaluationPanel } from "../components/Evaluation";
import { ExplainBox } from "../components/Explain";
import { NewsPanel } from "../components/News";
import { SuggestionsPanel } from "../components/Suggestions";
import { TaxTimingPanel } from "../components/TaxTiming";

import { formatDate, formatPct, TYPE_LABELS } from "../lib/format";
import { useHealth } from "../lib/queries";
import type { HealthFinding, HealthPeriod, HealthReport, RiskSummary } from "../lib/types";

const num = (v: string | null | undefined, dp = 2) => (v == null ? "—" : Number(v).toFixed(dp));

const MODEL_NAMES: Record<string, string> = {
  trailing21: "trailing 21-day volatility",
  ewma: "EWMA (RiskMetrics)",
  garch11: "GARCH(1,1)",
  lgbm: "LightGBM",
};

/** Plain sentences for each finding code. These stay as the page's own wording; the
 *  "In plain words" box (step 7) adds Claude's summary, which may only use the same numbers (rule 16). */
function describe(f: HealthFinding, label: (isin: string) => string): string {
  const n = f.numbers;
  const names = f.isins.map(label).join(", ");
  switch (f.code) {
    case "SINGLE_HOLDING_CONCENTRATION":
      return `${names} is ${num(n.weight_pct)}% of the portfolio, above the ${num(n.limit_pct, 0)}% rule of thumb for one holding.`;
    case "SECTOR_CONCENTRATION":
      return `Stocks in one sector make up ${num(n.weight_pct)}% of the portfolio (${names}), above the ${num(n.limit_pct, 0)}% rule of thumb.`;
    case "CORRELATED_GROUP":
      return `${names} have moved closely together (average correlation ${num(n.avg_correlation)}). Together they are ${num(n.weight_pct)}% of the portfolio, and behave more like one holding than ${num(n.count, 0)}.`;
    case "FEWER_GROUPS_THAN_HOLDINGS":
      return `Your ${num(n.holdings, 0)} analysed holdings behave like ${num(n.groups, 0)} independent groups.`;
    case "FEW_EFFECTIVE_HOLDINGS":
      return `By weight, your ${num(n.holdings, 0)} holdings are as diversified as about ${num(n.effective_holdings, 1)} equal-sized ones.`;
    case "HIGH_BETA":
      return `The portfolio's beta is ${num(n.beta)}: it has tended to move more than the market (above ${num(n.limit, 1)}).`;
    case "MORE_VOLATILE_THAN_MARKET":
      return `Annualised volatility of ${num(n.volatility_pct)}% is well above the Nifty 50's ${num(n.market_volatility_pct)}%.`;
    default:
      return f.code;
  }
}

function RiskStat({ label, value, sub, hint }: { label: string; value: string; sub?: string; hint: string }) {
  return (
    <div className="stat">
      <div className="stat-label">
        {label} <span className="muted" title={hint}>ⓘ</span>
      </div>
      <div className="stat-value">{value}</div>
      {sub && <div className="stat-sub muted">{sub}</div>}
    </div>
  );
}

/** "peak to trough" dates; says so when the peak is just the window's first day, because then
 *  the real high (and the start of the fall) may lie before the window. */
function ddRange(r: RiskSummary, windowStart: string | null) {
  if (!r.drawdown_peak || !r.drawdown_trough) return undefined;
  const range = `${formatDate(r.drawdown_peak)} to ${formatDate(r.drawdown_trough)}`;
  return r.drawdown_peak === windowStart ? `${range}; high was at the window's start, the fall may have begun earlier` : range;
}

function Report({ h }: { h: HealthReport }) {
  const byIsin = new Map(h.holdings.map((x) => [x.isin, x]));
  const label = (isin: string) => {
    const x = byIsin.get(isin);
    return x ? x.symbol ?? x.name : isin;
  };
  const groups = h.clusters.groups;
  const c = h.concentration;

  return (
    <>
      <section className="stats stats-lime">
        <RiskStat
          label="Volatility"
          value={formatPct(h.portfolio.volatility_pct, { signed: false })}
          sub={`${h.benchmark_name}: ${formatPct(h.benchmark.volatility_pct, { signed: false })}`}
          hint="Annualised standard deviation of daily returns: how much the value has swung"
        />
        <RiskStat
          label={`Beta vs ${h.benchmark_name}`}
          value={num(h.portfolio.beta)}
          sub="1.00 = moves with the market"
          hint="How much the portfolio has tended to move for each 1% move in the Nifty 50"
        />
        <RiskStat
          label="Max drawdown"
          value={h.portfolio.max_drawdown_pct == null ? "—" : `-${num(h.portfolio.max_drawdown_pct)}%`}
          sub={ddRange(h.portfolio, h.start_date) ?? `${h.benchmark_name}: -${num(h.benchmark.max_drawdown_pct)}%`}
          hint="The largest fall from a peak to a later low in the window"
        />
        <RiskStat
          label="Effective holdings"
          value={num(c.effective_holdings, 1)}
          sub={`of ${c.holdings_count} by count`}
          hint="1 / sum of squared weights: how many equal-sized holdings this mix is as diversified as"
        />
      </section>

      {h.forecast && (
        <section className="card card-pad">
          <h2>Next-month volatility forecast</h2>
          <p>
            Expected annualised volatility over the next {h.forecast.horizon_days} trading days:{" "}
            <strong>{formatPct(h.forecast.portfolio_volatility_pct, { signed: false })}</strong>
            {h.portfolio.volatility_pct && <> (past {h.period === "1y" ? "year" : "two years"}: {formatPct(h.portfolio.volatility_pct, { signed: false })})</>}.
          </p>
          <p className="muted small">
            From {MODEL_NAMES[h.forecast.model] ?? h.forecast.model}, the model with the lowest QLIKE error in a walk-forward test
            over the past year
            {h.forecast.qlike_vs_trailing_pct && ` (${num(String(-Number(h.forecast.qlike_vs_trailing_pct)), 0)}% lower than simply carrying last month's volatility forward; average error ${num(h.forecast.mae_vol_pts, 1)} volatility points)`}
            . Prices as of {formatDate(h.forecast.as_of)}. This forecasts how much prices may swing, not which way.
          </p>
        </section>
      )}

      {Number(h.value_covered_pct) < 99.99 && (
        <p className="alert alert-info">
          The risk figures cover {formatPct(h.value_covered_pct, { signed: false })} of your portfolio by value. Holdings with fewer than{" "}
          {h.min_observations} days of price history in the window are left out of them (marked below).
        </p>
      )}

      {h.findings.length > 0 && (
        <section className="card card-pad">
          <h2>What stands out</h2>
          <ul className="findings">
            {h.findings.map((f, i) => (
              <li key={i}>{describe(f, label)}</li>
            ))}
          </ul>
        </section>
      )}

      <div className="grid-dash">
        <section className="card card-pad">
          <h2>Concentration</h2>
          <table>
            <tbody>
              <tr>
                <td>Largest holding</td>
                <td>{c.largest_holding ? label(c.largest_holding.key) : "—"}</td>
                <td className="num">{formatPct(c.largest_holding?.weight_pct, { signed: false })}</td>
              </tr>
              <tr>
                <td>Top 5 holdings</td>
                <td />
                <td className="num">{formatPct(c.top5_weight_pct, { signed: false })}</td>
              </tr>
              <tr>
                <td>Largest sector (stocks)</td>
                <td>{c.largest_sector?.key ?? "—"}</td>
                <td className="num">{formatPct(c.largest_sector?.weight_pct, { signed: false })}</td>
              </tr>
              {c.asset_classes.map((a) => (
                <tr key={a.key}>
                  <td>Asset class</td>
                  <td>{TYPE_LABELS[a.key] ?? a.key}</td>
                  <td className="num">{formatPct(a.weight_pct, { signed: false })}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>

        <section className="card card-pad">
          <h2>Holdings that move together</h2>
          {h.clusters.holdings_analysed < 2 ? (
            <p className="muted">Needs at least two holdings with enough price history.</p>
          ) : (
            <>
              <p>
                Your {h.clusters.holdings_analysed} analysed holdings behave like <strong>{groups.length}</strong>{" "}
                group{groups.length === 1 ? "" : "s"}.
              </p>
              <ol className="stack-tight">
                {groups.map((g, i) => (
                  <li key={i}>
                    {g.isins.map(label).join(", ")}{" "}
                    <span className="muted small">
                      · {formatPct(g.weight_pct, { signed: false })}
                      {g.avg_correlation && ` · avg correlation ${num(g.avg_correlation)}`}
                    </span>
                  </li>
                ))}
              </ol>
              <p className="muted small">
                Grouped while the average correlation of daily returns is at least {h.clusters.min_correlation}, using a Ledoit-Wolf
                shrunk correlation matrix (shrinkage {num(h.clusters.shrinkage)}).
              </p>
            </>
          )}
        </section>
      </div>

      <section className="card">
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Holding</th>
                <th className="num">Weight</th>
                <th className="num">Volatility</th>
                <th className="num" title="Forecast for the next month">Forecast</th>
                <th className="num">Beta</th>
                <th className="num">Max drawdown</th>
                <th className="num">Group</th>
              </tr>
            </thead>
            <tbody>
              {h.holdings.map((x) => (
                <tr key={x.isin}>
                  <td>
                    <Link to={`/holdings/${x.isin}`}>{x.symbol ?? x.name}</Link>{" "}
                    <span className="muted small">{TYPE_LABELS[x.type] ?? x.type}</span>
                    {!x.analysed && (
                      <span className="badge badge-warn" title={`${x.observations} daily returns in the window; ${h.min_observations} needed`}>
                        not enough history
                      </span>
                    )}
                    {x.excluded_returns > 0 && (
                      <span className="badge" title="Days with a likely split, bonus or long gap are left out of the returns">
                        {x.excluded_returns} day{x.excluded_returns > 1 ? "s" : ""} excluded
                      </span>
                    )}
                  </td>
                  <td className="num">{formatPct(x.weight_pct, { signed: false })}</td>
                  <td className="num">{formatPct(x.volatility_pct, { signed: false })}</td>
                  <td className="num">{formatPct(x.forecast_volatility_pct, { signed: false })}</td>
                  <td className="num">{num(x.beta)}</td>
                  <td className="num">{x.max_drawdown_pct == null ? "—" : `-${num(x.max_drawdown_pct)}%`}</td>
                  <td className="num">{x.group == null ? "—" : x.group + 1}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </>
  );
}

function HealthPanel() {
  const [period, setPeriod] = useState<HealthPeriod>("1y");
  const health = useHealth(period);

  return (
    <>
      <div className="page-head">
        <p className="muted small">
          How your <em>current</em> holdings would have behaved over the last{" "}
          {health.data ? `${health.data.trading_days} trading days` : "period"}
          {health.data?.start_date && health.data.end_date && ` (${formatDate(health.data.start_date)} to ${formatDate(health.data.end_date)})`},
          from daily closing prices.
        </p>
        <div className="segmented segmented-sm" role="radiogroup" aria-label="Look-back period">
          {(["1y", "2y"] as const).map((p) => (
            <button key={p} type="button" role="radio" aria-checked={period === p} className={period === p ? "on" : undefined} onClick={() => setPeriod(p)}>
              {p === "1y" ? "1 year" : "2 years"}
            </button>
          ))}
        </div>
      </div>

      {health.isPending && <p className="muted">Measuring your portfolio…</p>}
      {health.isError && <p className="alert alert-error">Couldn't load the health check: {health.error.message}</p>}
      {health.data && health.data.concentration.holdings_count === 0 && (
        <p className="muted">No open holdings yet. Add a transaction to see a health check.</p>
      )}
      {health.data && health.data.concentration.holdings_count > 0 && (
        <>
          <ExplainBox key={period} request={{ topic: "health", period }} />
          <Report h={health.data} />
        </>
      )}
    </>
  );
}

const TABS = [
  { key: "health", label: "Health check" },
  { key: "add", label: "What to add" },
  { key: "tax", label: "Tax timing" },
  { key: "news", label: "News" },
  { key: "eval", label: "How well it works" },
] as const;

export function InsightsPage() {
  const [params, setParams] = useSearchParams();
  const raw = params.get("tab");
  const tab = raw === "tax" || raw === "news" || raw === "add" || raw === "eval" ? raw : "health";

  return (
    <div className="stack-lg">
      <div className="page-head">
        <h1>Insights</h1>
        <div className="tabs" role="tablist">
          {TABS.map((t) => (
            <button key={t.key} role="tab" aria-selected={tab === t.key} className={tab === t.key ? "on" : undefined} onClick={() => setParams(t.key === "health" ? {} : { tab: t.key })}>
              {t.label}
            </button>
          ))}
        </div>
      </div>

      {tab === "health" ? (
        <HealthPanel />
      ) : tab === "add" ? (
        <SuggestionsPanel />
      ) : tab === "tax" ? (
        <TaxTimingPanel />
      ) : tab === "news" ? (
        <NewsPanel />
      ) : (
        <EvaluationPanel />
      )}

      <p className="muted small">
        Educational information, not investment or tax advice, and not a recommendation to buy or sell anything. Past
        price behaviour can change, and tax figures are estimates under the rules as recorded. Securities Saathi is not a
        SEBI-registered investment adviser.
      </p>
    </div>
  );
}
