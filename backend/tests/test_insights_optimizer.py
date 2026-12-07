"""'What to add next' (Phase 4 step 6): the solver on problems with a hand-worked answer, and
suggest() on synthetic series whose ordering is known."""

import math
from datetime import date, timedelta
from decimal import Decimal

import numpy as np
import pytest

from app.services.insights import optimizer as o

CAL = [date(2025, 1, 1) + timedelta(days=i) for i in range(301)]


def prices(rets, start=100.0):
    out, p = [(CAL[0], Decimal(str(start)))], start
    for d, r in zip(CAL[1:], rets):
        p *= math.exp(r)
        out.append((d, Decimal(repr(p))))
    return out


def test_projection_onto_capped_simplex():
    x = o.project_capped_simplex(np.array([0.9, 0.05, -0.3, 0.2]), 0.6, 0.3)
    assert x.sum() == pytest.approx(0.6) and x.min() >= 0 and x.max() <= 0.3 + 1e-12
    feasible = np.array([0.3, 0.2, 0.1])
    np.testing.assert_allclose(o.project_capped_simplex(feasible, 0.6, 0.3), feasible, atol=1e-12)


def test_min_variance_with_nothing_held_is_inverse_variance():
    # Two uncorrelated assets, vols 10% and 20%: weights proportional to 1/var -> 0.8 / 0.2.
    cov = np.diag([0.01, 0.04])
    x = o.min_variance_addition(cov, np.zeros(0), 1.0, 1.0)
    np.testing.assert_allclose(x, [0.8, 0.2], atol=1e-8)
    # With at most half in any one, the low-volatility asset hits the cap.
    np.testing.assert_allclose(o.min_variance_addition(cov, np.zeros(0), 1.0, 0.5), [0.5, 0.5], atol=1e-8)


def test_min_variance_accounts_for_what_is_already_held():
    # Held asset H (vol 20%) is perfectly correlated with A and uncorrelated with B (both 20%).
    # Adding B diversifies, adding A doesn't: all new money goes to B when the cap allows.
    s = 0.2
    cov = np.array([[s * s, s * s, 0], [s * s, s * s, 0], [0, 0, s * s]])
    x = o.min_variance_addition(cov, np.array([0.9]), 0.1, 0.1)
    np.testing.assert_allclose(x, [0.0, 0.1], atol=1e-8)


def cand(symbol, isin):
    return o.Candidate(isin, symbol, symbol, "EQUITY")


def test_suggest_orders_candidates_by_diversification():
    rng = np.random.default_rng(7)
    m = rng.normal(0, 0.012, 300)
    held = o.Series("STOCK", 100_000.0, prices(m))
    same = (cand("SAME", "ISIN_SAME"), o.Series("ISIN_SAME", 0.0, prices(m + rng.normal(0, 0.001, 300))))
    calm = (cand("CALM", "ISIN_CALM"), o.Series("ISIN_CALM", 0.0, prices(rng.normal(0, 0.004, 300))))
    young = (cand("NEW", "ISIN_NEW"), o.Series("ISIN_NEW", 0.0, [(d, Decimal(100)) for d in CAL[-20:]]))

    res = o.suggest([held], [same, calm, young], CAL, add_share=0.2)

    assert res.covered_weight == 1.0 and res.holdings_analysed == 1
    by = {c.candidate.proxy_symbol: c for c in res.candidates}
    assert not by["NEW"].analysed and by["NEW"].after is None  # too little history
    assert by["CALM"].code == "LOWERS_VOLATILITY"
    assert by["CALM"].after.estimated_volatility < res.before.estimated_volatility
    assert by["SAME"].correlation_with_portfolio > 0.9
    assert abs(by["CALM"].correlation_with_portfolio) < 0.2
    # Before = the single holding's own volatility (no forecast given -> historical).
    assert res.before.estimated_volatility == pytest.approx(np.std(m, ddof=1) * math.sqrt(252), rel=1e-6)
    # Mix: capped at half of the new money each, so CALM gets the cap and SAME the rest.
    assert res.mix.weights == pytest.approx({"ISIN_CALM": 0.5, "ISIN_SAME": 0.5}, abs=1e-6)
    assert res.mix.after.estimated_volatility <= by["SAME"].after.estimated_volatility


def test_suggest_without_holdings_history_reports_nothing_to_compare():
    young = o.Series("X", 1000.0, [(d, Decimal(100)) for d in CAL[-10:]])
    c = (cand("A", "IA"), o.Series("IA", 0.0, prices(np.full(300, 0.001))))
    res = o.suggest([young], [c], CAL)
    assert res.before is None and res.mix is None
    assert res.candidates[0].after is None


# --- GET /insights/suggestions against a fake connection --------------------------------------------

from uuid import uuid4  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

import app.api.v1.insights as insights_module  # noqa: E402
from app.core.auth import get_current_user_id  # noqa: E402
from app.core.db import get_db  # noqa: E402
from app.main import app  # noqa: E402
from tests.test_portfolio import TCS, TODAY, row  # noqa: E402

