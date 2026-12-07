"""Cross-check of the API's numpy minimum-variance solver (backend/app/services/insights/
optimizer.py) against scipy's SLSQP on random problems. scipy exists only in the jobs venv (it
comes with scikit-learn), which is why this test lives here and not in backend/tests."""

import numpy as np
import pytest
from scipy.optimize import minimize

import jobs._backend  # noqa: F401  (puts backend/ on sys.path)
from app.services.insights.optimizer import min_variance_addition


@pytest.mark.parametrize("seed", range(8))
def test_numpy_solver_matches_slsqp(seed):
    rng = np.random.default_rng(seed)
    n_held, n_cand = rng.integers(1, 8), 14
    p = n_held + n_cand
    a = rng.normal(size=(p, p + 5))
    vols = rng.uniform(0.02, 0.6, p)
    c = np.corrcoef(a)
    cov = np.outer(vols, vols) * c
    held = rng.dirichlet(np.ones(n_held)) * 0.9
    total, cap = 0.1, 0.05

    ours = min_variance_addition(cov, held, total, cap)

    def f(x):
        w = np.concatenate([held, x])
        return w @ cov @ w

    ref = minimize(
        f, np.full(n_cand, total / n_cand), method="SLSQP", bounds=[(0, cap)] * n_cand,
        constraints=[{"type": "eq", "fun": lambda x: x.sum() - total}], options={"ftol": 1e-15, "maxiter": 1000},
    )
    assert ref.success
    assert ours.sum() == pytest.approx(total) and ours.min() >= -1e-12 and ours.max() <= cap + 1e-12
    # Same optimum value (the minimiser itself needn't be unique when the objective is flat).
    assert f(ours) == pytest.approx(ref.fun, rel=1e-7, abs=1e-12)
    assert f(ours) <= ref.fun + 1e-12
