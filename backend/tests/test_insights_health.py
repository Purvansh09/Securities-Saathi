"""Health check (Phase 4 step 2): every measure checked on synthetic series whose answer is known."""

import math
from datetime import date, timedelta
from decimal import Decimal
from decimal import Decimal as D

import numpy as np
import pytest

from app.services.insights import health as h

START = date(2025, 1, 1)


def cal(n: int) -> list[date]:
    return [START + timedelta(days=i) for i in range(n)]


def prices_from_returns(days: list[date], rets, start=100.0) -> list[tuple[date, Decimal]]:
    out, p = [(days[0], Decimal(str(start)))], start
    for d, r in zip(days[1:], rets):
        p *= math.exp(r)
        out.append((d, Decimal(repr(p))))
    return out


# --- return_matrix --------------------------------------------------------------------------


def test_returns_only_between_consecutive_priced_days():
    days = cal(4)
    series = [[(days[0], Decimal(100)), (days[1], Decimal(110)), (days[3], Decimal(121))]]  # day 2 missing
    r = h.return_matrix(days, series)[:, 0]
    assert r[0] == pytest.approx(math.log(1.1))
    assert np.isnan(r[1]) and np.isnan(r[2])  # no forward fill across the missing day


def test_flagged_day_return_is_dropped():
    days = cal(3)
    series = [[(days[0], Decimal(2000)), (days[1], Decimal(1000)), (days[2], Decimal(1010))]]  # 1:1 bonus on day 1
    r = h.return_matrix(days, series, [{days[1]}])[:, 0]
    assert np.isnan(r[0]) and r[1] == pytest.approx(math.log(1.01))


def test_portfolio_returns_reweight_on_missing_days():
    r = np.array([[0.01, 0.03], [np.nan, 0.02], [np.nan, np.nan]])
    out = h.portfolio_returns(r, np.array([0.5, 0.5]))
    assert out[0] == pytest.approx(0.02)
    assert out[1] == pytest.approx(0.02)  # only the second holding traded: it carries the day
    assert np.isnan(out[2])


# --- risk measures ----------------------------------------------------------------------------


def test_volatility_of_alternating_returns():
    a, n = 0.01, 100
    r = np.array([a if i % 2 == 0 else -a for i in range(n)])
    expected = a * math.sqrt(n / (n - 1)) * math.sqrt(252)  # sample std of +-a, annualised
    assert h.annualised_volatility(r) == pytest.approx(expected)


def test_volatility_needs_enough_observations():
    assert h.annualised_volatility(np.full(h.MIN_OBSERVATIONS - 1, 0.01)) is None


def test_beta_of_leveraged_and_independent_series():
    rng = np.random.default_rng(1)
    m = rng.normal(0, 0.01, 500)
    assert h.beta(2 * m, m) == pytest.approx(2.0)
    assert h.beta(-0.5 * m + 0.001, m) == pytest.approx(-0.5)
    noise = rng.normal(0, 0.01, 500)
    assert abs(h.beta(noise, m)) < 0.15


def test_max_drawdown_known_path():
    # 100 -> 120 -> 90 -> 130: worst fall is 120 -> 90 = 25%
    path = [100, 120, 90, 130]
    r = np.log(np.array(path[1:]) / np.array(path[:-1]))
    r = np.concatenate([r, np.zeros(h.MIN_OBSERVATIONS)])  # pad to the minimum length
    dd = h.max_drawdown(r)
    assert dd.depth == pytest.approx(0.25)
    assert (dd.peak_index, dd.trough_index) == (1, 2)


def test_max_drawdown_rising_series_is_zero():
    assert h.max_drawdown(np.full(80, 0.001)).depth == 0.0


# --- Ledoit-Wolf and clustering ---------------------------------------------------------------


def _ss_textbook(z):
    """Schaefer & Strimmer (2005), written out entry by entry as an independent check."""
    n, p = z.shape
    lam_num = lam_den = 0.0
    r = np.eye(p)
    for i in range(p):
        for j in range(p):
            if i == j:
                continue
            w = z[:, i] * z[:, j]
            r_ij = n / (n - 1) * w.mean()
            lam_num += n / (n - 1) ** 3 * np.sum((w - w.mean()) ** 2)
            lam_den += r_ij**2
            r[i, j] = r_ij
    lam = min(1.0, max(0.0, lam_num / lam_den))
    out = (1 - lam) * r
    np.fill_diagonal(out, 1.0)
    return out, lam


def test_shrinkage_matches_textbook_formula():
    rng = np.random.default_rng(7)
    x = rng.normal(size=(40, 6)) @ rng.normal(size=(6, 6))
    corr, k = h.shrunk_correlation(x)
    z = (x - x.mean(axis=0)) / x.std(axis=0, ddof=1)
    ref, k_ref = _ss_textbook(z)
    assert k == pytest.approx(k_ref)
    assert np.allclose(corr, ref)
    assert 0 < k < 1


