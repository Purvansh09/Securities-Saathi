"""Tax timing (Phase 4 step 3). Every expected figure is worked out by hand from the FY 2026-27 rules
(rules.py, from 23 Jul 2024): equity STCG 20%, equity LTCG 12.5% above Rs 1.25 lakh a year, 4% cess."""

from datetime import date, datetime, time
from decimal import Decimal as D
from uuid import uuid4

from app.services.fifo import IST, LedgerEntry, match_fifo
from app.services.insights.tax_timing import advise, long_term_from
from app.services.tax.engine import classify_security
from app.services.tax.report import taxed_lots
from app.services.valuation import Position, PriceQuote, SecurityRef

AS_OF = date(2026, 12, 7)  # FY 2026-27, ends 31 Mar 2027


def sec(name="X", type_="STOCK", meta=None):
    return SecurityRef(uuid4(), f"INE{abs(hash(name)) % 10**6:06d}01X", name, name, type_, None, meta or {}, "NSE")


def at(d: date) -> datetime:
    return datetime.combine(d, time(10, 0), tzinfo=IST)


def pos(security, trades, price):
    entries = [LedgerEntry(uuid4(), t, D(q), D(p), D(0), at(d)) for t, q, p, d in trades]
    quote = None if price is None else PriceQuote(D(price), AS_OF, False)
    return Position(security, match_fifo(entries), quote)


def run(*positions):
    positions = list(positions)
    return advise(positions, taxed_lots(positions), AS_OF)


def test_short_term_gain_worth_waiting_for():
    # 10 @ 1000 on 1 Jun 2026, now 1500: gain 5000, short term.
    res = run(pos(sec("A"), [("BUY", 10, 1000, date(2026, 6, 1))], 1500))
    (lot,) = res.lots
    assert lot.gain == D(5000) and lot.now.term == "SHORT"
    assert lot.now_cost.tax == D("1040")  # 5000 x 20% = 1000, + 4% cess
    # "more than 12 months": 1 Jun 2027 is exactly 12 months, so long term from 2 Jun 2027
    assert lot.long_term_on == date(2027, 6, 2) and lot.days_to_long_term == 177
    assert lot.later.term == "LONG" and lot.later_cost.fy == "2027-28"
    assert lot.later_cost.tax == 0  # inside next year's Rs 1.25 lakh exemption
    assert lot.saving_by_waiting == D("1040") and lot.code == "WAIT_FOR_LONG_TERM"


def test_long_term_gain_above_exemption_and_harvest_totals():
    # 100 @ 100 in Jan 2024, now 2000: long-term gain 190000.
    res = run(pos(sec("B"), [("BUY", 100, 100, date(2024, 1, 10))], 2000))
    (lot,) = res.lots
    assert lot.code == "LONG_TERM_GAIN" and lot.days_to_long_term == 0 and lot.later is None
    assert lot.now_cost.tax == D("8450")  # (190000 - 125000) x 12.5% = 8125, + 4% = 8450
    assert res.gain_harvest_total == D(190000) and res.gain_harvest_tax == D("8450")
    assert res.exemption_limit == D(125000) and res.exemption_used == 0


def test_exemption_already_partly_used_this_year():
    # Sold this FY: 10 @ 100 bought Jan 2025, sold May 2026 @ 10100 -> long-term gain 100000.
    sold = pos(sec("S"), [("BUY", 10, 100, date(2025, 1, 1)), ("SELL", 10, 10100, date(2026, 5, 1))], 10100)
    held = pos(sec("H"), [("BUY", 10, 100, date(2025, 1, 1))], 4100)  # long-term gain 40000
    res = run(sold, held)
    assert res.exemption_used == D(100000)
    (lot,) = res.lots
    # only 25000 of exemption left: (40000 - 25000) x 12.5% = 1875, + 4% = 1950
    assert lot.now_cost.tax == D("1950")


def test_loss_harvest_against_gains_already_realised():
    # Realised this FY: short-term gain 10000 (tax 2080 with cess).
    sold = pos(sec("S"), [("BUY", 10, 100, date(2026, 5, 1)), ("SELL", 10, 1100, date(2026, 6, 1))], 1100)
    loser = pos(sec("L"), [("BUY", 10, 500, date(2026, 8, 1))], 300)  # short-term loss 2000
    res = run(sold, loser)
    assert res.realised_tax == D("2080")
    (lot,) = res.lots
    assert lot.code == "SHORT_TERM_LOSS"
    assert lot.now_cost.tax == D("-416")  # (10000 - 2000) x 20.8% = 1664; 2080 - 1664
    assert res.loss_harvest_total == D(-2000) and res.loss_harvest_saving == D("416")


