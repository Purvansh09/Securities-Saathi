import { useMutation } from "@tanstack/react-query";

import { api } from "../lib/api";
import { formatDateTimeIST } from "../lib/format";
import type { ExplainRequest, ExplainResponse } from "../lib/types";

const MESSAGES: Record<Exclude<ExplainResponse["status"], "OK">, string> = {
  NOTHING_TO_EXPLAIN: "There is nothing here to explain yet.",
  UNAVAILABLE: "The plain-language summary isn't available right now. The figures on this page are unaffected.",
  REJECTED:
    "Claude's summary was withheld: it contained a figure that isn't on this page, even after one retry. The figures on this page are unaffected.",
};

/** "Explain in plain words": Claude rewrites the figures on this tab (Phase 4 step 7, rule 16).
 *  Only on click, since it sends data to Claude and can cost an API call. Render it with
 *  key={JSON.stringify(request)} so changing the tab's options clears an old answer. */
export function ExplainBox({ request }: { request: ExplainRequest }) {
  const m = useMutation({ mutationFn: () => api.explain(request) });
  const r = m.data;

  return (
    <section className="card card-pad explain">
      <div className="card-head">
        <h2 className="explain-title">
          <span className="ai-mark" aria-hidden="true">
            ✦
          </span>
          In plain words
        </h2>
        {(!r || r.status !== "OK") && (
          <button type="button" className="btn btn-ghost btn-sm" disabled={m.isPending} onClick={() => m.mutate()}>
            {m.isPending ? "Writing…" : r ? "Try again" : "Explain this"}
          </button>
        )}
      </div>

      {!r && !m.isError && (
        <p className="muted small">
          Claude (Anthropic's AI) can summarise the figures on this tab. Only those figures are sent: holding names, percentages
          and rupee amounts, not your account details. Every number in its answer is checked against them.
        </p>
      )}
      {m.isError && <p className="alert alert-error">Couldn't get a summary: {m.error.message}</p>}
      {r && r.status !== "OK" && <p className="muted">{MESSAGES[r.status]}</p>}
      {r?.status === "OK" && (
        <>
          <p>{r.summary}</p>
          {r.points.length > 0 && (
            <ul className="stack-tight">
              {r.points.map((p) => (
                <li key={p}>{p}</li>
              ))}
            </ul>
          )}
          <p className="muted small">
            Written by {r.model} from the figures on this page{r.created_at && ` (${formatDateTimeIST(r.created_at)})`}; every number
            in it was checked against them{r.attempts > 1 && " (the first draft was rejected and rewritten)"}. It explains, it doesn't
            advise.
          </p>
        </>
      )}
      {r?.facts && (
        <details className="small">
          <summary className="muted">What was sent to Claude</summary>
          <pre className="facts">{JSON.stringify(r.facts, null, 1)}</pre>
        </details>
      )}
    </section>
  );
}
