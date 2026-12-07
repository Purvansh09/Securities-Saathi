import { useState } from "react";
import { Link } from "react-router-dom";

import { formatDate, formatDateTimeIST, TYPE_LABELS } from "../lib/format";
import { useNews } from "../lib/queries";
import type { HoldingNews } from "../lib/types";

const WINDOWS = [7, 30, 90] as const;

/** -1..1 -> a word, so a figure like 0.12 isn't read as a rating. Bands are display-only. */
function tone(score: string): { word: string; cls?: string } {
  const s = Number(score);
  if (s >= 0.25) return { word: "mostly positive", cls: "pos" };
  if (s <= -0.25) return { word: "mostly negative", cls: "neg" };
  return { word: "mixed or neutral" };
}

const LABEL_CLASS = { positive: "pos", negative: "neg", neutral: "muted" } as const;

function HoldingCard({ h, days }: { h: HoldingNews; days: number }) {
  const t = h.average_score !== null ? tone(h.average_score) : null;
  return (
    <section className="card card-pad">
      <div className="card-head">
        <h2>
          <Link to={`/holdings/${h.isin}`}>{h.symbol ?? h.name}</Link> <span className="muted small">{h.name}</span>
        </h2>
        {t && (
          <span className={t.cls} title="Average of P(positive) − P(negative) over the scored headlines, from −1 to +1">
            {t.word} ({Number(h.average_score).toFixed(2)})
          </span>
        )}
      </div>
      <p className="muted small">
        {h.headlines_in_window} headline{h.headlines_in_window === 1 ? "" : "s"} in the last {days} days: {h.positive} positive,{" "}
        {h.negative} negative, {h.neutral} neutral
        {h.scored_in_window < h.headlines_in_window && `, ${h.headlines_in_window - h.scored_in_window} not scored yet`}
      </p>
      <ul className="stack-tight">
        {h.latest.map((n) => (
          <li key={n.url}>
            <a href={n.url} target="_blank" rel="noopener noreferrer nofollow">
              {n.title}
            </a>
            <div className="muted small">
              {n.source ?? "unknown source"} · {formatDateTimeIST(n.published_at)}
              {n.label && <span className={LABEL_CLASS[n.label]}> · {n.label}</span>}
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}

export function NewsPanel() {
  const [days, setDays] = useState<number>(30);
  const q = useNews(days);
  if (q.isPending) return <p className="muted">Loading headlines…</p>;
  if (q.isError) return <p className="alert alert-error">Couldn't load news: {q.error.message}</p>;
  const r = q.data;
  if (r.holdings.length === 0) return <p className="muted">No open holdings yet.</p>;

  const withNews = r.holdings.filter((h) => h.status === "OK");
  const quiet = r.holdings.filter((h) => h.status === "NO_RECENT_NEWS");
  const untracked = r.holdings.filter((h) => h.status === "NOT_TRACKED");

  return (
    <>
      <div className="page-head">
        <p className="muted small">
          Headlines naming each company, scored for tone by FinBERT ({r.model}).{" "}
          {r.last_fetched_at ? `Last fetched ${formatDateTimeIST(r.last_fetched_at)}.` : "Not fetched yet."}
        </p>
        <div className="segmented segmented-sm" role="radiogroup" aria-label="Window">
          {WINDOWS.map((d) => (
            <button key={d} type="button" role="radio" aria-checked={days === d} className={days === d ? "on" : undefined} onClick={() => setDays(d)}>
              {d} days
            </button>
          ))}
        </div>
      </div>

      {withNews.map((h) => (
        <HoldingCard key={h.isin} h={h} days={days} />
      ))}

      {quiet.length > 0 && (
        <p className="alert alert-info">
          No recent news in the last {days} days for {quiet.map((h) => h.symbol ?? h.name).join(", ")}. That is no news, not a
          neutral score.
        </p>
      )}
      {untracked.length > 0 && (
        <p className="muted small">
          Not tracked: {untracked.map((h) => `${h.symbol ?? h.name} (${TYPE_LABELS[h.type]})`).join(", ")}. Funds, ETFs and bonds
          have no company news; stocks are tracked once the nightly news job has run for them.
        </p>
      )}

      <ul className="muted small">
        <li>
          Headlines from the <a href="https://www.gdeltproject.org/" target="_blank" rel="noopener noreferrer">GDELT Project</a>
          {" "}(Indian English-language sources). Only headlines are stored and scored; follow a link for the article.
        </li>
        <li>
          Tone describes how headlines are worded. It is not a forecast and not a reason to buy or sell. Headlines that
          only mention a company in passing, or companies whose name is an everyday word, can be misattributed.
        </li>
        <li>Window ends {formatDate(r.as_of)}.</li>
      </ul>
    </>
  );
}
