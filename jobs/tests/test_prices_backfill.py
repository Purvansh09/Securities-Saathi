"""Phase 4 step 1: the backfill's gap handling and the new parsers. Fixture text is cut from the
real files fetched 2026-12-07. Run from the repo root: python -m pytest jobs/tests"""

from datetime import date
from decimal import Decimal

import pytest

from jobs.prices_backfill import JUMP_LOG, amc_name_in_report, date_windows, flag_series, weekdays
from app.services.securities_sync import merge, sources
from app.services.securities_sync.sources import SourceFormatError

D = date


def _days(*ds):
    return [D(2025, 1, d) for d in ds]


# Trading days in the first half of Jan 2025, with the 8th as an invented holiday.
TRADING = _days(1, 2, 3, 6, 7, 9, 10, 13, 14, 15)


class TestFlagSeries:
    def test_holiday_is_not_a_gap(self):
        pts = [(D(2025, 1, 7), Decimal("100")), (D(2025, 1, 9), Decimal("101"))]
        assert flag_series(pts, TRADING) == []

    def test_short_absence_is_not_flagged(self):
        # no trade on 2, 3, 6 (3 trading days) -- within MAX_GAP
        pts = [(D(2025, 1, 1), Decimal("100")), (D(2025, 1, 7), Decimal("102"))]
        assert flag_series(pts, TRADING, max_gap=5) == []

    def test_long_absence_is_a_gap(self):
        pts = [(D(2025, 1, 1), Decimal("100")), (D(2025, 1, 15), Decimal("103"))]
        (f,) = flag_series(pts, TRADING, max_gap=5)
        assert f.kind == "GAP" and f.price_date == D(2025, 1, 15) and f.prev_date == D(2025, 1, 1)
        assert f.missing_days == 8  # 2,3,6,7,9,10,13,14

    def test_split_is_flagged_as_jump_not_used(self):
        # a 1:2 split: price halves overnight
        pts = [(D(2025, 1, 6), Decimal("2000")), (D(2025, 1, 7), Decimal("1001"))]
        (f,) = flag_series(pts, TRADING)
        assert f.kind == "JUMP" and f.price_date == D(2025, 1, 7)
        assert f.log_return == Decimal("-0.692148")

    def test_ordinary_move_and_threshold(self):
        up = Decimal(str(round(2.718281828 ** (JUMP_LOG - 0.01) * 100, 4)))
        pts = [(D(2025, 1, 6), Decimal("100")), (D(2025, 1, 7), up)]
        assert flag_series(pts, TRADING) == []
        big = Decimal(str(round(2.718281828 ** (JUMP_LOG + 0.01) * 100, 4)))
        assert [f.kind for f in flag_series([(D(2025, 1, 6), Decimal("100")), (D(2025, 1, 7), big)], TRADING)] == ["JUMP"]

    def test_gap_and_jump_together(self):
        pts = [(D(2025, 1, 1), Decimal("100")), (D(2025, 1, 15), Decimal("40"))]
        assert sorted(f.kind for f in flag_series(pts, TRADING)) == ["GAP", "JUMP"]

    def test_unsorted_input_and_zero_prices(self):
        pts = [(D(2025, 1, 7), Decimal("100")), (D(2025, 1, 6), Decimal("0")), (D(2025, 1, 3), Decimal("99"))]
        assert flag_series(pts, TRADING) == []  # zero dropped; 3 -> 7 is two missing days, small move

    def test_single_point_or_empty(self):
        assert flag_series([], TRADING) == []
        assert flag_series([(D(2025, 1, 6), Decimal("1"))], TRADING) == []


def test_weekdays_skip_weekends():
    days = weekdays(D(2025, 1, 3), D(2025, 1, 7))  # Fri..Tue
    assert days == [D(2025, 1, 3), D(2025, 1, 6), D(2025, 1, 7)]


def test_date_windows_cover_range_without_overlap():
    w = date_windows(D(2025, 1, 1), D(2025, 1, 10), 4)
    assert w == [(D(2025, 1, 1), D(2025, 1, 4)), (D(2025, 1, 5), D(2025, 1, 8)), (D(2025, 1, 9), D(2025, 1, 10))]


# --- Parsers ---------------------------------------------------------------------------------

INDEX_CLOSES = """Index Name,Index Date,Open Index Value,High Index Value,Low Index Value,Closing Index Value,Points Change,Change(%),Volume,Turnover (Rs. Cr.),P/E,P/B,Div Yield
Nifty 50,04-12-2026,25677.65,25802.65,25457.15,25698.9,50.4,.2,296632748,28669.54,20.93,3.15,1.33
Nifty Next 50,04-12-2026,73432.4,73514,72765.1,73433.6,22.75,.03,583058121,11942.8,17.8,3.53,1.34
India VIX,04-12-2026,-,-,-,-,-,-,-,-,-,-,-
"""


