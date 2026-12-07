import { Link } from "react-router-dom";

import { ExplainBox } from "./Explain";
import { formatDate, formatINR, formatQty, signClass } from "../lib/format";
import { useTaxTiming } from "../lib/queries";
import type { Harvest, LotTiming, TaxCost } from "../lib/types";

const label = (x: { symbol: string | null; name: string }) => x.symbol ?? x.name;

/** "₹1,040.00" for flat-rate tax, or "₹5,608 to slab" when the sale only adds slab-rate income. */
function Cost({ c }: { c: TaxCost | null }) {
  if (!c) return <>—</>;
  const tax = Number(c.tax);
  const slab = Number(c.slab_income);
  return (
    <>
      {(tax !== 0 || slab === 0) && <span className={tax < 0 ? "pos" : undefined}>{formatINR(c.tax)}</span>}
      {slab !== 0 && (
        <div className="muted small" title="Added to (or taken off) income taxed at your slab rate">
          {slab > 0 ? "+" : ""}
          {formatINR(c.slab_income)} slab income
        </div>
      )}
    </>
  );
}

function when(l: LotTiming) {
  if (l.long_term_on === null) return <span title={l.rule_now}>never (always short term)</span>;
  if (l.days_to_long_term === 0) return <span className="muted">already</span>;
  return (
    <>
      {formatDate(l.long_term_on)}
      <div className="muted small">in {l.days_to_long_term} days</div>
    </>
  );
}

function HarvestList({ items }: { items: Harvest[] }) {
  return (
    <ul className="stack-tight">
      {items.map((h) => (
        <li key={h.isin}>
          <Link to={`/holdings/${h.isin}`}>{label(h)}</Link>: first {formatQty(h.units)} units{" "}
          <span className={signClass(h.gain)}>{formatINR(h.gain)}</span>
        </li>
      ))}
    </ul>
  );
}

