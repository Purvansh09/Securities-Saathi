"""Step 7: the explanation layer. The number check (rule 16), the advice check (rule 18), the retry,
the fact builder, and POST /insights/explain with a fake Claude and a fake connection."""

import json
from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

import app.api.v1.insights as insights_module
from app.core.auth import get_current_user_id
from app.core.db import get_db
from app.main import app
from app.schemas.insights import (
    Clusters,
    Concentration,
    Finding,
    HealthReport,
    HoldingHealth,
    RiskSummary,
    Weighted,
)
from app.services.insights import explain as ex

# --- Number check -----------------------------------------------------------------------------------


def allowed(*texts):
    return ex.allowed_numbers(" ".join(texts))


def test_numbers_from_the_facts_pass_including_rounding_and_indian_grouping():
    ok = allowed("volatility 33.72%", "change -3.24 points", "Rs 1,25,000", "7 Dec 2026", "Nifty 50")
    text = "Volatility is 33.72% (about 34%, or 33.7%); gold would lower it by 3.24 points. Rs 1,25,000 on 7 Dec 2026, Nifty 50."
    assert ex.unsupported_numbers(text, ok) == []


def test_invented_numbers_are_caught():
    ok = allowed("before 33.72%", "after 30.48%")
    # 3.24 is the difference: true, but computed by the model, so not allowed (rule 16).
    assert ex.unsupported_numbers("It falls from 33.72% to 30.48%, a drop of 3.24 points.", ok) == ["3.24"]
    assert ex.unsupported_numbers("Rs 1.25 lakh", allowed("Rs 1,25,000")) == ["1.25"]
    # A rounding the other way (more precision than given) is not allowed either.
    assert ex.unsupported_numbers("33.724%", ok) == ["33.724"]


def test_advice_phrases():
    assert ex.advice_phrases("You should sell RELIANCE before March.") == ["You should sell"]
    assert ex.advice_phrases("Consider adding gold.") == ["Consider adding"]
    assert ex.advice_phrases("If these were sold now, the tax would be Rs 500.") == []
    assert ex.advice_phrases("Gold would lower volatility; nothing is sold.") == []


def test_formatting():
    assert ex.indian(125000) == "1,25,000" and ex.indian(1234567) == "12,34,567" and ex.indian(999) == "999"
    assert ex.rupees("8200.000000") == "Rs 8,200.00" and ex.rupees("-1234.505") == "-Rs 1,234.51"
    assert ex.rupees("92.4499") == "Rs 92.45" and ex.rupees("0.004") == "Rs 0.00"
    # whole rupees are still allowed in the answer (rounding)
    assert ex.unsupported_numbers("Rs 92 in all", ex.allowed_numbers("Rs 92.45")) == []
    assert ex.pct("33.7213") == "33.72%" and ex.num("0.4567") == "0.46"
    assert ex.day(date(2026, 12, 7)) == "7 Dec 2026"


# --- Retry loop -------------------------------------------------------------------------------------


def fake_ask(*answers):
    calls = []

    async def ask(system, messages):
        calls.append(json.loads(json.dumps(messages)))
        a = answers[len(calls) - 1]
        return None if a is None else ex.Explanation(summary=a[0], points=list(a[1]))

    return ask, calls


FACTS = {"as_of": "7 Dec 2026", "portfolio": {"past_volatility": "33.72%"}, "nifty": {"past_volatility": "13.10%"}}


@pytest.mark.asyncio
async def test_first_answer_ok():
    ask, calls = fake_ask(("Volatility is 33.72%, far above the market's 13.10%.", ["Measured on 7 Dec 2026."]))
    out = await ex.explain("health", FACTS, ask)
    assert out.status == "OK" and out.attempts == 1 and len(calls) == 1
    assert "33.72%" in calls[0][0]["content"]  # the facts are in the prompt


@pytest.mark.asyncio
async def test_bad_number_gets_one_retry_naming_it():
    ask, calls = fake_ask(
        ("About 2.6 times the market's volatility.", []),
        ("Much higher than the market's 13.10%.", ["Yours is 33.72%."]),
    )
    out = await ex.explain("health", FACTS, ask)
    assert out.status == "OK" and out.attempts == 2
    retry = calls[1][-1]["content"]
    assert calls[1][-2]["role"] == "assistant" and "2.6" in retry


