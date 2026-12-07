"""Step 8 backtest: the scoring helpers, and that a replayed suggestion uses only the past."""

import math

import numpy as np
import pytest

from jobs import backtest as bt
from app.services.insights import optimizer as o


def test_outcome_matches_the_health_check_definitions():
    r = np.array([[0.01], [-0.02], [0.03], [-0.01]])
    vol, dd = bt.outcome(r, np.array([1.0]))
    assert vol == pytest.approx(np.std(r[:, 0], ddof=1) * math.sqrt(252))
    assert dd == pytest.approx(1 - math.exp(-0.02))  # the one fall, from the first peak


def test_spearman():
    assert bt.spearman([1, 2, 3, 4], [10, 20, 30, 40]) == pytest.approx(1.0)
    assert bt.spearman([1, 2, 3, 4], [4, 3, 2, 1]) == pytest.approx(-1.0)
    assert bt.spearman([1, 2], [1, 2]) is None and bt.spearman([1, 1, 1], [1, 2, 3]) is None


def test_adjusted_rand():
    assert bt.adjusted_rand([0, 0, 1, 1], [5, 5, 9, 9]) == pytest.approx(1.0)  # same partition, other names
    # Hubert & Arabie's example worked by hand: contingency [[2,1],[0,2]] -> ARI = 1/6
    assert bt.adjusted_rand([0, 0, 0, 1, 1], [0, 0, 1, 1, 1]) == pytest.approx(1 / 6)
    assert bt.adjusted_rand([0, 1, 2, 3], [0, 1, 2, 3]) == 1.0  # all singletons: 1 by convention (why ARI is filtered)


def test_within_between_and_sample_correlation():
    rng = np.random.default_rng(1)
    f = rng.normal(size=(500, 1))
    r = np.hstack([f + 0.1 * rng.normal(size=(500, 2)), rng.normal(size=(500, 2))])
    c = bt.sample_correlation(r)
    np.testing.assert_allclose(c, np.corrcoef(r.T), atol=1e-12)  # no gaps -> plain correlation
    w, b = bt.within_between(c, [0, 0, 1, 2])
    assert w > 0.95 and abs(b) < 0.15
    assert bt.within_between(c, [0, 1, 2, 3])[0] is None  # no pair in the same group


def cand(sym):
    return o.Candidate(f"ISIN_{sym}", sym, sym, "EQUITY")


def make(seed=0, T=300, H=63):
    rng = np.random.default_rng(seed)
    stock = rng.normal(0, 0.02, T + H)
    bond = rng.normal(0, 0.002, T + H)  # calm, uncorrelated
    same = stock + rng.normal(0, 0.002, T + H)  # moves with the stock
    nifty = 0.5 * stock + rng.normal(0, 0.01, T + H)
    r = np.column_stack([stock, bond, same, nifty])
    return r[:T], r[T:], [cand("BOND"), cand("SAME"), cand("NIFTYBEES")]


def test_case_picks_the_diversifier_and_scores_it_against_baselines():
    past, fwd, cands = make()
    c = bt.evaluate_case(past, fwd, np.array([1.0]), cands)
    assert c["chosen"] == "BOND" and c["lowest_own_vol_category"] == "BOND" and not c["headline_missing"]
    assert c["best"]["vol"] < 0 and c["best"]["vol"] < c["nifty50"]["vol"] < c["random_category"]["vol"] + 1
    assert c["predicted_change"] < 0 and c["spearman_engine"] == pytest.approx(1.0)
    assert "mix" in c and c["mix"]["vol"] < 0


def test_no_look_ahead_the_choice_and_prediction_ignore_the_future():
    past, fwd, cands = make(seed=3)
    a = bt.evaluate_case(past, fwd, np.array([1.0]), cands)
    b = bt.evaluate_case(past, fwd[::-1] * -3.0, np.array([1.0]), cands)  # rewrite the future
    assert a["chosen"] == b["chosen"] and a["predicted_change"] == b["predicted_change"]
    assert a["best"]["vol"] != b["best"]["vol"]  # only the scoring changes


def test_summary_disagreement_subset():
    base = {"predicted_change": -1.0, "spearman_engine": 0.5, "spearman_own_vol": 0.2, "headline_missing": False,
            "random_category": {"vol": -1, "dd": 0}, "nifty50": {"vol": -1, "dd": 0}, "mix": {"vol": -1, "dd": 0},
            "chosen": "Bonds", "lowest_own_vol_category": "Bonds", "best": {"vol": -2.0, "dd": 0},
            "lowest_own_vol": {"vol": -2.0, "dd": 0}}
    cases = [
        base | {"lowest_estimate_category": "Gold", "lowest_estimate": {"vol": -1.0, "dd": 0}},
        base | {"lowest_estimate_category": "Bonds", "lowest_estimate": {"vol": -2.0, "dd": 0}},
    ]
    s = bt.summarise(cases)
    assert s["lowest_estimate_vs_calmest"] == {"n": 1, "estimate_better_share": 0.0, "vol_diff_pts_mean": 1.0}
    assert s["chosen"] == {"Bonds": 2} and s["best_beats"]["lowest_estimate"] == 0.5 and s["headline_missing"] == 0


def test_case_leads_with_the_calmest_category_when_the_estimate_prefers_another():
    # GOLD moves against the stock (lowest estimate after adding); BOND is calmer. The page, and so
    # the backtest's "best", leads with BOND; "lowest_estimate" keeps the old pick for comparison.
    rng = np.random.default_rng(5)
    stock = rng.normal(0, 0.02, 363)
    gold = -0.6 * stock + rng.normal(0, 0.005, 363)
    bond = rng.normal(0, 0.006, 363)
    other = rng.normal(0, 0.03, 363)
    r = np.column_stack([stock, gold, bond, other])
    c = bt.evaluate_case(r[:300], r[300:], np.array([1.0]), [cand("GOLD"), cand("BOND"), cand("OTHER")])
    assert c["lowest_estimate_category"] == "GOLD" and c["chosen"] == "BOND"