def test_fat_tails_do_not_erase_real_correlation():
    # Regression: plain Ledoit-Wolf shrank this to zero (intensity 1.0) on a real 3-holding
    # portfolio with a silver ETF, because the diagonal's fourth-moment noise dominated.
    rng = np.random.default_rng(4)
    f = rng.standard_t(3, 252) * 0.01
    cols = [f + rng.standard_t(3, 252) * 0.008 for _ in range(3)]
    corr, k = h.shrunk_correlation(np.column_stack(cols))
    assert k < 0.2
    assert corr[0, 1] > 0.4


def test_shrinkage_removes_spurious_correlation():
    rng = np.random.default_rng(3)
    r = rng.normal(0, 0.01, (30, 10))  # independent, few observations: sample correlations are noisy
    corr, k = h.shrunk_correlation(r)
    raw = np.corrcoef(r, rowvar=False)
    off = ~np.eye(10, dtype=bool)
    assert k > 0
    assert np.abs(corr[off]).max() < np.abs(raw[off]).max()
    assert np.allclose(np.diag(corr), 1) and np.allclose(corr, corr.T)


def test_clusters_recover_two_factors():
    rng = np.random.default_rng(11)
    f1, f2 = rng.normal(0, 0.01, 250), rng.normal(0, 0.01, 250)
    cols = [f1 + rng.normal(0, 0.002, 250) for _ in range(3)] + [f2 + rng.normal(0, 0.002, 250) for _ in range(2)]
    corr, _ = h.shrunk_correlation(np.column_stack(cols))
    assert h.cluster(corr) == [[0, 1, 2], [3, 4]]


def test_uncorrelated_holdings_stay_separate():
    corr = np.eye(4)
    assert h.cluster(corr) == [[0], [1], [2], [3]]


def test_effective_holdings():
    assert h.effective_holdings([0.1] * 10) == pytest.approx(10)
    assert h.effective_holdings([0.9] + [0.1 / 9] * 9) == pytest.approx(1 / (0.81 + 9 * (0.1 / 9) ** 2))


# --- end to end ---------------------------------------------------------------------------------


def test_analyse_end_to_end():
    rng = np.random.default_rng(5)
    days = cal(253)
    m = rng.normal(0, 0.01, 252)
    nifty = dict(prices_from_returns(days, m, 20000))
    bank = rng.normal(0, 0.01, 252)
    holdings = [
        h.HoldingIn("ETF1", "Nifty ETF A", "ETF", None, Decimal(30000), prices_from_returns(days, m + rng.normal(0, 1e-4, 252))),
        h.HoldingIn("ETF2", "Nifty ETF B", "ETF", None, Decimal(30000), prices_from_returns(days, m + rng.normal(0, 1e-4, 252))),
        h.HoldingIn("BANK1", "Bank one", "STOCK", "Financial Services", Decimal(25000), prices_from_returns(days, bank)),
        h.HoldingIn("BANK2", "Bank two", "STOCK", "Financial Services", Decimal(10000), prices_from_returns(days, bank + rng.normal(0, 1e-3, 252))),
        h.HoldingIn("NEW", "New listing", "STOCK", "Healthcare", Decimal(5000), prices_from_returns(days[-10:], rng.normal(0, 0.01, 9))),
    ]
    res = h.analyse(holdings, days, nifty)

    by_key = {k.key: k for k in res.holdings}
    assert not by_key["NEW"].analysed and by_key["NEW"].group is None  # too little history
    assert res.covered_weight == pytest.approx(0.95)
    assert by_key["ETF1"].beta == pytest.approx(1.0, abs=0.02)
    assert [sorted(g.members) for g in res.groups] == [["ETF1", "ETF2"], ["BANK1", "BANK2"]]
    assert res.largest_sector == ("Financial Services", pytest.approx(0.35))
    assert res.top5_weight == pytest.approx(1.0)
    codes = {f.code for f in res.findings}
    assert {"SINGLE_HOLDING_CONCENTRATION", "SECTOR_CONCENTRATION", "CORRELATED_GROUP", "FEWER_GROUPS_THAN_HOLDINGS"} <= codes
    assert 0 < res.portfolio_volatility < 0.5


def test_analyse_with_no_history():
    res = h.analyse([h.HoldingIn("X", "x", "BOND", None, Decimal(100))], cal(5), {})
    assert res.portfolio_volatility is None and res.groups == [] and res.covered_weight == 0


# --- GET /insights/health against a fake connection ---------------------------------------------

from uuid import uuid4  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

import app.api.v1.insights as insights_module  # noqa: E402
from app.core.auth import get_current_user_id  # noqa: E402
from app.core.db import get_db  # noqa: E402
from app.main import app  # noqa: E402
from tests.test_portfolio import MF, TCS, TODAY, row  # noqa: E402


