"""Volatility forecasting (Phase 4 step 4): target definition, baselines, and no look-ahead."""

import math

import numpy as np
import pytest

from jobs import volatility as v


def test_trailing_rv_known_value():
    r = np.full((30, 1), 0.01)
    out = v.trailing_rv(r, 21, 15)
    assert out[20, 0] == pytest.approx(0.01 * math.sqrt(252))
    assert np.isnan(out[13, 0])  # only 14 returns so far


def test_trailing_rv_skips_missing_returns():
    r = np.full((21, 1), 0.02)
    r[::3] = np.nan  # 7 missing: 14 valid < 15
    assert np.isnan(v.trailing_rv(r, 21, 15)[20, 0])
    assert v.trailing_rv(r, 21, 10)[20, 0] == pytest.approx(0.02 * math.sqrt(252))


def test_forward_target_starts_after_origin():
    r = np.zeros((60, 1))
    r[11:32] = 0.01  # rows 11..31: exactly the window after origin 10
    target = v.forward_rv(r, 21, 15)
    assert target[10, 0] == pytest.approx(0.01 * math.sqrt(252))
    assert target[9, 0] < target[10, 0]  # origin 9's window includes a zero day (row 10)
    assert np.isnan(target[60 - 21, 0])  # window runs past the data


def test_ewma_recursion():
    r = np.array([[0.01]] * 21 + [[0.05]])
    out = v.ewma_vol(r, lam=0.94, warmup=21)
    var = 0.94 * 0.01**2 + 0.06 * 0.05**2
    assert out[21, 0] == pytest.approx(math.sqrt(252 * var))
    assert np.isnan(out[19, 0])


def test_qlike_is_zero_for_perfect_and_penalises_under_prediction():
    a = np.array([0.2])
    assert v.qlike(a, a)[0] == pytest.approx(0)
    assert v.qlike(a, np.array([0.1]))[0] > v.qlike(a, np.array([0.4]))[0]


def test_lgbm_training_rows_end_before_target_known():
    rows = v.training_rows(100)
    assert rows[-1] + v.HORIZON == 100  # last target window ends exactly at the retrain date
    assert len(v.training_rows(10)) == 0


def _garch_path(n, omega=0.02, alpha=0.08, beta=0.9, seed=0):
    rng = np.random.default_rng(seed)
    var = omega / (1 - alpha - beta)
    out = np.empty(n)
    for t in range(n):
        out[t] = math.sqrt(var) * rng.standard_normal()
        var = omega + alpha * out[t] ** 2 + beta * var
    return out / 100  # simulated in percent, returned as fractions


def test_garch_forecasts_ignore_the_future():
    r = _garch_path(500)
    origins = list(range(300, 470, 5))
    base = v.garch_one(r, origins)
    assert len(base) == len(origins) and all(f > 0 for f in base.values())
    changed = r.copy()
    changed[400:] *= 5  # rewrite everything after origin 395
    after = v.garch_one(changed, origins)
    # Every origin before 400 must be unchanged: parameters come from returns up to the block
    # start, and the variance filter only runs forward. (Block 363..425 also holds the changed
    # rows in its data, which is exactly what this checks.)
    early = [o for o in origins if o < 400]
    assert len(early) == 20
    for o in early:
        assert after[o] == pytest.approx(base[o])


def test_garch_tracks_volatility_regime():
    # unconditional daily vol = sqrt(0.02 / 0.02) = 1% -> about 15.9% a year
    r = _garch_path(1500, seed=3)
    fc = v.garch_one(r, list(range(1000, 1470, 21)))
    assert 0.08 < np.median(list(fc.values())) < 0.30


def test_score_common_set_and_relative_metrics():
    target = np.array([[0.2, 0.3]] * 3)
    fc = {"trailing21": {0: np.array([0.1, 0.3]), 1: np.array([0.2, 0.3])}, "good": {0: np.array([0.2, 0.3]), 1: np.array([0.2, np.nan])}}
    s = v.score(fc, target, [0, 1], np.array(["STOCK", "ETF"]))
    assert s["n"] == 3  # (1, ETF) dropped: 'good' has no forecast there
    assert s["models"]["good"]["qlike"] == pytest.approx(0)
    assert s["models"]["good"]["mae_vs_trailing_pct"] == -100.0


# --- sentiment features (step 5 ablation) --------------------------------------------------------

from datetime import date as _date, datetime as _dt, timedelta as _td, timezone as _tz  # noqa: E402

from jobs.volatility import headline_row, sentiment_tensor  # noqa: E402

_IST = _tz(_td(hours=5, minutes=30))
_CAL = [_date(2026, 11, 2) + _td(days=i) for i in range(5)]  # Mon..Fri; row t ends at _CAL[t+1]


def test_headline_known_only_from_the_next_close():
    # Tuesday 10:00 IST -> known at Tuesday's close -> row 0 (Mon->Tue)
    assert headline_row(_dt(2026, 11, 3, 10, 0, tzinfo=_IST), _CAL) == 0
    # Tuesday 16:00 IST (after the close) -> Wednesday's close -> row 1
    assert headline_row(_dt(2026, 11, 3, 16, 0, tzinfo=_IST), _CAL) == 1
    # UTC input: Tuesday 09:00 UTC = 14:30 IST, still before the close
    assert headline_row(_dt(2026, 11, 3, 9, 0, tzinfo=_tz.utc), _CAL) == 0
    # Monday morning: Monday's close is calendar[0], which ends no return row
    assert headline_row(_dt(2026, 11, 2, 9, 0, tzinfo=_IST), _CAL) is None
    # Friday evening: the next close is beyond the calendar
    assert headline_row(_dt(2026, 11, 6, 18, 0, tzinfo=_IST), _CAL) is None


def test_sentiment_tensor_rolling_window_and_no_news_is_nan():
    items = [
        ("a", _dt(2026, 11, 3, 10, 0, tzinfo=_IST), 0.8),   # row 0
        ("a", _dt(2026, 11, 4, 10, 0, tzinfo=_IST), -0.2),  # row 1
        ("zzz", _dt(2026, 11, 4, 10, 0, tzinfo=_IST), 1.0),  # unknown security: ignored
    ]
    x = sentiment_tensor(_CAL, ["a", "b"], items, window=2)
    assert x.shape == (4, 2, 2)
    np.testing.assert_allclose(x[:, 0, 0], np.log1p([1, 2, 1, 0]))
    np.testing.assert_allclose(x[:3, 0, 1], [0.8, 0.3, -0.2])
    assert np.isnan(x[3, 0, 1]) and np.isnan(x[:, 1, 1]).all()  # no news -> NaN, never 0
