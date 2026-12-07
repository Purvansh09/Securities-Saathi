import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Area, AreaChart, CartesianGrid, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { api } from "../lib/api";
import { formatDate, formatINR } from "../lib/format";

const RANGES = { "3M": 92, "1Y": 366, "2Y": 731 } as const;
type Range = keyof typeof RANGES;

const month = new Intl.DateTimeFormat("en-IN", { month: "short", year: "2-digit", timeZone: "UTC" });
const tick = (d: string) => {
  const [y, m] = d.split("-").map(Number);
  return month.format(new Date(Date.UTC(y, m - 1, 1)));
};

function daysAgo(n: number): string {
  const d = new Date();
  d.setUTCDate(d.getUTCDate() - n);
  return d.toISOString().slice(0, 10);
}

/** Daily closing price for one security, with the user's average cost as a dashed line. */
export function PriceChart({ isin, avgCost }: { isin: string; avgCost: string | null }) {
  const [range, setRange] = useState<Range>("1Y");
  const from = daysAgo(RANGES[range]);
  const q = useQuery({ queryKey: ["securities", "history", isin, from], queryFn: () => api.priceHistory(isin, from), staleTime: 10 * 60_000 });

  const rows = (q.data?.points ?? []).map((p) => ({ date: p.price_date, price: Number(p.price) }));
  const first = rows[0]?.price;
  const last = rows[rows.length - 1]?.price;
  const change = first && last ? ((last - first) / first) * 100 : null;
  const avg = avgCost == null ? null : Number(avgCost);
  // Only draw the cost line when it lies within the prices shown; stretching the axis to a cost far
  // below (an old buy) would flatten the price line into nothing.
  const lo = Math.min(...rows.map((r) => r.price));
  const hi = Math.max(...rows.map((r) => r.price));
  const avgInRange = avg !== null && rows.length > 0 && avg >= lo * 0.9 && avg <= hi * 1.1;

  return (
    <section className="card">
      <div className="card-head">
        <div className="chart-legend">
          <h2 style={{ margin: 0 }}>Price</h2>
          {change !== null && (
            <span className={`chip mono ${change >= 0 ? "chip-accent" : "chip-neg"}`}>
              {change >= 0 ? "+" : ""}
              {change.toFixed(2)}% in {range}
            </span>
          )}
          {avg !== null && (
            <span>
              {avgInRange && <i className="key key-dashed" />} your avg cost {formatINR(avgCost)}
            </span>
          )}
        </div>
        <div className="segmented segmented-sm" role="radiogroup" aria-label="Chart range">
          {(Object.keys(RANGES) as Range[]).map((r) => (
            <button key={r} type="button" role="radio" aria-checked={range === r} className={range === r ? "on" : undefined} onClick={() => setRange(r)}>
              {r}
            </button>
          ))}
        </div>
      </div>
      <div className="growth-chart">
        {q.isPending && <p className="muted small">Loading prices…</p>}
        {q.isError && <p className="alert alert-error">{q.error.message}</p>}
        {q.data && rows.length < 2 && <p className="muted small">Not enough price history to draw a chart.</p>}
        {rows.length >= 2 && (
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={rows} margin={{ top: 8, right: 4, bottom: 0, left: 0 }}>
              <defs>
                <linearGradient id="priceFill" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="var(--accent)" stopOpacity={0.28} />
                  <stop offset="100%" stopColor="var(--accent)" stopOpacity={0} />
                </linearGradient>
              </defs>
              <CartesianGrid vertical={false} stroke="rgb(255 255 255 / 0.05)" strokeDasharray="2 6" />
              <XAxis dataKey="date" tickFormatter={tick} minTickGap={48} tick={{ fill: "var(--text-3)", fontSize: 11 }} axisLine={false} tickLine={false} />
              <YAxis
                orientation="right"
                domain={["auto", "auto"]}
                width={56}
                tick={{ fill: "var(--text-3)", fontSize: 11 }}
                axisLine={false}
                tickLine={false}
                tickFormatter={(v: number) => v.toLocaleString("en-IN", { maximumFractionDigits: 0 })}
              />
              <Tooltip
                cursor={{ stroke: "rgb(255 255 255 / 0.2)", strokeDasharray: "3 3" }}
                labelFormatter={(d) => formatDate(String(d))}
                formatter={(v) => [formatINR(String(v)), "Close"]}
                contentStyle={{
                  background: "rgb(22 24 29 / 0.92)",
                  border: "1px solid var(--border-strong)",
                  borderRadius: 12,
                  color: "var(--text)",
                  fontSize: 12,
                }}
                itemStyle={{ color: "var(--text)" }}
                labelStyle={{ color: "var(--text-2)", marginBottom: 4 }}
              />
              {avgInRange && <ReferenceLine y={avg} stroke="var(--lav)" strokeDasharray="4 4" ifOverflow="extendDomain" />}
              <Area
                type="monotone"
                dataKey="price"
                stroke="var(--accent)"
                strokeWidth={2}
                fill="url(#priceFill)"
                dot={false}
                activeDot={{ r: 4, fill: "var(--accent)", stroke: "var(--bg)", strokeWidth: 2 }}
                isAnimationActive={false}
              />
            </AreaChart>
          </ResponsiveContainer>
        )}
      </div>
      <p className="muted tiny">Daily closing prices (NAV for mutual funds), not adjusted for splits or bonus issues.</p>
    </section>
  );
}