def test_loss_without_gains_saves_nothing_this_year():
    res = run(pos(sec("L"), [("BUY", 10, 500, date(2026, 8, 1))], 300))
    assert res.loss_harvest_saving == 0
    assert any("carried forward" in n for n in res.notes)


def test_debt_fund_after_april_2023_is_never_long_term():
    fund = sec("Liquid", "MF", {"category": "Debt Scheme - Liquid Fund"})
    res = run(pos(fund, [("BUY", 100, 1000, date(2024, 1, 1))], 1100))
    (lot,) = res.lots
    assert lot.code == "ALWAYS_SHORT_TERM" and lot.long_term_on is None
    assert lot.now_cost.tax == 0 and lot.now_cost.slab_income == D(10000)


def test_fifo_order_and_harvest_prefix():
    # Lot 1 long term, lot 2 short term: a harvest can only take lot 1's 5 units.
    s = pos(sec("F"), [("BUY", 5, 100, date(2024, 3, 1)), ("BUY", 3, 150, date(2026, 10, 1))], 200)
    res = run(s)
    first, second = res.lots
    assert (first.position_in_fifo, first.units_before) == (1, 0)
    assert (second.position_in_fifo, second.units_before) == (2, 5)
    (h,) = res.gain_harvest
    assert h.units == 5 and h.gain == D(500) and h.lots == 1


def test_unpriced_holding_is_listed_not_guessed():
    res = run(pos(sec("U"), [("BUY", 1, 100, date(2026, 1, 1))], None))
    assert res.lots == [] and len(res.unpriced) == 1


def test_long_term_from_uses_the_rules_holding_period():
    equity = classify_security("STOCK", "x", {}, "NSE")
    assert long_term_from(equity, date(2026, 3, 31), AS_OF) == date(2027, 4, 1)
    gold = classify_security("ETF", "Gold", {"underlying_class": "COMMODITY"}, "NSE")
    assert long_term_from(gold, date(2026, 3, 31), AS_OF) == date(2027, 4, 1)  # listed: 12 months
    assert long_term_from(equity, date(2020, 1, 1), AS_OF) == AS_OF


def test_fy_end_countdown():
    res = run()
    assert res.fy == "2026-27" and res.fy_end == date(2027, 3, 31) and res.days_to_fy_end == 114


def test_slab_now_flat_later_has_no_single_saving_figure():
    # Gold ETF, short term: slab income now; long term later at 12.5%. Not comparable as one number.
    gold = sec("Gold", "ETF", {"underlying_class": "COMMODITY"})
    res = run(pos(gold, [("BUY", 10, 100, date(2026, 9, 29))], 200))
    (lot,) = res.lots
    assert lot.now_cost.slab_income == D(1000) and lot.now_cost.tax == 0
    assert lot.later_cost.tax == D("130")  # 1000 x 12.5% = 125, + 4% = 130 (no exemption: not equity)
    assert lot.saving_by_waiting is None and lot.code == "WAIT_FOR_LONG_TERM_SLAB"


def test_tax_timing_endpoint(monkeypatch):
    from fastapi.testclient import TestClient

    import app.api.v1.insights as insights_module
    from app.core.auth import get_current_user_id
    from app.core.db import get_db
    from app.main import app
    from tests.test_portfolio import TCS, FakeConnection, row

    # TCS bought 5 Jan 2026 (row() default), 10 @ 3800 + 20 charges, latest price 4100.
    conn = FakeConnection([row(TCS, "BUY", "10", "3800", "20")])
    monkeypatch.setattr(insights_module, "today_ist", lambda: AS_OF)
    app.dependency_overrides[get_db] = lambda: conn
    app.dependency_overrides[get_current_user_id] = lambda: uuid4()
    try:
        body = TestClient(app).get("/api/v1/insights/tax-timing").json()
    finally:
        app.dependency_overrides.clear()
    (lot,) = body["lots"]
    assert lot["gain"] == "2980.000000"  # 41000 - 38020
    assert lot["term_now"] == "SHORT" and lot["long_term_on"] == "2027-01-06"
    assert lot["tax_if_sold_now"]["tax"] == "619.840000"  # 2980 x 20.8%
    assert lot["saving_by_waiting"] == "619.840000" and lot["code"] == "WAIT_FOR_LONG_TERM"
    assert body["exemption_left"] == "125000.000000" and body["days_to_fy_end"] == 114
