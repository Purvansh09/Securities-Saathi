import { useState } from "react";

import { ExplainBox } from "./Explain";
import { formatDate, formatINR, formatPct } from "../lib/format";
import { useSuggestions } from "../lib/queries";
import type { AddPct, CategoryOption, HealthPeriod, PortfolioRiskOut } from "../lib/types";

const ADD: AddPct[] = ["5", "10", "20", "30"];

const pct = (v: string | null | undefined) => formatPct(v, { signed: false });

/** "-2.31 pts" in green when volatility falls, red when it rises. */
function Change({ v }: { v: string | null }) {
  if (v === null) return <>—</>;
  const n = Number(v);
  const cls = n < 0 ? "pos" : n > 0 ? "neg" : undefined;
  return <span className={cls}>{`${n > 0 ? "+" : ""}${n.toFixed(2)} pts`}</span>;
}

function Risk({ r, label, period, accent = false }: { r: PortfolioRiskOut; label: string; period: HealthPeriod; accent?: boolean }) {
  return (
    <div className={accent ? "stat stat-accent" : "stat"}>
      <div className="stat-label">{label}</div>
      <div className="stat-value">{pct(r.estimated_volatility_pct)}</div>
      <div className="stat-sub muted">
        estimated volatility · past {period === "1y" ? "year" : "2 years"} {pct(r.historical_volatility_pct)} · worst fall{" "}
        {pct(r.max_drawdown_pct)}
      </div>
    </div>
  );
}

function corrWord(c: string | null) {
  if (c === null) return "—";
  const n = Number(c);
  const word = n >= 0.7 ? "moves with it" : n >= 0.3 ? "partly" : n > -0.3 ? "mostly independent" : "tends to move against it";
  return (
    <span title="Correlation with your current portfolio, from −1 to +1">
      {n.toFixed(2)} <span className="muted small">({word})</span>
    </span>
  );
}

function OptionRow({ c }: { c: CategoryOption }) {
  return (
    <tr>
      <td>
        {c.category}
        <div className="muted small" title="Price history used to measure this category; a data source, not a pick">
          {c.headline && <span className="badge">shown first</span>} measured with {c.proxy_symbol}
          {Number(c.already_held_pct) > 0 && ` · you hold ${pct(c.already_held_pct)} in it`}
        </div>
      </td>
      <td className="num">{pct(c.volatility_pct)}</td>
      <td>{corrWord(c.correlation_with_portfolio)}</td>
      <td className="num">{pct(c.after?.estimated_volatility_pct)}</td>
      <td className="num">
        <Change v={c.estimated_volatility_change_pts} />
      </td>
      <td className="num">{pct(c.after?.max_drawdown_pct)}</td>
    </tr>
  );
}