export function TaxTimingPanel() {
  const q = useTaxTiming();
  if (q.isPending) return <p className="muted">Working out tax timing…</p>;
  if (q.isError) return <p className="alert alert-error">Couldn't load tax timing: {q.error.message}</p>;
  const t = q.data;
  if (t.lots.length === 0 && t.unpriced.length === 0) return <p className="muted">No open holdings yet.</p>;

  const taxFree = Math.min(Number(t.exemption_left), Math.max(Number(t.gain_harvest_total), 0));
  // Biggest saving first: that's what makes waiting worth considering.
  const waiting = t.lots
    .filter((l) => l.saving_by_waiting !== null && Number(l.saving_by_waiting) > 0)
    .sort((a, b) => Number(b.saving_by_waiting) - Number(a.saving_by_waiting));

  return (
    <>
      <ExplainBox request={{ topic: "tax_timing" }} />
      <section className="stats stats-lime">
        <div className="stat">
          <div className="stat-label">Financial year {t.fy}</div>
          <div className="stat-value">{t.days_to_fy_end} days</div>
          <div className="stat-sub muted">left until {formatDate(t.fy_end)}</div>
        </div>
        <div className="stat">
          <div className="stat-label">
            s.112A exemption left <span className="muted" title="Long-term equity gains up to this amount in a financial year are tax free">ⓘ</span>
          </div>
          <div className="stat-value">{formatINR(t.exemption_left)}</div>
          <div className="stat-sub muted">of {formatINR(t.exemption_limit)} this year</div>
        </div>
        <div className="stat">
          <div className="stat-label">Long-term equity gains on hand</div>
          <div className="stat-value">{formatINR(t.gain_harvest_total)}</div>
          <div className="stat-sub muted">
            {Number(t.gain_harvest_total) > 0
              ? `${formatINR(String(taxFree))} of it could be realised tax free; tax if all sold now ${formatINR(t.gain_harvest_tax)}`
              : "None yet"}
          </div>
        </div>
        <div className="stat">
          <div className="stat-label">Losses on hand</div>
          <div className={`stat-value ${signClass(t.loss_harvest_total)}`}>{formatINR(t.loss_harvest_total)}</div>
          <div className="stat-sub muted">
            Would cut this year's tax by {formatINR(t.loss_harvest_saving)} (tax so far {formatINR(t.realised_tax)})
          </div>
        </div>
      </section>

      {waiting.length > 0 && (
        <section className="card card-pad">
          <h2>Where waiting for long term saves the most</h2>
          <ul className="stack-tight">
            {waiting.slice(0, 5).map((l) => (
              <li key={`${l.isin}-${l.position_in_fifo}`}>
                <strong>{label(l)}</strong>: selling on or after {formatDate(l.long_term_on!)} ({l.days_to_long_term} days) instead of today
                would cut the tax on this lot from {formatINR(l.tax_if_sold_now.tax)} to {formatINR(l.tax_if_sold_later!.tax)}, at today's price.
              </li>
            ))}
          </ul>
        </section>
      )}

      <section className="card">
        <div className="card-head card-pad-x">
          <h2>Open lots</h2>
          <span className="muted small">Soonest to turn long term first</span>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Holding</th>
                <th>Bought</th>
                <th className="num">Units</th>
                <th className="num">Gain today</th>
                <th>Now</th>
                <th className="num">Tax if sold now</th>
                <th>Long term from</th>
                <th className="num">Tax then</th>
                <th className="num">Saved by waiting</th>
              </tr>
            </thead>
            <tbody>
              {t.lots.map((l) => (
                <tr key={`${l.isin}-${l.position_in_fifo}`}>
                  <td>
                    <Link to={`/holdings/${l.isin}`}>{label(l)}</Link>
                    {!l.classification_certain && (
                      <span className="badge badge-warn" title={l.asset_basis}>
                        check type
                      </span>
                    )}
                    {Number(l.units_before) > 0 && (
                      <div className="muted small">after the first {formatQty(l.units_before)} units (FIFO)</div>
                    )}
                  </td>
                  <td className="nowrap">{formatDate(l.acquired_on)}</td>
                  <td className="num">{formatQty(l.quantity)}</td>
                  <td className={`num ${signClass(l.gain)}`}>{formatINR(l.gain)}</td>
                  <td title={l.rule_now}>{l.term_now === "LONG" ? "Long term" : "Short term"}</td>
                  <td className="num">
                    <Cost c={l.tax_if_sold_now} />
                  </td>
                  <td>{when(l)}</td>
                  <td className="num">
                    <Cost c={l.tax_if_sold_later} />
                  </td>
                  <td className="num">
                    {l.saving_by_waiting === null ? "—" : <span className={signClass(l.saving_by_waiting)}>{formatINR(l.saving_by_waiting)}</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {(t.gain_harvest.length > 0 || t.loss_harvest.length > 0) && (
        <div className="grid-dash">
          {t.gain_harvest.length > 0 && (
            <section className="card card-pad">
              <h2>Long-term equity gains</h2>
              <p className="muted small">The units that can be sold before reaching a short-term lot (FIFO sells oldest first).</p>
              <HarvestList items={t.gain_harvest} />
            </section>
          )}
          {t.loss_harvest.length > 0 && (
            <section className="card card-pad">
              <h2>Holdings at a loss</h2>
              <p className="muted small">A loss booked this year is first set off against this year's gains.</p>
              <HarvestList items={t.loss_harvest} />
            </section>
          )}
        </div>
      )}

      {t.unpriced.length > 0 && <p className="alert alert-info">No price yet, left out: {t.unpriced.join(", ")}.</p>}

      <ul className="muted small">
        {t.notes.map((n) => (
          <li key={n}>{n}</li>
        ))}
        <li>Tax rules as checked on {formatDate(t.rules_verified_on)}; surcharge isn't included. See the Tax page for sales already made.</li>
      </ul>
    </>
  );
}
