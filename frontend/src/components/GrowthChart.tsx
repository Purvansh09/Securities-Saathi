import { Area, AreaChart, CartesianGrid, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { formatDate } from "../lib/format";
import type { GrowthPoint } from "../lib/types";

const month = new Intl.DateTimeFormat("en-IN", { month: "short", year: "2-digit", timeZone: "UTC" });
const tick = (d: string) => {
  const [y, m] = d.split("-").map(Number);
  return month.format(new Date(Date.UTC(y, m - 1, 1)));
};

/** ₹100 in today's holdings (at today's weights) against the same ₹100 in the benchmark. */
export function GrowthChart({ data, benchmark }: { data: GrowthPoint[]; benchmark: string }) {
  const rows = data.map((p) => ({
    date: p.date,
    portfolio: p.portfolio == null ? null : Number(p.portfolio),
    benchmark: p.benchmark == null ? null : Number(p.benchmark),
  }));

  return (
    <ResponsiveContainer width="100%" height="100%">
      <AreaChart data={rows} margin={{ top: 8, right: 4, bottom: 0, left: 0 }}>
        <defs>
          <linearGradient id="growthFill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="var(--accent)" stopOpacity={0.32} />
            <stop offset="100%" stopColor="var(--accent)" stopOpacity={0} />
          </linearGradient>
        </defs>
        <CartesianGrid vertical={false} stroke="rgb(255 255 255 / 0.05)" strokeDasharray="2 6" />
        <XAxis
          dataKey="date"
          tickFormatter={tick}
          minTickGap={48}
          tick={{ fill: "var(--text-3)", fontSize: 11 }}
          axisLine={false}
          tickLine={false}
        />
        <YAxis
          orientation="right"
          domain={["auto", "auto"]}
          width={38}
          tick={{ fill: "var(--text-3)", fontSize: 11 }}
          axisLine={false}
          tickLine={false}
          tickFormatter={(v: number) => v.toFixed(0)}
        />
        <Tooltip
          cursor={{ stroke: "rgb(255 255 255 / 0.2)", strokeDasharray: "3 3" }}
          labelFormatter={(d) => formatDate(String(d))}
          formatter={(v, name) => [`₹${Number(v).toFixed(2)}`, name === "portfolio" ? "Your holdings" : benchmark]}
          contentStyle={{
            background: "rgb(22 24 29 / 0.92)",
            border: "1px solid var(--border-strong)",
            borderRadius: 12,
            color: "var(--text)",
            fontSize: 12,
            backdropFilter: "blur(12px)",
          }}
          itemStyle={{ color: "var(--text)" }}
          labelStyle={{ color: "var(--text-2)", marginBottom: 4 }}
        />
        <Line
          type="monotone"
          dataKey="benchmark"
          stroke="var(--lav)"
          strokeWidth={1.5}
          strokeDasharray="4 4"
          dot={false}
          isAnimationActive={false}
          connectNulls
        />
        <Area
          type="monotone"
          dataKey="portfolio"
          stroke="var(--accent)"
          strokeWidth={2.2}
          fill="url(#growthFill)"
          dot={false}
          activeDot={{ r: 4, fill: "var(--accent)", stroke: "var(--bg)", strokeWidth: 2 }}
          isAnimationActive={false}
          connectNulls
        />
      </AreaChart>
    </ResponsiveContainer>
  );
}