GOLD, BONDS = o.CANDIDATES[10], o.CANDIDATES[13]  # Gold, Government bonds


class SuggestConnection:
    def __init__(self, ledger, cand_ids, prices, closes):
        self.ledger, self.cand_ids, self.prices, self.closes = ledger, cand_ids, prices, closes

    async def fetchrow(self, query, *args):
        assert "from public.model_runs" in query
        return None  # no forecasts yet: historical volatility is used

    async def fetch(self, query, *args):
        if "from public.transactions" in query:
            return self.ledger
        if "from public.securities where isin" in query:
            return [{"id": sid, "isin": isin} for isin, sid in self.cand_ids.items()]
        if "from public.index_prices" in query:
            return sorted(self.closes, key=lambda r: r["price_date"], reverse=True)[: args[2]]
        if "from public.security_prices" in query:
            return [r for r in self.prices if r["security_id"] in set(args[0])]
        if "from public.price_flags" in query:
            return []
        raise AssertionError(query)


def call(conn, url):
    app.dependency_overrides[get_db] = lambda: conn
    app.dependency_overrides[get_current_user_id] = lambda: uuid4()
    try:
        return TestClient(app).get(url)
    finally:
        app.dependency_overrides.clear()


def test_suggestions_endpoint(monkeypatch):
    rng = np.random.default_rng(3)
    days = [TODAY - timedelta(days=300 - i) for i in range(300)]
    closes = [{"price_date": d, "close": Decimal(20000)} for d in days]
    gold_id, bond_id = uuid4(), uuid4()

    def path(sid, rets):
        p, out = 100.0, []
        for d, r in zip(days, np.concatenate([[0.0], rets])):
            p *= math.exp(r)
            out.append({"security_id": sid, "price_date": d, "price": Decimal(repr(p))})
        return out

    prices = (
        path(TCS["security_id"], rng.normal(0, 0.015, 299))
        + path(gold_id, rng.normal(0, 0.008, 299))
        + path(bond_id, rng.normal(0, 0.002, 299))
    )
    conn = SuggestConnection([row(TCS, "BUY", "10", "3800")], {GOLD.isin: gold_id, BONDS.isin: bond_id}, prices, closes)
    monkeypatch.setattr(insights_module, "today_ist", lambda: TODAY)

    resp = call(conn, "/api/v1/insights/suggestions?add_pct=20")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["add_pct"] == "20" and body["add_amount"] == "8200.000000"  # 20% of 10 x 4100
    assert body["holdings_analysed"] == 1 and body["value_covered_pct"] == "100.0000"
    assert body["forecast_model"] is None
    names = [x["category"] for x in body["options"]]
    assert names == ["Government bonds (8-13 yr)", "Gold"]  # lowest volatility after first
    assert all(x["code"] == "LOWERS_VOLATILITY" for x in body["options"])
    assert float(body["options"][0]["estimated_volatility_change_pts"]) < 0
    assert body["options"][0]["proxy_symbol"] == "LTGILTBEES"
    assert [x["headline"] for x in body["options"]] == [True, False]  # bonds: calmest that lowers it
    mix = body["mix"]
    assert sum(float(p["share_of_new_money_pct"]) for p in mix["parts"]) == pytest.approx(100, abs=0.01)
    assert mix["cap_per_category_pct"] == "50.0000"


def test_suggestions_rejects_other_amounts():
    assert call(SuggestConnection([], {}, [], []), "/api/v1/insights/suggestions?add_pct=15").status_code == 422


def _res(sym, own_vol, after_vol, code="LOWERS_VOLATILITY", analysed=True):
    after = o.PortfolioRisk(after_vol, None, None) if after_vol is not None else None
    return o.CandidateResult(cand(sym, f"I_{sym}"), analysed, own_vol, None, after, 0.0, code)


def test_headline_is_the_calmest_category_that_lowers_volatility_not_the_lowest_estimate():
    gold = _res("GOLD", 0.14, 0.300)  # lowest estimate after adding (correlation helps it)...
    bonds = _res("BONDS", 0.04, 0.302)  # ...but bonds are calmer: the step-8 backtest favoured this
    liquid = _res("CALMER", 0.01, 0.40, code="RAISES_VOLATILITY")  # calmest, but would raise it
    young = _res("NEW", None, None, code=None, analysed=False)
    assert o.headline_pick([gold, bonds, liquid, young]) is bonds
    assert o.headline_pick([liquid, young]) is None  # nothing lowers it: no headline


def test_suggest_marks_exactly_one_headline():
    rng = np.random.default_rng(7)
    m = rng.normal(0, 0.012, 300)
    held = o.Series("STOCK", 100_000.0, prices(m))
    calm = (cand("CALM", "ISIN_CALM"), o.Series("ISIN_CALM", 0.0, prices(rng.normal(0, 0.004, 300))))
    other = (cand("OTHER", "ISIN_OTHER"), o.Series("ISIN_OTHER", 0.0, prices(rng.normal(0, 0.01, 300))))
    res = o.suggest([held], [calm, other], CAL)
    assert [c.candidate.proxy_symbol for c in res.candidates if c.headline] == ["CALM"]