@pytest.mark.asyncio
async def test_two_bad_answers_are_rejected_and_nothing_is_returned():
    ask, _ = fake_ask(("2.6 times.", []), ("You should sell some.", []))
    out = await ex.explain("health", FACTS, ask)
    assert out.status == "REJECTED" and out.explanation is None and out.rejected == ["You should sell"]


@pytest.mark.asyncio
async def test_refusal_is_unavailable():
    ask, _ = fake_ask(None)
    assert (await ex.explain("health", FACTS, ask)).status == "UNAVAILABLE"


def test_hash_changes_with_any_figure():
    a = ex.input_hash("health", FACTS)
    assert a == ex.input_hash("health", json.loads(json.dumps(FACTS)))
    assert a != ex.input_hash("health", {**FACTS, "as_of": "8 Dec 2026"})
    assert a != ex.input_hash("tax", FACTS)


# --- Fact builder + endpoint ------------------------------------------------------------------------


def health_report() -> HealthReport:
    risk = RiskSummary(volatility_pct="33.7213", beta="1.2345", max_drawdown_pct="41.0000", drawdown_peak=None, drawdown_trough=None)
    nifty = RiskSummary(volatility_pct="13.1000", beta="1.0000", max_drawdown_pct="12.5000", drawdown_peak=None, drawdown_trough=None)
    return HealthReport(
        as_of=date(2026, 12, 7), period="1y", start_date=date(2025, 12, 5), end_date=date(2026, 12, 4), trading_days=252,
        min_observations=60, value_covered_pct="100.0000", portfolio=risk, benchmark=nifty, benchmark_name="Nifty 50",
        concentration=Concentration(
            holdings_count=2, effective_holdings="1.0700",
            largest_holding=Weighted(key="INE423A01024", name="Adani Enterprises", weight_pct="96.7000"),
            top5_weight_pct="100.0000", largest_sector=Weighted(key="Metals & Mining", weight_pct="96.7000"),
            asset_classes=[Weighted(key="STOCK", weight_pct="96.7000"), Weighted(key="ETF", weight_pct="3.3000")],
        ),
        clusters=Clusters(min_correlation="0.70", shrinkage=None, holdings_analysed=2, groups=[]),
        holdings=[
            HoldingHealth(isin="INE423A01024", symbol="ADANIENT", name="Adani Enterprises", type="STOCK", weight_pct="96.7000",
                          analysed=True, observations=250, excluded_returns=0, volatility_pct="34.1000", beta="1.3000",
                          max_drawdown_pct="42.0000", group=None, forecast_volatility_pct="30.5000"),
            HoldingHealth(isin="INF204KB17I5", symbol="GOLDBEES", name="Gold BeES", type="ETF", weight_pct="3.3000",
                          analysed=False, observations=20, excluded_returns=0, volatility_pct=None, beta=None,
                          max_drawdown_pct=None, group=None, forecast_volatility_pct=None),
        ],
        findings=[Finding(code="SINGLE_HOLDING_CONCENTRATION", isins=["INE423A01024"],
                          numbers={"weight_pct": "96.7000", "limit_pct": "20.0000"})],
        forecast=None,
    )


def test_health_facts_are_rounded_like_the_page_and_name_holdings():
    f = ex.health_facts(health_report())
    assert f["portfolio"] == {"past_volatility": "33.72%", "beta": "1.23", "worst_fall_peak_to_low": "41.00%"}
    assert f["findings"][0]["holdings"] == ["ADANIENT"] and f["findings"][0]["limit"] == "20.00%"
    assert "volatility_forecast" not in f  # None is dropped, not shown as a blank
    assert "past_volatility" not in f["holdings"][1] and "not enough" in f["holdings"][1]["note"]
    assert "INE423A01024" not in json.dumps(f)  # names, not ISINs