class RoutingConnection:
    """Answers each query by what it reads: ledger, index closes, prices, flags."""

    def __init__(self, ledger, closes, prices, flags, run=None, forecasts=()):
        self.ledger, self.closes, self.prices, self.flags = ledger, closes, prices, flags
        self.run, self.forecasts = run, list(forecasts)

    async def fetchrow(self, query, *args):
        assert "from public.model_runs" in query
        return self.run

    async def fetch(self, query, *args):
        if "from public.vol_forecasts" in query:
            return self.forecasts
        if "from public.transactions" in query:
            return self.ledger
        if "from public.index_prices" in query:
            return sorted(self.closes, key=lambda r: r["price_date"], reverse=True)[: args[2]]
        if "from public.security_prices" in query:
            return self.prices
        if "from public.price_flags" in query:
            return self.flags
        raise AssertionError(query)


def test_health_endpoint(monkeypatch):
    rng = np.random.default_rng(2)
    days = [TODAY - timedelta(days=300 - i) for i in range(300)]
    m = rng.normal(0, 0.01, 299)
    closes = [{"price_date": d, "close": p} for d, p in prices_from_returns(days, m, 20000)]
    tcs = prices_from_returns(days, 1.5 * m)
    prices = [{"security_id": TCS["security_id"], "price_date": d, "price": p} for d, p in tcs]
    flags = [{"security_id": TCS["security_id"], "price_date": days[-5]}]
    ledger = [row(TCS, "BUY", "10", "3800"), row(MF, "BUY", "100", "50", day=2)]  # MF: no price history

    monkeypatch.setattr(insights_module, "today_ist", lambda: TODAY)
    run_id = uuid4()
    run = {
        "id": run_id, "selected_model": "garch11", "data_to": days[-1], "params": {"horizon_days": 21},
        "metrics": {"models": {"garch11": {"qlike": 0.37, "qlike_vs_trailing_pct": -68.3, "mae_vol_pts": 8.28}}},
    }
    conn = RoutingConnection(ledger, closes, prices, flags, run, [{"security_id": TCS["security_id"], "vol_annual": D("0.25")}])
    app.dependency_overrides[get_db] = lambda: conn
    app.dependency_overrides[get_current_user_id] = lambda: uuid4()
    try:
        resp = TestClient(app).get("/api/v1/insights/health")
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["trading_days"] == 252 and body["end_date"] == days[-1].isoformat()
    tcs_row = next(x for x in body["holdings"] if x["symbol"] == "TCS")
    assert tcs_row["analysed"] and tcs_row["excluded_returns"] == 1
    assert float(tcs_row["beta"]) == pytest.approx(1.5, abs=1e-3)
    mf_row = next(x for x in body["holdings"] if x["type"] == "MF")
    assert not mf_row["analysed"] and mf_row["volatility_pct"] is None
    # TCS 10 x 4100 = 41000, MF at cost 5000 -> TCS is 89.13% of the value
    assert body["value_covered_pct"] == "89.1304"
    assert body["concentration"]["largest_holding"]["key"] == TCS["isin"]
    assert "SINGLE_HOLDING_CONCENTRATION" in {f["code"] for f in body["findings"]}
    assert body["benchmark"]["beta"] == "1.0000"
    assert tcs_row["forecast_volatility_pct"] == "25.0000" and mf_row["forecast_volatility_pct"] is None
    fc = body["forecast"]
    assert fc["model"] == "garch11" and fc["qlike_vs_trailing_pct"] == "-68.30"
    # only TCS is analysed (the MF has no history), so the portfolio forecast is TCS's own
    assert fc["portfolio_volatility_pct"] == "25.0000"


def test_portfolio_forecast_volatility_formula():
    # two holdings at 20% and 30%, correlation 0.5, weights 60/40:
    # var = .36*.04 + .16*.09 + 2*.6*.4*.5*.2*.3 = .0144 + .0144 + .0144 = .0432 -> 20.78%
    corr = np.array([[1, 0.5], [0.5, 1]])
    vol = h.portfolio_volatility_from(np.array([0.2, 0.3]), corr, np.array([0.6, 0.4]))
    assert vol == pytest.approx(math.sqrt(0.0432))


def test_growth_path_starts_at_100_and_compounds_log_returns():
    import math

    import numpy as np

    from app.services.insights.health import MIN_OBSERVATIONS, growth_path

    r = np.full(MIN_OBSERVATIONS + 1, math.log(1.01))
    r[3] = np.nan  # a missing day counts as no change
    path = growth_path(r)
    assert path is not None and len(path) == len(r) + 1
    assert path[0] == 100.0
    assert path[-1] == pytest.approx(100 * 1.01 ** (len(r) - 1))
    assert growth_path(r[: MIN_OBSERVATIONS - 1]) is None
