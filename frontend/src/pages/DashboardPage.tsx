import { useState } from "react";
import { Link } from "react-router-dom";

import { GrowthChart } from "../components/GrowthChart";
import { formatDate, formatINR, formatPct, signClass, TYPE_LABELS } from "../lib/format";
import { useAllocation, useHealth, useHoldings, useMe, useSummary, useTaxTiming, useXirr } from "../lib/queries";
import type { Allocation, AllocationBy, HealthPeriod, XirrResult } from "../lib/types";

/** The caveat to show under an XIRR figure, if any. */
export function xirrNote(r: XirrResult): string {
  if (r.xirr_pct === null) return r.days === 0 ? "Needs at least a day of history" : "Not defined for these cash flows";
  if (r.short_period) return `Annualised from ${r.days} day${r.days === 1 ? "" : "s"}, read with care`;
  return `Annualised over ${(r.days / 365).toFixed(1)} years`;
}

/** "Good morning" etc. by the hour in IST (rule 11), whatever the browser's timezone. */
function greeting(): string {
  const h = Number(new Intl.DateTimeFormat("en-IN", { hour: "numeric", hourCycle: "h23", timeZone: "Asia/Kolkata" }).format(new Date()));
  return h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening";
}

/** A rupee amount with the paisa set smaller, as in the hero figure. */
function BigINR({ value }: { value: string }) {
  const s = formatINR(value);
  const dot = s.lastIndexOf(".");
  if (dot < 0) return <>{s}</>;
  return (
    <>
      {s.slice(0, dot)}
      <span className="paisa">{s.slice(dot)}</span>
    </>
  );
}

const COLORS = ["--c1", "--c2", "--c3", "--c4", "--c5", "--c6", "--c7"].map((v) => `var(${v})`);
const MAX_SEGMENTS = 6;

function AllocationBar({ data }: { data: Allocation }) {
  const label = (key: string) => (data.by === "asset_class" ? (TYPE_LABELS[key] ?? key) : key);
  let rows = data.buckets.map((b) => ({ name: label(b.key), weight: Number(b.weight_pct), value: b.value }));
  if (rows.length > MAX_SEGMENTS + 1) {
    const rest = rows.slice(MAX_SEGMENTS);
    rows = [
      ...rows.slice(0, MAX_SEGMENTS),
      {
        name: `Other (${rest.length})`,
        weight: rest.reduce((s, r) => s + r.weight, 0),
        value: String(rest.reduce((s, r) => s + Number(r.value), 0)),
      },
    ];
  }
  return (
    <>
      <div className="seg-bar" role="img" aria-label="Allocation">
        {rows.map((r, i) => (
          <span key={r.name} title={`${r.name} ${r.weight.toFixed(2)}%`} style={{ flexGrow: Math.max(r.weight, 0.6), background: COLORS[i] }} />
        ))}
      </div>
      <ul className="seg-legend">
        {rows.map((r, i) => (
          <li key={r.name}>
            <span className="swatch" style={{ background: COLORS[i] }} />
            <span className="legend-name">{r.name}</span>
            <span className="mono muted">{formatPct(String(r.weight), { signed: false })}</span>
          </li>
        ))}
      </ul>
    </>
  );
}

