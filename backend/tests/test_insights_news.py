"""GET /insights/news (Phase 4 step 5) against a fake connection: tracked stock with scored news,
tracked stock with none, and a fund that is never tracked."""

from datetime import datetime, timezone
from decimal import Decimal as D
from uuid import uuid4

from fastapi.testclient import TestClient

import app.api.v1.insights as insights_module
from app.core.auth import get_current_user_id
from app.core.db import get_db
from app.main import app
from tests.test_portfolio import INFY, MF, TCS, TODAY, row


class NewsConnection:
    def __init__(self, ledger, tracked, items):
        self.ledger, self.tracked, self.items = ledger, tracked, items

    async def fetchval(self, query, *args):
        assert "from public.news_fetches" in query
        return datetime(2026, 9, 27, 14, 0, tzinfo=timezone.utc)

    async def fetch(self, query, *args):
        if "from public.transactions" in query:
            return self.ledger
        if "from public.news_fetches" in query:
            return [{"security_id": s} for s in self.tracked]
        if "from public.news_items" in query:
            return sorted(self.items, key=lambda r: r["published_at"], reverse=True)
        raise AssertionError(query)


def item(sec, day, label, score, title="x"):
    return {"security_id": sec["security_id"], "title": title, "url": f"https://n.in/{uuid4()}", "source_domain": "n.in",
            "published_at": datetime(2026, 9, day, 6, 0, tzinfo=timezone.utc), "label": label,
            "score": None if score is None else D(score)}


def test_news_endpoint(monkeypatch):
    ledger = [row(TCS, "BUY", "10", "3800"), row(INFY, "BUY", "5", "1500", day=1), row(MF, "BUY", "100", "50", day=2)]
    items = [
        item(TCS, 20, "positive", "0.9", "TCS wins large deal"),
        item(TCS, 22, "negative", "-0.5"),
        item(TCS, 25, None, None),  # fetched, not yet scored: counted, but not in the average
    ]
    conn = NewsConnection(ledger, tracked=[TCS["security_id"], INFY["security_id"]], items=items)
    monkeypatch.setattr(insights_module, "today_ist", lambda: TODAY)
    app.dependency_overrides[get_db] = lambda: conn
    app.dependency_overrides[get_current_user_id] = lambda: uuid4()
    try:
        resp = TestClient(app).get("/api/v1/insights/news?days=30")
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["model"] == "ProsusAI/finbert" and body["window_days"] == 30
    by = {h["name"]: h for h in body["holdings"]}
    assert [h["status"] for h in body["holdings"]] == ["OK", "NO_RECENT_NEWS", "NOT_TRACKED"]

    tcs = by[TCS["name"]]
    assert tcs["headlines_in_window"] == 3 and tcs["scored_in_window"] == 2
    assert tcs["average_score"] == "0.2000"  # (0.9 - 0.5) / 2
    assert (tcs["positive"], tcs["negative"], tcs["neutral"]) == (1, 1, 0)
    assert tcs["latest"][0]["label"] is None and tcs["latest"][-1]["title"] == "TCS wins large deal"

    infy = by[INFY["name"]]
    assert infy["average_score"] is None and infy["latest"] == []  # no news is not a neutral score
    assert by[MF["name"]]["status"] == "NOT_TRACKED"


def test_news_days_is_bounded():
    app.dependency_overrides[get_db] = lambda: NewsConnection([], [], [])
    app.dependency_overrides[get_current_user_id] = lambda: uuid4()
    try:
        assert TestClient(app).get("/api/v1/insights/news?days=400").status_code == 422
    finally:
        app.dependency_overrides.clear()