def test_parse_index_closes_filters_and_skips_blank():
    assert sources.parse_index_closes(INDEX_CLOSES, {"Nifty 50"}) == [
        sources.IndexClose("Nifty 50", D(2026, 12, 4), Decimal("25698.9"))
    ]
    assert len(sources.parse_index_closes(INDEX_CLOSES)) == 2  # the '-' row is skipped


def test_parse_index_closes_fails_loudly_on_new_layout():
    with pytest.raises(SourceFormatError):
        sources.parse_index_closes("Index,Date,Close\nNifty 50,04-12-2026,1\n")


AMFI_HISTORY = """Scheme Code;NAV Name;Plan;Option;ISIN Div Payout/ISIN Growth;ISIN Div Reinvestment;Net Asset Value;Date

Open Ended Schemes ( Equity Scheme - Mid Cap Fund )


Axis Mutual Fund
120505;Axis Midcap Fund - Direct Plan - Growth;Direct Plan;Growth Option;INF846K01EH3;;131.31;02-Jan-2025
120504;Axis Midcap Fund - Direct Plan - IDCW;Direct Plan;IDCW Option;INF846K01EF7;INF846K01EG5;60.65;02-Jan-2025
120505;Axis Midcap Fund - Direct Plan - Growth;Direct Plan;Growth Option;INF846K01EH3;;N.A.;03-Jan-2025
"""


def test_parse_amfi_nav_history():
    prices = sources.parse_amfi_nav_history(AMFI_HISTORY)
    assert [(p.isin, p.price) for p in prices] == [
        ("INF846K01EH3", Decimal("131.31")),
        ("INF846K01EF7", Decimal("60.65")),
        ("INF846K01EG5", Decimal("60.65")),
    ]
    assert all(p.source == "AMFI" and p.price_date == D(2025, 1, 2) for p in prices)
    only = sources.parse_amfi_nav_history(AMFI_HISTORY, {"INF846K01EH3"})
    assert [p.isin for p in only] == ["INF846K01EH3"]


def test_parse_amfi_nav_history_fails_loudly():
    with pytest.raises(SourceFormatError):
        sources.parse_amfi_nav_history("Scheme Code;Name;NAV\n1;x;2\n")


def test_amc_name_in_report():
    assert amc_name_in_report(AMFI_HISTORY) == "Axis Mutual Fund"
    assert amc_name_in_report(AMFI_HISTORY.splitlines()[0]) is None


BHAV = """TradDt,BizDt,Sgmt,Src,FinInstrmTp,FinInstrmId,ISIN,TckrSymb,SctySrs,XpryDt,FininstrmActlXpryDt,StrkPric,OptnTp,FinInstrmNm,OpnPric,HghPric,LwPric,ClsPric,LastPric,PrvsClsgPric,UndrlygPric,SttlmPric,OpnIntrst,ChngInOpnIntrst,TtlTradgVol,TtlTrfVal,TtlNbOfTxsExctd,SsnId,NewBrdLotQty,Rmks,Rsvd1,Rsvd2,Rsvd3,Rsvd4
2024-12-02,2024-12-02,CM,NSE,STK,2969,INE623A01011,SAKHTISUG,EQ,,,,,SAKTHI SUGARS LTD,33.40,33.89,32.74,33.57,33.46,33.5,,33.57,,,158400,15843600.00,90,F1,1,,,,,
"""


def test_bhavcopy_volume_reaches_prices():
    rows = sources.parse_bhavcopy(BHAV, "NSE")
    assert rows[0].volume == 158400
    (p,) = merge.pick_prices(rows, None, None)
    assert p.volume == 158400 and p.price == Decimal("33.57")


def test_nifty500_flag_set_both_ways_only_when_list_fetched():
    def stocks():
        return [
            sources.ParsedSecurity("INE002A01018", "Reliance", "STOCK", "RELIANCE", "NSE"),
            sources.ParsedSecurity("INE144J01027", "20 Microns", "STOCK", "20MICRONS", "NSE"),
        ]

    merged = {s.isin: s for s in merge.merge_securities(stocks(), [], [], None, {"INE002A01018": "Oil"})}
    assert merged["INE002A01018"].metadata["nifty500"] is True
    assert merged["INE144J01027"].metadata["nifty500"] is False
    # sector list unavailable: leave the stored flag alone (no key written)
    merged = merge.merge_securities(stocks(), [], [], None, {})
    assert all("nifty500" not in s.metadata for s in merged)