export function SuggestionsPanel() {
  const [period, setPeriod] = useState<HealthPeriod>("1y");
  const [add, setAdd] = useState<AddPct>("10");
  const q = useSuggestions(period, add);

  const controls = (
    <div className="page-head">
      <p className="muted small">
        If you added new money worth a share of today's portfolio to one broad category, how would its risk change? Nothing is
        sold, and no returns are predicted.
      </p>
      <div className="row-gap">
        <div className="segmented segmented-sm" role="radiogroup" aria-label="New money">
          {ADD.map((a) => (
            <button key={a} type="button" role="radio" aria-checked={add === a} className={add === a ? "on" : undefined} onClick={() => setAdd(a)}>
              +{a}%
            </button>
          ))}
        </div>
        <div className="segmented segmented-sm" role="radiogroup" aria-label="Look-back period">
          {(["1y", "2y"] as const).map((p) => (
            <button key={p} type="button" role="radio" aria-checked={period === p} className={period === p ? "on" : undefined} onClick={() => setPeriod(p)}>
              {p === "1y" ? "1 year" : "2 years"}
            </button>
          ))}
        </div>
      </div>
    </div>
  );

  if (q.isPending) return <>{controls}<p className="muted">Comparing categories…</p></>;
  if (q.isError) return <>{controls}<p className="alert alert-error">Couldn't load suggestions: {q.error.message}</p></>;
  const s = q.data;
  if (!s.before) {
    return (
      <>
        {controls}
        <p className="muted">
          {s.value_covered_pct === null
            ? "No open holdings yet."
            : "None of your holdings has enough price history yet (about 3 months is needed), so there is nothing to compare against."}
        </p>
      </>
    );
  }
  // The page leads with the calmest category that lowers estimated volatility (not simply the lowest
  // estimate): the step-8 backtest found that rule held up better on past dates.
  const best = s.options.find((o) => o.headline);

  return (
    <>
      {controls}
      <ExplainBox key={`${period}-${add}`} request={{ topic: "suggestions", period, add_pct: add }} />
      <section className="stats stats-lime">
        <Risk r={s.before} label="Your portfolio now" period={s.period} />
        {best?.after && <Risk r={best.after} label={`With +${s.add_pct}% in ${best.category.toLowerCase()}`} period={s.period} accent />}
        {s.mix && <Risk r={s.mix.after} label={`With +${s.add_pct}% spread across categories`} period={s.period} />}
        <div className="stat">
          <div className="stat-label">New money in this comparison</div>
          <div className="stat-value">{formatINR(s.add_amount)}</div>
          <div className="stat-sub muted">
            {s.add_pct}% of today's value{Number(s.value_covered_pct) < 100 && `; ${pct(s.value_covered_pct)} of it has enough history to measure`}
          </div>
        </div>
      </section>

      {s.mix && (
        <section className="card card-pad">
          <h2>Lowest-volatility spread across categories</h2>
          <p className="muted small">
            The split of the new money that lowers estimated volatility the most when no category gets more than{" "}
            {pct(s.mix.cap_per_category_pct)} of it. Change: <Change v={s.mix.estimated_volatility_change_pts} />.
            {best?.after && Number(best.estimated_volatility_change_pts) < Number(s.mix.estimated_volatility_change_pts) && (
              <> Putting all of it in {best.category.toLowerCase()} alone would lower it a little more (<Change v={best.estimated_volatility_change_pts} />); the cap keeps the money spread out.</>
            )}
          </p>
          <ul className="stack-tight">
            {s.mix.parts.map((p) => (
              <li key={p.proxy_isin}>
                {p.category}: {pct(p.share_of_new_money_pct)}
              </li>
            ))}
          </ul>
          <p className="muted small">
            Lower volatility usually also means lower expected growth; this mix only answers "least bumpy", not "best".
          </p>
        </section>
      )}

      <section className="card">
        <div className="card-head card-pad-x">
          <h2>Each category on its own</h2>
          <span className="muted small">Lowest estimated volatility after adding first</span>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Category</th>
                <th className="num">Its volatility</th>
                <th>Correlation with you</th>
                <th className="num">Portfolio after</th>
                <th className="num">Change</th>
                <th className="num">Worst fall after</th>
              </tr>
            </thead>
            <tbody>
              {s.options.filter((o) => o.analysed).map((o) => (
                <OptionRow key={o.proxy_isin} c={o} />
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <ul className="muted small">
        {best && (
          <li>
            Shown first: {best.category.toLowerCase()}, the calmest category that lowers your estimated volatility. The table is
            ordered by the estimate, which also weighs how each category moves with your holdings; on past dates, leading with the
            calmest category held up better (see "How well it works").
          </li>
        )}
        {s.notes.map((n) => (
          <li key={n}>{n}</li>
        ))}
        <li>
          Volatility forecasts from {s.forecast_model ?? "past prices (no forecast run yet)"}; correlations and the past-volatility and
          "worst fall" figures from {s.start_date && s.end_date ? `${formatDate(s.start_date)} to ${formatDate(s.end_date)}` : "the window"}.
          A category that calmed a portfolio in the past may not do so in future.
        </li>
      </ul>
    </>
  );
}
