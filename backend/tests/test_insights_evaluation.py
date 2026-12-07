"""GET /insights/evaluation (step 8): reads the latest volatility and backtest runs from model_runs.
The backtest fixture is the metrics JSON of a real `python -m jobs.backtest` run (2026-12-07), so the
job's output and the API's reader are tested against the same shape."""

import json
from datetime import date, datetime, timezone
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from app.core.auth import get_current_user_id
from app.core.db import get_db
from app.main import app

BACKTEST = json.loads((Path(__file__).parent / "fixtures" / "backtest_metrics.json").read_text())
PARAMS = {"history_days": 252, "horizon_days": 63, "step_days": 21, "add_share": 0.1,
          "volatility_input": "historical (past step-4 forecasts are not stored)",
          "headline_rule_chosen_on_data_to": "2026-11-26"}
VOL = {
    "n": 32120, "origins": 48, "securities": 711,
    "models": {
        "trailing21": {"qlike": 1.17991, "qlike_median": 0.13344, "mae_vol_pts": 9.0653, "qlike_vs_trailing_pct": 0.0,
                       "mae_vs_trailing_pct": 0.0, "by_type": {"STOCK": {"qlike": 0.39072}, "ETF": {"qlike": 2.81332}}},
        "garch11": {"qlike": 0.37353, "qlike_median": 0.10468, "mae_vol_pts": 8.2832, "qlike_vs_trailing_pct": -68.34,
                    "mae_vs_trailing_pct": -8.63, "by_type": {"STOCK": {"qlike": 0.25439}, "ETF": {"qlike": 0.62018}}},
    },
    "sentiment_ablation": {"skipped": "only 0 origins after the news history starts (2026-11-30)"},
}


def run(job, metrics, params=None, selected=None):
    return {"id": uuid4(), "job": job, "finished_at": datetime(2026, 12, 7, tzinfo=timezone.utc),
            "eval_from": date(2025, 11, 17), "eval_to": date(2026, 11, 26), "params": params or {},
            "metrics": metrics, "selected_model": selected}


class Conn:
    def __init__(self, rows):
        self.rows = rows

    async def fetch(self, query, *args):
        assert "from public.model_runs" in query and "distinct on (job)" in query
        return self.rows


def get(rows):
    app.dependency_overrides[get_db] = lambda: Conn(rows)
    app.dependency_overrides[get_current_user_id] = lambda: uuid4()
    try:
        return TestClient(app).get("/api/v1/insights/evaluation")
    finally:
        app.dependency_overrides.clear()


def test_evaluation_reads_both_runs():
    resp = get([run("volatility", VOL, selected="garch11"), run("backtest", BACKTEST, PARAMS)])
    assert resp.status_code == 200, resp.text
    body = resp.json()
    v = body["volatility"]
    assert [m["model"] for m in v["models"]] == ["garch11", "trailing21"]  # best QLIKE first
    assert v["models"][0]["qlike_vs_trailing_pct"] == "-68.34" and v["sentiment_ablation"]["skipped"]
    b = body["backtest"]
    assert b["cases"] == 600 and b["add_pct"] == "10" and b["horizon_days"] == 63
    assert [s["key"] for s in b["strategies"]] == ["best", "lowest_estimate", "mix", "nifty50", "lowest_own_vol", "random_category"]
    best, estimate = b["strategies"][0], b["strategies"][1]
    assert best["vol_change_pts_mean"] == "-2.48" and estimate["vol_change_pts_mean"] == "-2.39"
    assert b["disagree_n"] == 65 and b["disagree_estimate_better_pct"] == "9.2" and b["disagree_diff_pts"] == "0.82"
    assert b["headline_rule_in_sample"] is True and b["headline_missing"] == 0
    assert b["cluster_min_correlation"] == "0.60"
    assert {c["variant"] for c in b["clustering"]} == {"stocks_and_etfs", "stocks_only"}
    assert [t["threshold"] for t in b["thresholds"]] == ["0.5", "0.6", "0.7"]


def test_evaluation_before_any_run():
    assert get([]).json() == {"volatility": None, "backtest": None}


def test_later_runs_are_not_marked_in_sample():
    r = run("backtest", BACKTEST, PARAMS)
    r["eval_to"] = date(2027, 3, 1)
    assert get([r]).json()["backtest"]["headline_rule_in_sample"] is False
