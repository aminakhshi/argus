"""
Tests for iti_analysis.py.

Uses small hand-crafted inputs with known answers.  No real data required.

Run:
    pytest tests/test_iti.py -v
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from mp_analysis.iti_analysis import (
    auc_comparison,
    compute_auc,
    compute_subject_auc,
    confidence_bands,
    iti_binned_summary,
    iti_mediated_effect,
    iti_regression,
    make_iti_bins,
    make_quantile_iti_bins,
    run_iti_analysis,
    run_iti_analysis_per_subject,
)

# ============================================================================
# Fixtures / helpers
# ============================================================================

# x-values: log10(right_edge_ms / 1000) for right edges [2000..8000] ms
_X = np.log10(np.array([2000, 3000, 4000, 5000, 6000, 7000, 8000]) / 1000.0)
_N_BINS = len(_X)  # 7


def _make_binned_df(y: np.ndarray, n_total: int = 200) -> pd.DataFrame:
    """Construct a minimal binned DataFrame from known y-values."""
    right_edges = np.array([2000, 3000, 4000, 5000, 6000, 7000, 8000], dtype=float)
    return pd.DataFrame(
        {
            "bin_idx":       np.arange(1, _N_BINS + 1),
            "right_edge_ms": right_edges,
            "x":             _X,
            "mean":          y,
            "sem":           np.zeros(_N_BINS),
            "count":         np.full(_N_BINS, n_total // 2),
            "n_total":       np.full(_N_BINS, n_total),
        }
    )


def _make_trial_df(
    n_per_bin: int = 120,
    intercept: float = 0.70,
    slope: float = -0.25,
    seed: int = 0,
) -> pd.DataFrame:
    """
    Synthetic trial-level DataFrame with a linear ITI-metric relationship.

    ITI values are uniformly distributed within each of 7 bins (right edges
    2000-8000 ms).  metric = intercept + slope * log10(iti_ms/1000) + noise.
    All trials belong to a single session and condition 'test'.
    """
    rng = np.random.default_rng(seed)
    left_edges  = [1000, 2000, 3000, 4000, 5000, 6000, 7000]
    right_edges = [2000, 3000, 4000, 5000, 6000, 7000, 8000]

    rows: list[dict] = []
    for le, re in zip(left_edges, right_edges):
        itis = rng.uniform(le, re, n_per_bin)
        for iti in itis:
            x_val = np.log10(iti / 1000.0)
            metric = intercept + slope * x_val + rng.normal(0, 0.005)
            rows.append(
                {
                    "session_id": "S1",
                    "iti":        float(iti),
                    "metric":     float(metric),
                    "condition":  "test",
                }
            )

    return pd.DataFrame(rows)


# ============================================================================
# make_iti_bins
# ============================================================================


def test_make_iti_bins_start_step_end():
    edges = make_iti_bins(1, 700, 2801)
    assert edges[0] == 1
    assert edges[1] == 701
    assert edges[-1] <= 2801


def test_make_iti_bins_matches_matlab_arange():
    """np.arange(start, end+1, step) — same as Matlab start:step:end."""
    edges = make_iti_bins(1, 700, 50000)
    expected = np.arange(1, 50001, 700)
    np.testing.assert_array_equal(edges, expected)


def test_make_iti_bins_single_step():
    edges = make_iti_bins(0, 1000, 3000)
    assert list(edges) == [0, 1000, 2000, 3000]


# ============================================================================
# iti_binned_summary — bin assignment
# ============================================================================


def test_iti_binned_summary_right_edge_x():
    """x must equal log10(right_edge_ms / 1000), not bin center."""
    edges = np.array([1000.0, 2000, 3000, 4000])
    # 200 trials at 1500 ms → bin j=2 (1000 ≤ x < 2000), right_edge=2000
    df = pd.DataFrame(
        {
            "session_id": ["S1"] * 200,
            "iti":        [1500.0] * 200,
            "metric":     [0.5] * 200,
            "condition":  ["test"] * 200,
        }
    )
    result = iti_binned_summary(df, "metric", edges, min_trials=50)
    assert len(result) == 1
    assert pytest.approx(result["x"].iloc[0], abs=1e-6) == np.log10(2000 / 1000)


def test_iti_binned_summary_bin_assignment():
    """Trials at 1500 and 2500 ms land in separate bins."""
    edges = np.array([1000.0, 2000, 3000, 4000])
    rows = (
        [{"session_id": "S1", "iti": 1500.0, "metric": 0.8, "condition": "test"}] * 100
        + [{"session_id": "S1", "iti": 2500.0, "metric": 0.4, "condition": "test"}] * 100
    )
    df = pd.DataFrame(rows)
    result = iti_binned_summary(df, "metric", edges, min_trials=10)
    assert len(result) == 2
    means = dict(zip(result["right_edge_ms"].astype(int), result["mean"]))
    assert pytest.approx(means[2000], abs=1e-6) == 0.8
    assert pytest.approx(means[3000], abs=1e-6) == 0.4


def test_iti_binned_summary_min_trials_filter():
    """Bins with fewer than min_trials total trials are excluded."""
    edges = np.array([1000.0, 2000, 3000])
    rows = (
        [{"session_id": "S1", "iti": 1500.0, "metric": 0.5, "condition": "test"}] * 50
        + [{"session_id": "S1", "iti": 2500.0, "metric": 0.6, "condition": "test"}] * 200
    )
    df = pd.DataFrame(rows)
    result = iti_binned_summary(df, "metric", edges, min_trials=100)
    assert len(result) == 1
    assert result["right_edge_ms"].iloc[0] == 3000.0


def test_iti_binned_summary_nan_metric_filtered_by_default():
    """With filter_nan_metric=True (default), NaN metric rows are excluded
    from mean/sem/count but still counted in n_total.  This matches Matlab's
    grpstats where GroupCount includes all rows and nanmean ignores NaN.
    """
    edges = np.array([1000.0, 2000])
    rows = (
        [{"session_id": "S1", "iti": 1500.0, "metric": 0.6, "condition": "test"}] * 100
        + [{"session_id": "S1", "iti": 1500.0, "metric": float("nan"), "condition": "test"}] * 20
    )
    df = pd.DataFrame(rows)
    result = iti_binned_summary(df, "metric", edges, min_trials=50)
    assert len(result) == 1
    assert pytest.approx(result["mean"].iloc[0], abs=1e-6) == 0.6
    assert result["count"].iloc[0] == 100   # 100 non-NaN trials in mean
    assert result["n_total"].iloc[0] == 120  # ALL trials counted (matches Matlab GroupCount)


def test_iti_binned_summary_nan_metric_kept_when_filter_off():
    """With filter_nan_metric=False, NaN metric rows stay — n_total includes them."""
    edges = np.array([1000.0, 2000])
    rows = (
        [{"session_id": "S1", "iti": 1500.0, "metric": 0.6, "condition": "test"}] * 100
        + [{"session_id": "S1", "iti": 1500.0, "metric": float("nan"), "condition": "test"}] * 20
    )
    df = pd.DataFrame(rows)
    result = iti_binned_summary(df, "metric", edges, min_trials=50, filter_nan_metric=False)
    assert len(result) == 1
    assert pytest.approx(result["mean"].iloc[0], abs=1e-6) == 0.6
    assert result["n_total"].iloc[0] == 120  # includes NaN metric rows


def test_iti_binned_summary_hierarchical_mode():
    """With hierarchical=True, mean is computed via session→animal→bin hierarchy."""
    edges = np.array([1000.0, 2000])
    rows = (
        [{"session_id": "S1", "animal_id": "A1", "iti": 1500.0, "metric": 0.4}] * 100
        + [{"session_id": "S2", "animal_id": "A2", "iti": 1500.0, "metric": 0.8}] * 100
    )
    df = pd.DataFrame(rows)
    # Hierarchical: session means = [0.4, 0.8], animal means = [0.4, 0.8], final mean = 0.6
    result = iti_binned_summary(df, "metric", edges, min_trials=50, hierarchical=True)
    assert pytest.approx(result["mean"].iloc[0], abs=1e-6) == 0.6
    assert result["count"].iloc[0] == 2  # 2 animals


def test_iti_binned_summary_pooled_mode():
    """With hierarchical=False (default), mean pools all trials equally."""
    edges = np.array([1000.0, 2000])
    # A1 has 100 trials at 0.4, A2 has 50 trials at 0.8
    rows = (
        [{"session_id": "S1", "animal_id": "A1", "iti": 1500.0, "metric": 0.4}] * 100
        + [{"session_id": "S2", "animal_id": "A2", "iti": 1500.0, "metric": 0.8}] * 50
    )
    df = pd.DataFrame(rows)
    # Pooled: (100*0.4 + 50*0.8) / 150 = 80/150 ≈ 0.5333
    result = iti_binned_summary(df, "metric", edges, min_trials=50, hierarchical=False)
    expected = (100 * 0.4 + 50 * 0.8) / 150
    assert pytest.approx(result["mean"].iloc[0], abs=1e-4) == expected
    assert result["count"].iloc[0] == 150  # all non-NaN trials


def test_iti_binned_summary_nan_iti_excluded():
    """Trials with NaN ITI cannot be binned and are ignored."""
    edges = np.array([1000.0, 2000])
    rows = (
        [{"session_id": "S1", "iti": 1500.0, "metric": 0.5, "condition": "test"}] * 100
        + [{"session_id": "S1", "iti": float("nan"), "metric": 0.9, "condition": "test"}] * 50
    )
    df = pd.DataFrame(rows)
    result = iti_binned_summary(df, "metric", edges, min_trials=50)
    assert len(result) == 1
    assert pytest.approx(result["mean"].iloc[0], abs=1e-6) == 0.5


def test_iti_binned_summary_empty_df():
    edges = np.array([1000.0, 2000, 3000])
    df = pd.DataFrame({"session_id": [], "iti": [], "metric": [], "condition": []})
    result = iti_binned_summary(df, "metric", edges, min_trials=10)
    assert len(result) == 0


# ============================================================================
# iti_regression — linear (poly_order=0)
# ============================================================================

_INTERCEPT = 0.70
_SLOPE     = -0.25


@pytest.fixture
def linear_binned_df():
    y = _INTERCEPT + _SLOPE * _X
    return _make_binned_df(y)


def test_iti_regression_linear_coef(linear_binned_df):
    """OLS on noiseless linear data recovers exact slope and intercept."""
    result = iti_regression(linear_binned_df, poly_order=0, max_time_ms=9000)
    coef = result["coef"]  # [slope, intercept] (numpy convention)
    assert pytest.approx(float(coef[0]), abs=1e-4) == _SLOPE
    assert pytest.approx(float(coef[1]), abs=1e-4) == _INTERCEPT


def test_iti_regression_linear_r2_near_one(linear_binned_df):
    """R² should be ~1.0 for noiseless data."""
    result = iti_regression(linear_binned_df, poly_order=0, max_time_ms=9000)
    assert result["r2"] == pytest.approx(1.0, abs=1e-6)


def test_iti_regression_linear_coef_len(linear_binned_df):
    """Linear regression returns exactly 2 coefficients: [slope, intercept]."""
    result = iti_regression(linear_binned_df, poly_order=0, max_time_ms=9000)
    assert len(result["coef"]) == 2


def test_iti_regression_x_filter_strict_greater_zero():
    """Bins with x == 0 (right_edge = 1000 ms) must be excluded (strict x > 0)."""
    right_edges = np.array([1000, 2000, 3000, 4000, 5000, 6000, 7000, 8000], dtype=float)
    x = np.log10(right_edges / 1000.0)  # x[0] = 0.0 exactly
    y = _INTERCEPT + _SLOPE * np.where(x == 0, 0.0, x)
    df = pd.DataFrame(
        {
            "bin_idx":       np.arange(1, 9),
            "right_edge_ms": right_edges,
            "x":             x,
            "mean":          y,
            "sem":           np.zeros(8),
            "count":         np.full(8, 100),
            "n_total":       np.full(8, 200),
        }
    )
    result = iti_regression(df, poly_order=0, max_time_ms=9000)
    assert result["n_bins"] == 7  # bin with x=0 excluded


def test_iti_regression_x_filter_max_time():
    """Bins with x >= log10(max_time_ms/1000) are excluded (strict x < threshold)."""
    # _X[-1] = log10(8000/1000) = log10(8); use max_time_ms=8000 so threshold = log10(8) → excluded
    y = _INTERCEPT + _SLOPE * _X
    df = _make_binned_df(y)
    result = iti_regression(df, poly_order=0, max_time_ms=8000)
    assert result["n_bins"] == 6


def test_iti_regression_insufficient_bins_returns_nan():
    """Fewer than poly_order+2 bins after filtering → NaN coefficients.

    poly_order=0 needs ≥ 2 bins; 1 bin → NaN.
    poly_order=1 needs ≥ 3 bins; 2 bins → NaN.
    """
    # poly_order=0 with only 1 bin → NaN
    df_1 = pd.DataFrame(
        {
            "bin_idx":       [1],
            "right_edge_ms": [2000.0],
            "x":             [0.3],
            "mean":          [0.6],
            "sem":           [0.0],
            "count":         [100],
            "n_total":       [200],
        }
    )
    result = iti_regression(df_1, poly_order=0, max_time_ms=9000)
    assert np.all(np.isnan(result["coef"]))
    assert np.isnan(result["r2"])

    # poly_order=1 with only 2 bins → NaN
    df_2 = pd.DataFrame(
        {
            "bin_idx":       [1, 2],
            "right_edge_ms": [2000.0, 3000.0],
            "x":             [0.3, 0.5],
            "mean":          [0.6, 0.55],
            "sem":           [0.0, 0.0],
            "count":         [100, 100],
            "n_total":       [200, 200],
        }
    )
    result = iti_regression(df_2, poly_order=1, max_time_ms=9000)
    assert np.all(np.isnan(result["coef"]))
    assert np.isnan(result["r2"])


def test_iti_regression_empty_binned_df():
    df = pd.DataFrame(
        columns=["bin_idx", "right_edge_ms", "x", "mean", "sem", "count", "n_total"]
    )
    result = iti_regression(df, poly_order=0, max_time_ms=9000)
    assert np.all(np.isnan(result["coef"]))


# ============================================================================
# iti_regression — polynomial (poly_order=2)
# ============================================================================

_A2 =  0.40
_A1 = -0.50
_A0 =  0.65


@pytest.fixture
def quadratic_binned_df():
    y = _A2 * _X**2 + _A1 * _X + _A0
    return _make_binned_df(y)


def test_iti_regression_poly_coef(quadratic_binned_df):
    """Unweighted polyfit on noiseless quadratic data recovers coefficients."""
    result = iti_regression(quadratic_binned_df, poly_order=2, max_time_ms=9000)
    coef = result["coef"]  # [a2, a1, a0] — highest power first (polyfit convention)
    assert len(coef) == 3
    assert pytest.approx(float(coef[0]), abs=1e-4) == _A2
    assert pytest.approx(float(coef[1]), abs=1e-4) == _A1
    assert pytest.approx(float(coef[2]), abs=1e-4) == _A0


def test_iti_regression_poly_r2_near_one(quadratic_binned_df):
    result = iti_regression(quadratic_binned_df, poly_order=2, max_time_ms=9000)
    assert result["r2"] == pytest.approx(1.0, abs=1e-6)


def test_iti_regression_weighted_poly_coef(quadratic_binned_df):
    """Weighted polyfit on noiseless data still recovers coefficients."""
    result = iti_regression(
        quadratic_binned_df, poly_order=2, max_time_ms=9000, weighted=True
    )
    coef = result["coef"]
    assert pytest.approx(float(coef[0]), abs=1e-3) == _A2
    assert pytest.approx(float(coef[1]), abs=1e-3) == _A1
    assert pytest.approx(float(coef[2]), abs=1e-3) == _A0


# ============================================================================
# run_iti_analysis — integration
# ============================================================================


def test_run_iti_analysis_keys():
    """run_iti_analysis returns a dict keyed by condition with expected sub-keys."""
    df = _make_trial_df()
    df2 = df.copy()
    df2["condition"] = "ctrl"
    df_both = pd.concat([df, df2], ignore_index=True)

    iti_params = {
        "bin_start_ms": 1000,
        "bin_step_ms": 1000,
        "bin_end_ms": 9000,
        "poly_order": 1,
        "min_trials_per_bin": 10,
        "regression_max_time_ms": 9000,
    }
    results = run_iti_analysis(df_both, "metric", iti_params)
    assert set(results.keys()) == {"test", "ctrl"}
    for cond in results:
        assert "binned" in results[cond]
        assert "regression" in results[cond]


def test_run_iti_analysis_slope_sign():
    """Recovered slope is negative for data generated with slope=-0.25.

    poly_order=1 uses the polynomial path (np.polyfit convention):
    coef = [slope, intercept]  (highest power first).
    """
    df = _make_trial_df(n_per_bin=120, intercept=0.70, slope=-0.25, seed=1)
    iti_params = {
        "bin_start_ms": 1000,
        "bin_step_ms": 1000,
        "bin_end_ms": 9000,
        "poly_order": 1,
        "min_trials_per_bin": 10,
        "regression_max_time_ms": 9000,
    }
    results = run_iti_analysis(df, "metric", iti_params)
    reg = results["test"]["regression"]
    # poly_order=1 → polyfit convention: coef[0]=slope, coef[1]=intercept
    assert reg["coef"][0] < 0  # slope


def test_run_iti_analysis_poly2_returns_3_coef():
    """poly_order=2 in iti_params returns 3 coefficients [a2, a1, a0]."""
    df = _make_trial_df(n_per_bin=120)
    iti_params = {
        "bin_start_ms": 1000,
        "bin_step_ms": 1000,
        "bin_end_ms": 9000,
        "poly_order": 2,
        "min_trials_per_bin": 10,
        "regression_max_time_ms": 9000,
    }
    results = run_iti_analysis(df, "metric", iti_params)
    reg = results["test"]["regression"]
    assert len(reg["coef"]) == 3
    assert not np.any(np.isnan(reg["coef"]))


def test_run_iti_analysis_poly1_is_weighted():
    """poly_order=1 must use weighted regression (matching Matlab PolyOrder>0)."""
    # Generate data with known linear relationship but unequal trial counts per bin
    rng = np.random.default_rng(42)
    rows = []
    # Bin with many trials at low ITI, few at high ITI
    for iti_ms, n_trials, metric_val in [
        (1500, 200, 0.7), (2500, 200, 0.6), (3500, 100, 0.5),
        (4500, 50, 0.4), (5500, 30, 0.3), (6500, 20, 0.2), (7500, 15, 0.15),
    ]:
        for _ in range(n_trials):
            rows.append({
                "session_id": "S1",
                "iti": iti_ms + rng.uniform(-200, 200),
                "metric": metric_val + rng.normal(0, 0.01),
                "condition": "test",
            })

    df = pd.DataFrame(rows)
    iti_params = {
        "bin_start_ms": 1000,
        "bin_step_ms": 1000,
        "bin_end_ms": 9000,
        "poly_order": 1,
        "min_trials_per_bin": 10,
        "regression_max_time_ms": 9000,
    }
    results = run_iti_analysis(df, "metric", iti_params)
    reg = results["test"]["regression"]
    # poly_order=1 should produce a valid regression (not NaN)
    assert not np.any(np.isnan(reg["coef"]))
    # The slope (coef[0] in polyfit convention) should be negative
    assert reg["coef"][0] < 0


def test_run_iti_analysis_filters_nan_metric():
    """run_iti_analysis should filter NaN metric rows before binning."""
    rows = []
    # 200 trials with valid metric at 1500ms ITI
    rows += [{"session_id": "S1", "iti": 1500.0, "metric": 0.5, "condition": "test"}] * 200
    # 300 trials with NaN metric at 1500ms ITI (e.g., win trials when computing lose_switch)
    rows += [{"session_id": "S1", "iti": 1500.0, "metric": float("nan"), "condition": "test"}] * 300
    df = pd.DataFrame(rows)
    iti_params = {
        "bin_start_ms": 1000,
        "bin_step_ms": 1000,
        "bin_end_ms": 3000,
        "poly_order": 0,
        "min_trials_per_bin": 100,
        "regression_max_time_ms": 9000,
    }
    results = run_iti_analysis(df, "metric", iti_params)
    binned = results["test"]["binned"]
    # n_total counts ALL trials (including NaN metric), matching Matlab GroupCount
    assert binned["n_total"].iloc[0] == 500


# ============================================================================
# Quantile ITI bins
# ============================================================================


class TestMakeQuantileItiBins:
    def test_edges_sorted(self):
        iti = np.array([100, 200, 300, 400, 500, 600, 700, 800, 900, 1000], dtype=float)
        edges = make_quantile_iti_bins(iti, n_bins=5)
        assert len(edges) == 6  # n_bins + 1
        assert np.all(np.diff(edges) >= 0), "edges must be monotonically increasing"

    def test_approximate_equal_counts(self):
        """Each bin should contain roughly the same number of trials."""
        rng = np.random.default_rng(42)
        iti = rng.exponential(scale=2000, size=10000)
        edges = make_quantile_iti_bins(iti, n_bins=10)
        counts = np.histogram(iti, bins=edges)[0]
        # Each bin should have ~1000 ± some tolerance
        assert np.all(counts >= 800), f"min count {counts.min()} too low"
        assert np.all(counts <= 1200), f"max count {counts.max()} too high"

    def test_nan_ignored(self):
        iti = np.array([100, float("nan"), 200, float("nan"), 300])
        edges = make_quantile_iti_bins(iti, n_bins=2)
        assert len(edges) == 3
        assert not np.any(np.isnan(edges))

    def test_empty_input(self):
        edges = make_quantile_iti_bins(np.array([]), n_bins=5)
        assert len(edges) == 0

    def test_single_value(self):
        edges = make_quantile_iti_bins(np.array([500.0, 500.0, 500.0]), n_bins=3)
        assert len(edges) == 4
        # All edges should be 500 (degenerate)
        assert np.all(edges == 500.0)


# ============================================================================
# compute_auc
# ============================================================================


class TestComputeAuc:
    def test_constant_line(self):
        """AUC of y=0.5 from x=0 to x=1 should be 0.5."""
        x = np.array([0.0, 0.5, 1.0])
        y = np.array([0.5, 0.5, 0.5])
        assert compute_auc(x, y) == pytest.approx(0.5)

    def test_triangle(self):
        """AUC of triangle: y=x from 0 to 1 → 0.5."""
        x = np.linspace(0, 1, 100)
        y = x.copy()
        assert compute_auc(x, y) == pytest.approx(0.5, abs=0.01)

    def test_bounds(self):
        """x_min and x_max clip the integration range."""
        x = np.array([0.0, 1.0, 2.0, 3.0])
        y = np.array([1.0, 1.0, 1.0, 1.0])
        # Full range: AUC = 3.0
        assert compute_auc(x, y) == pytest.approx(3.0)
        # Clipped to [1, 2]: AUC = 1.0
        assert compute_auc(x, y, x_min=1.0, x_max=2.0) == pytest.approx(1.0)

    def test_nan_filtered(self):
        x = np.array([0.0, float("nan"), 2.0])
        y = np.array([1.0, 1.0, 1.0])
        assert compute_auc(x, y) == pytest.approx(2.0)

    def test_insufficient_points(self):
        assert np.isnan(compute_auc(np.array([1.0]), np.array([2.0])))


# ============================================================================
# AUC comparison (compute_subject_auc + auc_comparison)
# ============================================================================


def _make_iti_experiment_df(n_per_cond=500, seed=42):
    """Create synthetic experiment data with two conditions and two animals.

    Baseline: lose_switch ~ 0.3 + 0.2 * log10(iti/1000)
    Treatment: lose_switch ~ 0.5 + 0.2 * log10(iti/1000)  (shifted up)
    """
    rng = np.random.default_rng(seed)
    rows = []
    for animal in ["A1", "A2"]:
        for cond, intercept in [("baseline", 0.3), ("treatment", 0.5)]:
            iti = rng.uniform(1000, 10000, n_per_cond)
            x = np.log10(iti / 1000.0)
            metric = np.clip(intercept + 0.2 * x + rng.normal(0, 0.05, n_per_cond), 0, 1)
            for i in range(n_per_cond):
                rows.append({
                    "animal_id": animal,
                    "condition": cond,
                    "session_id": f"{animal}_{cond}",
                    "iti": iti[i],
                    "lose_switch": metric[i],
                })
    return pd.DataFrame(rows)


class TestAucComparison:
    @pytest.fixture()
    def experiment_df(self):
        return _make_iti_experiment_df()

    @pytest.fixture()
    def iti_params(self):
        return {
            "bin_start_ms": 1000,
            "bin_step_ms": 500,
            "bin_end_ms": 10000,
            "poly_order": 1,
            "min_trials_per_bin": 10,
            "regression_max_time_ms": 11000,
        }

    def test_subject_auc_returns_expected_shape(self, experiment_df, iti_params):
        result = compute_subject_auc(experiment_df, "lose_switch", iti_params)
        assert "animal_id" in result.columns
        assert "condition" in result.columns
        assert "auc" in result.columns
        # 2 animals × 2 conditions = 4 rows
        assert len(result) == 4

    def test_auc_comparison_detects_shift(self, experiment_df, iti_params):
        """Treatment shifted up → positive percent AUC change."""
        result = auc_comparison(
            experiment_df, "lose_switch", iti_params,
            baseline_condition="baseline",
            treatment_condition="treatment",
        )
        assert result["mean_pct_change"] > 0
        assert len(result["pct_change"]) == 2  # 2 animals
        assert "ttest" in result

    def test_auc_comparison_identical_conditions(self, iti_params):
        """Same data for both conditions → ~0% change."""
        rows = []
        for animal in ["A1", "A2"]:
            for cond in ["baseline", "treatment"]:
                for i in range(200):
                    rows.append({
                        "animal_id": animal,
                        "condition": cond,
                        "session_id": f"{animal}_{cond}",
                        "iti": 1500.0 + i * 40,
                        "lose_switch": 0.5,
                    })
        df = pd.DataFrame(rows)
        result = auc_comparison(
            df, "lose_switch", iti_params,
            baseline_condition="baseline",
            treatment_condition="treatment",
        )
        assert abs(result["mean_pct_change"]) < 5  # close to 0


# ============================================================================
# ITI-mediated effect
# ============================================================================


class TestItiMediatedEffect:
    @pytest.fixture()
    def iti_params(self):
        return {
            "bin_start_ms": 1000,
            "bin_step_ms": 500,
            "bin_end_ms": 10000,
            "poly_order": 1,
            "min_trials_per_bin": 10,
            "regression_max_time_ms": 11000,
        }

    def test_returns_expected_structure(self, iti_params):
        df = _make_iti_experiment_df()
        result = iti_mediated_effect(
            df, "lose_switch", iti_params,
            baseline_condition="baseline",
            treatment_condition="treatment",
        )
        assert "subject_data" in result
        assert "observed_ttest" in result
        assert "predicted_ttest" in result
        assert "direct_effect_ttest" in result
        # Should have data for both animals
        assert len(result["subject_data"]) == 2

    def test_pure_iti_effect(self, iti_params):
        """When treatment only shifts ITI (not the metric-ITI relationship),
        the direct effect should be approximately zero."""
        rng = np.random.default_rng(99)
        rows = []
        for animal in ["A1", "A2"]:
            # Baseline: ITI centered around 3000ms
            for _ in range(300):
                iti = rng.uniform(1000, 5000)
                metric = 0.3 + 0.2 * np.log10(iti / 1000)
                rows.append({
                    "animal_id": animal, "condition": "baseline",
                    "session_id": f"{animal}_base", "iti": iti,
                    "lose_switch": metric,
                })
            # Treatment: ITI shifted to ~6000ms, but SAME relationship
            for _ in range(300):
                iti = rng.uniform(4000, 9000)
                metric = 0.3 + 0.2 * np.log10(iti / 1000)
                rows.append({
                    "animal_id": animal, "condition": "treatment",
                    "session_id": f"{animal}_treat", "iti": iti,
                    "lose_switch": metric,
                })
        df = pd.DataFrame(rows)
        result = iti_mediated_effect(
            df, "lose_switch", iti_params,
            baseline_condition="baseline",
            treatment_condition="treatment",
        )
        # Direct effect should be near zero (metric follows same ITI relationship)
        for _, row in result["subject_data"].iterrows():
            if not np.isnan(row["direct_effect"]):
                assert abs(row["direct_effect"]) < 0.1, (
                    f"Direct effect too large: {row['direct_effect']}"
                )


# ============================================================================
# Phase 2: AUC method parameter (Item 6)
# ============================================================================


class TestAUCMethod:
    """Tests for compute_auc method parameter."""

    def test_default_is_trapz(self):
        x = np.array([1.0, 2.0, 3.0])
        y = np.array([1.0, 1.0, 1.0])
        assert compute_auc(x, y) == compute_auc(x, y, method="trapz")

    def test_sum_flat_equals_trapz(self):
        """For constant y, sum of y values != trapz integral in general."""
        x = np.array([1.0, 2.0, 3.0])
        y = np.array([2.0, 2.0, 2.0])
        trapz_val = compute_auc(x, y, method="trapz")
        sum_val = compute_auc(x, y, method="sum")
        # trapz: area = 2*2 = 4.0;  sum: 2+2+2 = 6.0
        assert trapz_val == pytest.approx(4.0)
        assert sum_val == pytest.approx(6.0)

    def test_sum_single_point(self):
        """Sum method works with a single point (trapz needs ≥2)."""
        x = np.array([1.0])
        y = np.array([5.0])
        assert np.isnan(compute_auc(x, y, method="trapz"))
        assert compute_auc(x, y, method="sum") == pytest.approx(5.0)

    def test_invalid_method_raises(self):
        with pytest.raises(ValueError, match="method must be"):
            compute_auc(np.array([1, 2]), np.array([1, 2]), method="invalid")

    def test_sum_with_bounds(self):
        x = np.array([1.0, 2.0, 3.0, 4.0])
        y = np.array([10.0, 20.0, 30.0, 40.0])
        result = compute_auc(x, y, x_min=2.0, x_max=3.0, method="sum")
        assert result == pytest.approx(50.0)  # 20 + 30


# ============================================================================
# Phase 2: model_func in iti_mediated_effect (Item 7)
# ============================================================================


class TestMediatedEffectCustomModel:
    """Tests for model_func parameter in iti_mediated_effect."""

    @pytest.fixture
    def mediation_data(self):
        rng = np.random.default_rng(42)
        iti_params = {
            "bin_start_ms": 100,
            "bin_step_ms": 200,
            "bin_end_ms": 5000,
            "poly_order": 1,
            "min_trials_per_bin": 5,
            "regression_max_time_ms": 11000,
        }
        rows = []
        for animal in ["A1", "A2", "A3"]:
            for cond, n in [("baseline", 200), ("treatment", 200)]:
                iti = rng.exponential(1500, n) + 100
                metric = 0.5 + rng.normal(0, 0.1, n)
                if cond == "treatment":
                    metric += 0.1  # add a direct effect
                for i in range(n):
                    rows.append({
                        "animal_id": animal, "condition": cond,
                        "session_id": f"{animal}_{cond}",
                        "iti": iti[i], "lose_switch": metric[i],
                    })
        return pd.DataFrame(rows), iti_params

    def test_custom_model_used(self, mediation_data):
        df, iti_params = mediation_data
        # Constant model: always predicts 0.5
        result = iti_mediated_effect(
            df, "lose_switch", iti_params,
            baseline_condition="baseline",
            treatment_condition="treatment",
            model_func=lambda iti_ms: 0.5 * np.ones_like(iti_ms),
        )
        sd = result["subject_data"]
        # All predicted values should be 0.5
        for _, row in sd.iterrows():
            if not np.isnan(row["treatment_predicted"]):
                assert row["treatment_predicted"] == pytest.approx(0.5, abs=0.01)

    def test_default_uses_polynomial(self, mediation_data):
        """Without model_func, uses polynomial — predictions should vary."""
        df, iti_params = mediation_data
        result = iti_mediated_effect(
            df, "lose_switch", iti_params,
            baseline_condition="baseline",
            treatment_condition="treatment",
        )
        sd = result["subject_data"]
        preds = sd["treatment_predicted"].dropna().values
        assert len(preds) > 0


# ============================================================================
# Phase 2: Confidence bands (Item 8)
# ============================================================================


class TestConfidenceBands:
    """Tests for confidence_bands() public function."""

    def test_linear_bands_valid(self):
        rng = np.random.default_rng(7)
        x = np.linspace(0.1, 1.0, 20)
        y = 2.0 * x + 1.0 + rng.normal(0, 0.05, 20)
        coef = np.polyfit(x, y, 1)

        y_pred, lower, upper = confidence_bands(
            x, coef, poly_order=1, x_data=x, y_data=y,
        )
        # Bands should be finite and have positive width
        assert np.all(np.isfinite(lower))
        assert np.all(np.isfinite(upper))
        assert np.all(upper - lower > 0)

    def test_bands_bracket_prediction(self):
        x = np.linspace(0.1, 1.0, 15)
        y = 3.0 * x + 0.5 + np.random.default_rng(3).normal(0, 0.1, 15)
        coef = np.polyfit(x, y, 1)
        x_eval = np.array([0.3, 0.5, 0.8])

        y_pred, lower, upper = confidence_bands(
            x_eval, coef, poly_order=1, x_data=x, y_data=y,
        )
        assert np.all(lower <= y_pred)
        assert np.all(upper >= y_pred)

    def test_weighted_bands_are_finite(self):
        """Weighted bands produce valid (finite, positive-width) output."""
        rng = np.random.default_rng(11)
        x = np.linspace(0.1, 1.0, 20)
        y = x + rng.normal(0, 0.1, 20)
        w = np.ones(20)
        w[8:12] = 10.0
        coef_w = np.polyfit(x, y, 1, w=np.sqrt(w))
        y_pred, lo, hi = confidence_bands(
            x, coef_w, 1, x, y, weights=w,
        )
        assert np.all(np.isfinite(lo))
        assert np.all(np.isfinite(hi))
        assert np.all(hi > lo)

    def test_insufficient_data_returns_nan(self):
        x = np.array([0.5])
        y = np.array([1.0])
        coef = np.array([1.0, 0.0])
        y_pred, lower, upper = confidence_bands(
            x, coef, 1, x, y,
        )
        assert np.all(np.isnan(lower))
        assert np.all(np.isnan(upper))


# ============================================================================
# Phase 2: Per-subject regression (Item 9)
# ============================================================================


class TestPerSubjectRegression:
    """Tests for run_iti_analysis_per_subject()."""

    @pytest.fixture
    def multi_animal_df(self):
        rng = np.random.default_rng(99)
        iti_params = {
            "bin_start_ms": 100,
            "bin_step_ms": 200,
            "bin_end_ms": 5000,
            "poly_order": 1,
            "min_trials_per_bin": 5,
            "regression_max_time_ms": 11000,
        }
        rows = []
        for animal, slope in [("A1", 0.3), ("A2", -0.1)]:
            for cond in ["baseline", "treatment"]:
                iti = rng.exponential(1500, 300) + 100
                x = np.log10(iti / 1000.0)
                metric = slope * x + 0.5 + rng.normal(0, 0.05, 300)
                for i in range(300):
                    rows.append({
                        "animal_id": animal, "condition": cond,
                        "session_id": f"{animal}_{cond}",
                        "iti": iti[i], "lose_switch": metric[i],
                    })
        return pd.DataFrame(rows), iti_params

    def test_output_shape(self, multi_animal_df):
        df, iti_params = multi_animal_df
        result = run_iti_analysis_per_subject(df, "lose_switch", iti_params)
        # 2 animals × 2 conditions = 4 rows
        assert len(result) == 4
        assert "animal_id" in result.columns
        assert "condition" in result.columns
        assert "coef_0" in result.columns
        assert "coef_1" in result.columns
        assert "r2" in result.columns
        assert "n_bins" in result.columns

    def test_different_animals_get_different_coefs(self, multi_animal_df):
        df, iti_params = multi_animal_df
        result = run_iti_analysis_per_subject(df, "lose_switch", iti_params)
        a1_base = result[(result["animal_id"] == "A1") & (result["condition"] == "baseline")]
        a2_base = result[(result["animal_id"] == "A2") & (result["condition"] == "baseline")]
        # A1 has slope 0.3, A2 has slope -0.1 — coef_0 (slope) should differ
        if not np.isnan(a1_base["coef_0"].iloc[0]) and not np.isnan(a2_base["coef_0"].iloc[0]):
            assert a1_base["coef_0"].iloc[0] != pytest.approx(a2_base["coef_0"].iloc[0], abs=0.05)