export function DashboardPage() {
  const summary = useSummary();
  const xirr = useXirr();
  const me = useMe();
  const [by, setBy] = useState<AllocationBy>("asset_class");
  const [period, setPeriod] = useState<HealthPeriod>("1y");
  const allocation = useAllocation(by);
  const health = useHealth(period);
  const tax = useTaxTiming();
  const holdings = useHoldings();

  if (summary.isPending) return <p className="muted">Loading your portfolio…</p>;
  if (summary.isError) return <p className="alert alert-error">Couldn't load the portfolio: {summary.error.message}</p>;

  const s = summary.data;
  const firstName = me.data?.full_name?.trim().split(/\s+/)[0];

  if (s.holdings_count === 0 && Number(s.realized_pnl) === 0) {
    return (
      <div className="empty">
        <h1>Your portfolio is empty</h1>
        <p className="muted">Record a buy to start. Holdings, P/L and allocation are all worked out from your transactions.</p>
        <Link to="/transactions" className="btn btn-primary">
          Add your first transaction
        </Link>
      </div>
    );
  }

  const h = health.data;
  const growth = h?.growth ?? [];
  const last = growth.length ? growth[growth.length - 1] : null;
  // Both lines start at 100, so the gap at the end is in percentage points of return.
  const gap = last?.portfolio != null && last.benchmark != null ? Number(last.portfolio) - Number(last.benchmark) : null;
  const t = tax.data;
  const usedPct = t ? Math.min(100, (Number(t.exemption_used) / Number(t.exemption_limit)) * 100) : 0;
  const top = (holdings.data ?? []).slice(0, 5);

  return (
    <div className="bento">
      {/* Hero: greeting, value and the growth chart */}
      <section className="card hero span-8">
        <div className="hero-head">
          <div>
            <h1 className="hello">
              {greeting()}
              {firstName ? (
                <>
                  , <span className="accent-text">{firstName}</span>
                </>
              ) : null}
            </h1>
            <p className="muted">Here's your portfolio at a glance · valued {formatDate(s.as_of)}</p>
          </div>
          <div className="hero-value">
            <div className="muted small">Current value</div>
            <div className="big-number mono">
              <BigINR value={s.current_value} />
            </div>
            <div className={`mono small ${signClass(s.unrealized_pnl)}`}>
              {Number(s.unrealized_pnl) > 0 ? "+" : ""}
              {formatINR(s.unrealized_pnl)} ({formatPct(s.unrealized_pnl_pct)}) <span className="muted">· unrealised</span>
            </div>
          </div>
        </div>

        <div className="chart-head">
          <div className="chart-legend">
            <span>
              <i className="key key-accent" /> Your holdings
            </span>
            <span>
              <i className="key key-dashed" /> {h?.benchmark_name ?? "Nifty 50"}
            </span>
            {gap !== null && (
              <span className={`chip ${gap >= 0 ? "chip-accent" : "chip-neg"} mono`}>
                {gap >= 0 ? "+" : ""}
                {gap.toFixed(2)} pts vs {h?.benchmark_name ?? "Nifty 50"}
              </span>
            )}
          </div>
          <div className="segmented segmented-sm" role="radiogroup" aria-label="Chart period">
            {(["1y", "2y"] as const).map((p) => (
              <button key={p} type="button" role="radio" aria-checked={period === p} className={period === p ? "on" : undefined} onClick={() => setPeriod(p)}>
                {p.toUpperCase()}
              </button>
            ))}
          </div>
        </div>
        <div className="growth-chart">
          {health.isPending && <p className="muted small">Loading the chart…</p>}
          {health.isError && <p className="alert alert-error">{health.error.message}</p>}
          {h && growth.length === 0 && <p className="muted small">Not enough price history yet to draw this.</p>}
          {h && growth.length > 0 && <GrowthChart data={growth} benchmark={h.benchmark_name} />}
        </div>
        <p className="muted tiny">
          ₹100 put into today's holdings at today's weights at the start of the period, against ₹100 in the {h?.benchmark_name ?? "Nifty 50"}. This
          is how the current mix behaved, not your actual past returns
          {h && Number(h.value_covered_pct) < 99.995 ? `; covers ${formatPct(h.value_covered_pct, { signed: false })} of your holdings by value` : ""}.
        </p>
      </section>

      {/* Highlight: the one figure worth acting on this year */}
      <section className="card highlight span-4">
        <div className="hl-head">
          <span>Tax-free gains left</span>
          {t && <span className="hl-pill">FY {t.fy}</span>}
        </div>
        {tax.isPending && <p>Loading…</p>}
        {tax.isError && <p>Couldn't load tax timing.</p>}
        {t && (
          <>
            <div className="hl-number mono">{formatINR(t.exemption_left)}</div>
            <p className="hl-sub">of the {formatINR(t.exemption_limit)} s.112A exemption for long-term equity gains</p>
            <div className="hl-meter">
              <span style={{ width: `${usedPct}%` }} />
            </div>
            <div className="hl-meter-labels">
              <span>{formatINR(t.exemption_used)} used</span>
              <span>{t.days_to_fy_end} days to 31 Mar</span>
            </div>
            <dl className="hl-rows">
              <div>
                <dt>Long-term equity gains on hand</dt>
                <dd className="mono">{formatINR(t.gain_harvest_total)}</dd>
              </div>
              <div>
                <dt>Losses on hand</dt>
                <dd className="mono">{formatINR(t.loss_harvest_total)}</dd>
              </div>
              <div>
                <dt>Tax on this year's sales so far</dt>
                <dd className="mono">{formatINR(t.realised_tax)}</dd>
              </div>
            </dl>
            <Link to="/insights?tab=tax" className="hl-link">
              Open tax timing →
            </Link>
          </>
        )}
      </section>

      {/* Key figures */}
      <section className="stats span-12">
        <div className="stat">
          <div className="stat-label">Invested</div>
          <div className="stat-value">{formatINR(s.invested)}</div>
          <div className="stat-sub muted">
            across <Link to="/holdings">{s.holdings_count} holdings</Link>
          </div>
        </div>
        <div className="stat">
          <div className="stat-label">Unrealised P/L</div>
          <div className={`stat-value ${signClass(s.unrealized_pnl)}`}>{formatINR(s.unrealized_pnl)}</div>
          <div className={`stat-sub ${signClass(s.unrealized_pnl_pct)}`}>{formatPct(s.unrealized_pnl_pct)}</div>
        </div>
        <div className="stat">
          <div className="stat-label">Realised P/L</div>
          <div className={`stat-value ${signClass(s.realized_pnl)}`}>{formatINR(s.realized_pnl)}</div>
          <div className="stat-sub muted">From completed sells, FIFO</div>
        </div>
        <div className="stat">
          <div className="stat-label">
            XIRR <span className="muted" title="Annualised return that accounts for when each rupee went in and came out">ⓘ</span>
          </div>
          <div className={`stat-value ${signClass(xirr.data?.portfolio.xirr_pct)}`}>
            {xirr.isPending ? "…" : formatPct(xirr.data?.portfolio.xirr_pct)}
          </div>
          <div className="stat-sub muted">{xirr.data && xirrNote(xirr.data.portfolio)}</div>
        </div>
      </section>

      {(s.unpriced_holdings > 0 || s.estimated_holdings > 0) && (
        <p className="alert alert-info span-12">
          {s.unpriced_holdings > 0 &&
            `${s.unpriced_holdings} holding${s.unpriced_holdings > 1 ? "s have" : " has"} no price yet and ${s.unpriced_holdings > 1 ? "are" : "is"} counted at cost. `}
          {s.estimated_holdings > 0 &&
            `${s.estimated_holdings} bond${s.estimated_holdings > 1 ? "s are" : " is"} valued at face value plus accrued interest (estimated).`}
        </p>
      )}

      {/* Allocation */}
      <section className="card span-5">
        <div className="card-head">
          <h2>Allocation</h2>
          <div className="segmented segmented-sm" role="radiogroup" aria-label="Group allocation by">
            {(["asset_class", "sector"] as const).map((k) => (
              <button key={k} type="button" role="radio" aria-checked={by === k} className={by === k ? "on" : undefined} onClick={() => setBy(k)}>
                {k === "asset_class" ? "Asset class" : "Sector"}
              </button>
            ))}
          </div>
        </div>
        {allocation.isPending && <p className="muted">Loading…</p>}
        {allocation.isError && <p className="alert alert-error">{allocation.error.message}</p>}
        {allocation.data && (
          <>
            <div className="big-number-sm mono">{formatINR(allocation.data.total_value)}</div>
            {allocation.data.buckets.length > 0 && <AllocationBar data={allocation.data} />}
          </>
        )}
      </section>

      {/* Top holdings */}
      <section className="card span-4">
        <div className="card-head">
          <h2>Top holdings</h2>
          <Link to="/holdings" className="small">
            See all
          </Link>
        </div>
        {holdings.isPending && <p className="muted">Loading…</p>}
        <ul className="top-list">
          {top.map((x) => (
            <li key={x.isin}>
              <Link to={`/holdings/${x.isin}`} className="top-row">
                <span className="top-name">
                  <strong>{x.symbol ?? x.name}</strong>
                  <span className="muted tiny">{TYPE_LABELS[x.type] ?? x.type}</span>
                </span>
                <span className="top-fig">
                  <span className="mono">{formatPct(x.weight_pct, { signed: false })}</span>
                  <span className={`mono tiny ${signClass(x.unrealized_pnl_pct)}`}>{formatPct(x.unrealized_pnl_pct)}</span>
                </span>
              </Link>
              <div className="top-bar">
                <span style={{ width: `${Math.min(100, Number(x.weight_pct))}%` }} />
              </div>
            </li>
          ))}
        </ul>
      </section>

      {/* Health snapshot */}
      <section className="card span-3">
        <div className="card-head">
          <h2>Health</h2>
          <span className="chip mono">{period.toUpperCase()}</span>
        </div>
        {h && (
          <dl className="kv">
            <div>
              <dt>Volatility</dt>
              <dd className="mono">{formatPct(h.portfolio.volatility_pct, { signed: false })}</dd>
              <dd className="muted tiny">
                {h.benchmark_name} {formatPct(h.benchmark.volatility_pct, { signed: false })}
              </dd>
            </div>
            <div>
              <dt>Worst fall</dt>
              <dd className="mono">{formatPct(h.portfolio.max_drawdown_pct, { signed: false })}</dd>
              <dd className="muted tiny">
                {h.benchmark_name} {formatPct(h.benchmark.max_drawdown_pct, { signed: false })}
              </dd>
            </div>
            <div>
              <dt>Beta</dt>
              <dd className="mono">{h.portfolio.beta == null ? "—" : Number(h.portfolio.beta).toFixed(2)}</dd>
            </div>
            <div>
              <dt>Effective holdings</dt>
              <dd className="mono">{h.concentration.effective_holdings == null ? "—" : Number(h.concentration.effective_holdings).toFixed(1)}</dd>
              <dd className="muted tiny">of {h.concentration.holdings_count}</dd>
            </div>
          </dl>
        )}
        <Link to="/insights" className="small">
          Full health check →
        </Link>
      </section>

      <p className="muted tiny span-12">
        Educational information, not investment or tax advice, and not a recommendation to buy or sell anything. Past price behaviour can
        change, and tax figures are estimates under the rules as recorded. Securities Saathi is not a SEBI-registered investment adviser.
      </p>
    </div>
  );
}