class ExplainConnection:
    def __init__(self, cached=None):
        self.cached, self.inserted = cached, []

    async def fetchrow(self, query, *args):
        assert "from public.insight_explanations" in query and "user_id = $1" in query
        return self.cached

    async def fetchval(self, query, *args):
        assert "insert into public.insight_explanations" in query
        self.inserted.append(args)
        return datetime(2026, 12, 7, 12, tzinfo=timezone.utc)


def call(conn, body, ask):
    async def fake_health(**_):
        return health_report()

    app.dependency_overrides[get_db] = lambda: conn
    app.dependency_overrides[get_current_user_id] = lambda: uuid4()
    app.dependency_overrides[insights_module.get_explainer] = lambda: ask
    orig = insights_module.get_health
    insights_module.get_health = fake_health
    try:
        return TestClient(app).post("/api/v1/insights/explain", json=body)
    finally:
        insights_module.get_health = orig
        app.dependency_overrides.clear()


def test_explain_endpoint_calls_claude_and_caches_a_checked_answer():
    ask, calls = fake_ask(("One holding is 96.70% of the portfolio.", ["Past volatility 33.72% vs the Nifty 50's 13.10%."]))
    conn = ExplainConnection()
    resp = call(conn, {"topic": "health"}, ask)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "OK" and not body["cached"] and body["points"] and body["facts"]["as_of"] == "7 Dec 2026"
    assert len(calls) == 1 and len(conn.inserted) == 1
    _, topic, key, model, summary, points, attempts = conn.inserted[0]
    assert topic == "health" and len(key) == 64 and attempts == 1 and points == body["points"]


def test_explain_endpoint_serves_the_cache_without_calling_claude():
    ask, calls = fake_ask()
    hit = {"summary": "Cached.", "points": ["a"], "model": ex.MODEL, "created_at": datetime(2026, 12, 7, tzinfo=timezone.utc), "attempts": 1}
    body = call(ExplainConnection(hit), {"topic": "health"}, ask).json()
    assert body["status"] == "OK" and body["cached"] and body["summary"] == "Cached." and calls == []


def test_rejected_answers_are_not_stored_and_no_key_is_unavailable():
    ask, _ = fake_ask(("2.6 times.", []), ("Still 2.6 times.", []))
    conn = ExplainConnection()
    body = call(conn, {"topic": "health"}, ask).json()
    assert body["status"] == "REJECTED" and body["summary"] is None and conn.inserted == []
    assert call(ExplainConnection(), {"topic": "health"}, None).json()["status"] == "UNAVAILABLE"


def test_explain_rejects_unknown_topics():
    assert call(ExplainConnection(), {"topic": "stock_tips"}, None).status_code == 422


def test_section_numbers_in_fact_labels_are_allowed():
    ok = ex.allowed_numbers(json.dumps({"section_112A_exemption_limit": "Rs 1,25,000"}))
    assert ex.unsupported_numbers("The section 112A exemption of Rs 1,25,000 is unused.", ok) == []


def test_ratios_in_words_are_caught():
    assert ex.ratio_phrases("It swung about twice as much as the Nifty 50.") == ["twice"]
    assert ex.ratio_phrases("Silver is three times as volatile; gold 2.5x.") == ["three times", "2.5x"]
    assert ex.ratio_phrases("Much higher than the market's 14.69%; the first half of the year.") == []


@pytest.mark.asyncio
async def test_a_ratio_in_words_triggers_the_retry():
    ask, calls = fake_ask(("Twice the market's volatility.", []), ("Much higher than the market's 13.10%.", []))
    out = await ex.explain("health", FACTS, ask)
    assert out.status == "OK" and out.attempts == 2 and "ratios you computed: Twice" in calls[1][-1]["content"]


def test_counts_in_words_are_checked_but_one_is_not():
    ok = ex.allowed_numbers(json.dumps({"holdings_count": 6, "total": "Rs 92"}))
    assert ex.unsupported_numbers("Losses in six holdings would lower tax by Rs 92; one holding stands out.", ok) == []
    assert ex.unsupported_numbers("Losses in seven holdings.", ok) == ["7"]
