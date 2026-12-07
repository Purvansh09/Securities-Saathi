"""Phase 4 step 5b: score unscored headlines with FinBERT (ProsusAI/finbert) on CPU.

    python -m jobs.sentiment            # every headline without a score for this model
    python -m jobs.sentiment --rescore  # drop this model's scores and score everything again

FinBERT is BERT fine-tuned on financial news (Araci 2019, Financial PhraseBank). It returns
P(positive), P(negative), P(neutral) per headline; the stored score is P(positive) - P(negative),
in [-1, 1]. Only headlines are scored (rule: never article text). The label order is read from
the model's own config, not assumed.

Rule 17: this is a measurement of tone in headlines, never a buy/sell signal.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from decimal import Decimal

from jobs._backend import connect

MODEL = "ProsusAI/finbert"
BATCH = 32
MAX_TOKENS = 64  # headlines are short; truncating keeps a batch cheap


def to_row(probs: dict[str, float]) -> tuple[Decimal, Decimal, Decimal, str, Decimal]:
    """{'positive': p, 'negative': n, 'neutral': u} -> stored columns (5 dp, like numeric(6,5))."""
    q = lambda x: Decimal(str(round(float(x), 5)))  # noqa: E731
    pos, neg, neu = q(probs["positive"]), q(probs["negative"]), q(probs["neutral"])
    label = max(probs, key=probs.get)
    score = max(Decimal("-1"), min(Decimal("1"), pos - neg))
    return pos, neg, neu, label, score


class FinBert:
    def __init__(self):
        import torch  # only the jobs venv has these (rule 15)
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        torch.set_num_threads(max(1, torch.get_num_threads()))
        self.torch = torch
        self.tok = AutoTokenizer.from_pretrained(MODEL)
        self.model = AutoModelForSequenceClassification.from_pretrained(MODEL).eval()
        self.labels = [self.model.config.id2label[i].lower() for i in range(self.model.config.num_labels)]
        assert set(self.labels) == {"positive", "negative", "neutral"}, self.labels

    def score(self, titles: list[str]) -> list[dict[str, float]]:
        enc = self.tok(titles, padding=True, truncation=True, max_length=MAX_TOKENS, return_tensors="pt")
        with self.torch.inference_mode():
            p = self.torch.softmax(self.model(**enc).logits, dim=-1).tolist()
        return [dict(zip(self.labels, row)) for row in p]


async def run(rescore: bool) -> dict:
    started = time.monotonic()
    conn = await connect()
    try:
        if rescore:
            await conn.execute("delete from public.sentiment_scores where model = $1", MODEL)
        rows = await conn.fetch(
            """
            select n.id, n.title from public.news_items n
            where not exists (select 1 from public.sentiment_scores s where s.news_item_id = n.id and s.model = $1)
            order by n.id
            """,
            MODEL,
        )
        if not rows:
            return {"job": "sentiment", "model": MODEL, "scored": 0, "seconds": round(time.monotonic() - started, 1)}
        fb = FinBert()
        labels = {"positive": 0, "negative": 0, "neutral": 0}
        for i in range(0, len(rows), BATCH):
            chunk = rows[i : i + BATCH]
            out = [to_row(p) for p in fb.score([r["title"] for r in chunk])]
            for o in out:
                labels[o[3]] += 1
            await conn.executemany(
                """
                insert into public.sentiment_scores (news_item_id, model, positive, negative, neutral, label, score)
                values ($1, $2, $3, $4, $5, $6, $7)
                on conflict (news_item_id, model) do nothing
                """,
                [(r["id"], MODEL, *o) for r, o in zip(chunk, out)],
            )
            print(f"  scored {min(i + BATCH, len(rows))}/{len(rows)}", file=sys.stderr)
    finally:
        await conn.close()
    return {"job": "sentiment", "model": MODEL, "scored": len(rows), "labels": labels, "seconds": round(time.monotonic() - started, 1)}


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m jobs.sentiment")
    parser.add_argument("--rescore", action="store_true", help="delete this model's scores and score everything again")
    args = parser.parse_args()
    try:
        print(json.dumps(asyncio.run(run(args.rescore)), indent=2))
    except Exception as exc:  # noqa: BLE001
        print(f"FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
