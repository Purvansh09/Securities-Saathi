import { Link, useNavigate, useSearchParams } from "react-router-dom";

import { DownloadButtons } from "../components/DownloadButtons";
import { formatDate, formatINR, formatPct, formatQty, signClass, TYPE_LABELS } from "../lib/format";
import { useHoldings, useXirr } from "../lib/queries";
import type { SecurityType } from "../lib/types";

const FILTERS: (SecurityType | undefined)[] = [undefined, "STOCK", "ETF", "MF", "BOND"];

export function HoldingsPage() {
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  const raw = params.get("type");
  const type = FILTERS.includes(raw as SecurityType) ? (raw as SecurityType) : undefined;
  const holdings = useHoldings(type);
  const xirr = useXirr();
  const xirrOf = (isin: string) => xirr.data?.holdings.find((h) => h.isin === isin);

  return (
    <div className="stack-lg">
      <div className="page-head">
        <div>
          <h1>Holdings</h1>
          <p className="muted">Everything you hold now, worked out from your transactions.</p>
        </div>
        <div className="head-actions">
          <DownloadButtons path="/reports/holdings" filename="holdings-statement" label="Statement" />
          <Link to="/transactions" className="btn btn-primary btn-sm">
            Add transaction
          </Link>
        </div>
      </div>

      <div className="tabs" role="tablist">
        {FILTERS.map((f) => (
          <button
            key={f ?? "ALL"}
            role="tab"
            aria-selected={type === f}
            className={type === f ? "on" : undefined}
            onClick={() => setParams(f ? { type: f } : {})}
          >
            {f ? TYPE_LABELS[f] : "All"}
          </button>
        ))}
      </div>

      {holdings.isPending && <p className="muted">Loading…</p>}
      {holdings.isError && <p className="alert alert-error">{holdings.error.message}</p>}
      {holdings.data?.length === 0 && <p className="muted">No {type ? TYPE_LABELS[type].toLowerCase() : "holdings"} right now.</p>}

      {holdings.data &&
        holdings.data.length > 0 &&
        (() => {
          // Totals of the rows shown (display only; the API's /portfolio/summary is the source for the
          // whole portfolio). Unpriced holdings count at cost, as on the dashboard.
          const rows = holdings.data;
          const value = rows.reduce((a, h) => a + Number(h.market_value ?? h.invested), 0);
          const invested = rows.reduce((a, h) => a + Number(h.invested), 0);
          const pnl = rows.reduce((a, h) => a + Number(h.unrealized_pnl ?? 0), 0);
          const weight = rows.reduce((a, h) => a + Number(h.weight_pct), 0);
          const best = [...rows]
            .filter((h) => h.unrealized_pnl_pct != null)
            .sort((a, b) => Number(b.unrealized_pnl_pct) - Number(a.unrealized_pnl_pct))[0];
          return (
            <section className="stats stats-lime">
              <div className="stat">
                <div className="stat-label">{type ? TYPE_LABELS[type] : "All holdings"}</div>
                <div className="stat-value">{formatINR(String(value))}</div>
                <div className="stat-sub muted">
                  {rows.length} holding{rows.length === 1 ? "" : "s"} · {formatPct(String(weight), { signed: false })} of the portfolio
                </div>
              </div>
              <div className="stat">
                <div className="stat-label">Invested</div>
                <div className="stat-value">{formatINR(String(invested))}</div>
                <div className="stat-sub muted">cost of what you still hold</div>
              </div>
              <div className="stat">
                <div className="stat-label">Unrealised P/L</div>
                <div className={`stat-value ${signClass(String(pnl))}`}>{formatINR(String(pnl))}</div>
                <div className={`stat-sub ${signClass(String(pnl))}`}>{invested > 0 ? formatPct(String((pnl / invested) * 100)) : "—"}</div>
              </div>
              <div className="stat">
                <div className="stat-label">Best performer</div>
                <div className="stat-value">{best ? (best.symbol ?? best.name) : "—"}</div>
                <div className={`stat-sub ${signClass(best?.unrealized_pnl_pct)}`}>{best ? formatPct(best.unrealized_pnl_pct) : ""}</div>
              </div>
            </section>
          );
        })()}

      {holdings.data && holdings.data.length > 0 && (
        <div className="card flush">
          <div className="table-wrap">
            <table className="holdings">
              <thead>
                <tr>
                  <th>Security</th>
                  <th className="num">Qty</th>
                  <th className="num">Invested · avg cost</th>
                  <th className="num">Price</th>
                  <th className="num">Value · weight</th>
                  <th className="num">Unrealised P/L</th>
                  <th className="num" title="Annualised return (XIRR)">
                    XIRR
                  </th>
                </tr>
              </thead>
              <tbody>
                {holdings.data.map((h) => (
                  <tr key={h.isin} className="clickable" onClick={() => navigate(`/holdings/${h.isin}`)}>
                    <td>
                      <Link to={`/holdings/${h.isin}`} className="sec-name" onClick={(e) => e.stopPropagation()}>
                        {h.symbol ?? h.name}
                      </Link>
                      <div className="muted small ellipsis">
                        {h.symbol ? h.name : h.isin} · {TYPE_LABELS[h.type]}
                      </div>
                    </td>
                    <td className="num">{formatQty(h.quantity)}</td>
                    <td className="num">
                      {formatINR(h.invested)}
                      <div className="muted small">{formatINR(h.avg_cost)}</div>
                    </td>
                    <td className="num">
                      {h.price ? (
                        <>
                          {formatINR(h.price)}
                          {h.price_estimated && (
                            <span className="badge" title="Face value + accrued interest">
                              est.
                            </span>
                          )}
                          {h.price_date && <div className="muted small">{formatDate(h.price_date)}</div>}
                        </>
                      ) : (
                        <span className="badge badge-warn" title="No price yet, counted at cost">
                          no price
                        </span>
                      )}
                    </td>
                    <td className="num">
                      {formatINR(h.market_value ?? h.invested)}
                      <div className="weight-cell">
                        <span className="mini-bar">
                          <span style={{ width: `${Math.min(100, Number(h.weight_pct))}%` }} />
                        </span>
                        <span className="muted small">{formatPct(h.weight_pct, { signed: false })}</span>
                      </div>
                    </td>
                    <td className={`num ${signClass(h.unrealized_pnl)}`}>
                      {formatINR(h.unrealized_pnl)}
                      <div className="small">{formatPct(h.unrealized_pnl_pct)}</div>
                    </td>
                    {(() => {
                      const x = xirrOf(h.isin);
                      return (
                        <td
                          className={`num ${signClass(x?.xirr_pct)}`}
                          title={x?.short_period ? `Annualised from ${x.days} days; short periods exaggerate` : undefined}
                        >
                          {x ? formatPct(x.xirr_pct) : "…"}
                          {x?.short_period && x.xirr_pct !== null && <span className="badge">&lt;1y</span>}
                        </td>
                      );
                    })()}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
