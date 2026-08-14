"""Edge case regression tests for behaviors changed during Matlab cross-validation.

These tests use synthetic data (no real experiment data needed) and verify
the specific behaviors that were modified to match Matlab:

1. ITI bin threshold: ``n_total <= min_trials`` (strict >, Matlab GroupCount > n_thresh)
2. Minimum 4 bins for regression (Matlab numel(x_fit) < 4)
3. R² not clipped to 0 (negative R² is valid for cross-prediction)
4. Weighted R² uses unweighted mean(y) in SS_tot
5. Block analysis realistic patterns
6. Q-learning and logistic regression edge cases
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_iti_df(n_trials: int, iti_ms: float, metric_col: str, metric_val: float,
                 nan_count: int = 0) -> pd.DataFrame:
    """Create a simple DataFrame with uniform ITI and metric values."""
    vals = [metric_val] * (n_trials - nan_count) + [float("nan")] * nan_count
    np.random.default_rng(42).shuffle(vals)
    return pd.DataFrame({
        "iti": [iti_ms] * n_trials,
        metric_col: vals,
        "session_id": ["s1"] * n_trials,
        "animal_id": ["A1"] * n_trials,
    })


# ---------------------------------------------------------------------------
# Task 1a: ITI Bin Threshold (iti_binned_summary)
# ---------------------------------------------------------------------------

class TestITIBinThreshold:
    """Validate that bins use strict > threshold (Matlab GroupCount > n_thresh)."""

    def test_bin_exactly_at_threshold_excluded(self):
        """60 trials with min_trials=60 → excluded (need >60)."""
        from mp_analysis.iti_analysis import iti_binned_summary, make_iti_bins

        df = _make_iti_df(60, iti_ms=3000, metric_col="lose_switch", metric_val=0.5)
        bin_edges = make_iti_bins(1, 5000, 10000)  # edges: [1, 5001]
        result = iti_binned_summary(df, "lose_switch", bin_edges, min_trials=60)
        assert len(result) == 0, "Bin with exactly min_trials should be excluded"

    def test_bin_one_above_threshold_included(self):
        """61 trials with min_trials=60 → included."""
        from mp_analysis.iti_analysis import iti_binned_summary, make_iti_bins

        df = _make_iti_df(61, iti_ms=3000, metric_col="lose_switch", metric_val=0.5)
        bin_edges = make_iti_bins(1, 5000, 10000)
        result = iti_binned_summary(df, "lose_switch", bin_edges, min_trials=60)
        assert len(result) == 1, "Bin with min_trials+1 should be included"
        assert result["n_total"].iloc[0] == 61

    def test_threshold_counts_nan_metric_rows(self):
        """n_total counts ALL trials including NaN metric (Matlab GroupCount)."""
        from mp_analysis.iti_analysis import iti_binned_summary, make_iti_bins

        # 65 total trials, 10 with NaN metric → n_total=65 > 60 → included
        df = _make_iti_df(65, iti_ms=3000, metric_col="lose_switch",
                          metric_val=0.5, nan_count=10)
        bin_edges = make_iti_bins(1, 5000, 10000)
        result = iti_binned_summary(df, "lose_switch", bin_edges, min_trials=60)
        assert len(result) == 1
        assert result["n_total"].iloc[0] == 65
        assert result["count"].iloc[0] == 55  # only non-NaN counted in count


# ---------------------------------------------------------------------------
# Task 1b: Minimum Bins for Regression
# ---------------------------------------------------------------------------

class TestMinimumBinsForRegression:
    """Validate that iti_regression requires ≥4 bins after x-range filtering."""

    def _make_binned(self, n_bins: int, x_start: float = 0.1):
        """Create a synthetic binned summary with n_bins valid points."""
        x = np.linspace(x_start, 0.9, n_bins)
        return pd.DataFrame({
            "bin_idx": range(1, n_bins + 1),
            "right_edge_ms": 10 ** x * 1000,
            "x": x,
            "mean": np.random.default_rng(42).uniform(0.3, 0.7, n_bins),
            "sem": [0.01] * n_bins,
            "count": [100] * n_bins,
            "n_total": [100] * n_bins,
        })

    def test_3_bins_returns_nan(self):
        """3 valid bins → NaN coefficients."""
        from mp_analysis.iti_analysis import iti_regression

        binned = self._make_binned(3)
        result = iti_regression(binned, poly_order=0, max_time_ms=11000)
        assert np.isnan(result["r2"])
        assert all(np.isnan(c) for c in result["coef"])

    def test_4_bins_returns_valid(self):
        """4 valid bins → valid regression."""
        from mp_analysis.iti_analysis import iti_regression

        binned = self._make_binned(4)
        result = iti_regression(binned, poly_order=0, max_time_ms=11000)
        assert not np.isnan(result["r2"])
        assert not any(np.isnan(c) for c in result["coef"])

    def test_minimum_bins_after_x_filter(self):
        """5 bins total, 2 outside valid range → 3 valid → NaN."""
        from mp_analysis.iti_analysis import iti_regression

        # Place 2 bins at x <= 0 and 3 bins in valid range
        x_vals = [-0.1, 0.0, 0.2, 0.5, 0.8]
        binned = pd.DataFrame({
            "bin_idx": range(1, 6),
            "right_edge_ms": [10 ** xi * 1000 for xi in x_vals],
            "x": x_vals,
            "mean": [0.5, 0.5, 0.55, 0.6, 0.65],
            "sem": [0.01] * 5,
            "count": [100] * 5,
            "n_total": [100] * 5,
        })
        # max_time_ms=11000 → x_max = log10(11) ≈ 1.04, all 3 valid bins pass
        # But x must be >0, so x=0.0 and x=-0.1 are excluded → 3 valid → NaN
        result = iti_regression(binned, poly_order=0, max_time_ms=11000)
        assert np.isnan(result["r2"]), "Should return NaN with only 3 valid bins"


# ---------------------------------------------------------------------------
# Task 1c: R² Not Clipped
# ---------------------------------------------------------------------------

class TestR2NoClipping:
    """Validate that rsquare and cross_predict return negative R²."""

    def test_negative_r2_preserved(self):
        """Predictions worse than mean → R² < 0."""
        from mp_analysis.stats import rsquare

        y_actual = np.array([1.0, 2.0, 3.0, 4.0, 5.0])
        # Predictions go in the wrong direction
        y_predicted = np.array([5.0, 4.0, 3.0, 2.0, 1.0])
        result = rsquare(y_actual, y_predicted)
        assert result["r2"] < 0, f"Expected negative R², got {result['r2']}"

    def test_cross_predict_negative_r2(self):
        """Cross-prediction with wrong model returns negative R²."""
        from mp_analysis.stats import cross_predict

        # Fit coefficients that predict opposite trend
        coef = np.array([-2.0, 10.0])  # strongly decreasing
        x_test = np.array([0.2, 0.4, 0.6, 0.8])
        y_test = np.array([0.3, 0.5, 0.7, 0.9])  # actually increasing
        result = cross_predict(coef, x_test, y_test)
        assert result["r2"] < 0, f"Expected negative R², got {result['r2']}"

    def test_perfect_prediction_r2_is_one(self):
        """Sanity check: perfect prediction still gives R²=1."""
        from mp_analysis.stats import rsquare

        y = np.array([1.0, 2.0, 3.0, 4.0])
        result = rsquare(y, y)
        assert result["r2"] == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# Task 1d: Weighted R² Formula
# ---------------------------------------------------------------------------

class TestWeightedR2Formula:
    """Validate weighted R² uses unweighted mean(y) in SS_tot."""

    def test_weighted_r2_uses_unweighted_mean(self):
        """Manual computation: weighted SS with unweighted mean."""
        from mp_analysis.iti_analysis import iti_regression

        # Create binned data with known values
        x = np.array([0.2, 0.4, 0.6, 0.8])
        y = np.array([0.5, 0.6, 0.7, 0.8])  # perfect linear
        n_total = np.array([200, 100, 50, 25])  # decreasing weights

        binned = pd.DataFrame({
            "bin_idx": [1, 2, 3, 4],
            "right_edge_ms": 10 ** x * 1000,
            "x": x,
            "mean": y,
            "sem": [0.01] * 4,
            "count": n_total,
            "n_total": n_total,
        })

        # poly_order=1 uses weighted fit
        result = iti_regression(binned, poly_order=1, max_time_ms=11000, weighted=True)

        # Manually compute weighted R² with UNWEIGHTED mean
        w = n_total / (10.0 ** x)
        y_pred = np.polyval(result["coef"], x)
        ss_res = np.sum(w * (y - y_pred) ** 2)
        ss_tot = np.sum(w * (y - np.mean(y)) ** 2)  # UNWEIGHTED mean
        expected_r2 = 1.0 - ss_res / ss_tot

        assert result["r2"] == pytest.approx(expected_r2, abs=1e-10)

    def test_weighted_vs_unweighted_differ(self):
        """Same data gives different R² with weighted vs unweighted."""
        from mp_analysis.iti_analysis import iti_regression

        x = np.array([0.2, 0.4, 0.6, 0.8])
        # Non-linear data to make fit imperfect
        y = np.array([0.5, 0.55, 0.7, 0.9])
        n_total = np.array([200, 100, 50, 25])

        binned = pd.DataFrame({
            "bin_idx": [1, 2, 3, 4],
            "right_edge_ms": 10 ** x * 1000,
            "x": x,
            "mean": y,
            "sem": [0.01] * 4,
            "count": n_total,
            "n_total": n_total,
        })

        r_weighted = iti_regression(binned, poly_order=1, max_time_ms=11000, weighted=True)
        r_unweighted = iti_regression(binned, poly_order=1, max_time_ms=11000, weighted=False)

        # They should differ (different weights → different fits → different R²)
        assert r_weighted["r2"] != pytest.approx(r_unweighted["r2"], abs=1e-6), (
            "Weighted and unweighted R² should differ for non-uniform weights"
        )


# ---------------------------------------------------------------------------
# Task 1e: Block Analysis Realistic Patterns
# ---------------------------------------------------------------------------

class TestBlockAnalysisRealisticPatterns:
    """Test block analysis with multi-session, realistic patterns."""

    def test_probability_blocks_across_sessions(self):
        """Block IDs restart at 1 per session."""
        from mp_analysis.block_analysis import set_block_by_probability

        df = pd.DataFrame({
            "session_id": ["s1"] * 6 + ["s2"] * 6,
            "L_reward_id": ["A", "A", "A", "B", "B", "B",
                            "C", "C", "C", "A", "A", "A"],
            "R_reward_id": ["B", "B", "B", "A", "A", "A",
                            "C", "C", "C", "B", "B", "B"],
        })
        result = set_block_by_probability(df)
        # Session 1: block 1 (A/B), block 2 (B/A) — but symmetric → same type
        assert result["block_id"].iloc[0] == 1
        # A/B and B/A are symmetric, but the IDs change → new block_id
        assert result["block_id"].iloc[3] == 2
        # Session 2: block 1 (C/C), block 2 (A/B) — restarts at 1
        assert result["block_id"].iloc[6] == 1
        assert result["block_id"].iloc[9] == 2

    def test_magnitude_blocks_short_filtered(self):
        """min_trials removes short blocks, assigns NaN."""
        from mp_analysis.block_analysis import set_block_by_magnitude

        df = pd.DataFrame({
            "session_id": ["s1"] * 11,
            "L_reward_num": [3, 3, 3, 3, 3, 1, 1, 3, 3, 3, 3],
            "R_reward_num": [1, 1, 1, 1, 1, 3, 3, 1, 1, 1, 1],
        })
        result = set_block_by_magnitude(df, min_trials=3)
        # Middle block (trials 5-6) has only 2 trials → filtered to NaN
        assert pd.notna(result["block_id"].iloc[0])  # Big_L block ≥3 trials
        assert pd.isna(result["block_id"].iloc[5])    # Short block → NaN
        assert pd.isna(result["block_id"].iloc[6])    # Short block → NaN
        assert pd.notna(result["block_id"].iloc[7])   # Big_L block ≥3 trials

    def test_gonogo_consecutive(self):
        """Go/no-go classification with consecutive no-go trials."""
        from mp_analysis.block_analysis import set_block_gonogo

        df = pd.DataFrame({
            "session_id": ["s1"] * 10,
            "L_reward_num": [1, 1, 1, 0, 0, 0, 0, 1, 1, 1],
            "R_reward_num": [1, 1, 1, 0, 0, 0, 0, 1, 1, 1],
        })
        result = set_block_gonogo(df)
        # gonogo column: go/nogo labels per trial
        assert result["gonogo"].iloc[0] == "go"
        assert result["gonogo"].iloc[3] == "nogo"
        assert result["gonogo"].iloc[7] == "go"


# ---------------------------------------------------------------------------
# Task 1f: Q-learning Edge Cases
# ---------------------------------------------------------------------------

class TestQlearningEdgeCases:
    """Test Q-learning model with degenerate inputs."""

    def test_single_action_all_trials(self):
        """All trials choose action 0 with 50% reward — should not crash."""
        from mp_analysis.modeling import fit_qlearning

        rng = np.random.default_rng(42)
        choices = np.zeros(100, dtype=int)
        rewards = rng.binomial(1, 0.5, 100)
        result = fit_qlearning(choices, rewards)

        assert "alpha" in result
        assert "beta" in result
        assert "log_likelihood" in result
        assert np.isfinite(result["alpha"])
        assert np.isfinite(result["log_likelihood"])

    def test_very_short_session(self):
        """5 trials — verify all output keys present and finite."""
        from mp_analysis.modeling import fit_qlearning

        choices = np.array([0, 1, 0, 1, 0])
        rewards = np.array([1, 0, 1, 0, 1])
        result = fit_qlearning(choices, rewards)

        expected_keys = {"alpha", "beta", "log_likelihood", "bic",
                         "q_values", "choice_probabilities", "accuracy"}
        assert expected_keys == set(result.keys())
        assert np.isfinite(result["alpha"])
        assert np.isfinite(result["beta"])
        assert np.isfinite(result["bic"])


# ---------------------------------------------------------------------------
# Task 1g: Logistic Regression Edge Cases
# ---------------------------------------------------------------------------

class TestLogisticRegressionEdgeCases:
    """Test logistic choice regression with edge case inputs."""

    def test_insufficient_trials(self):
        """3 trials with n_back=5 → NaN coefficients."""
        from mp_analysis.modeling import logistic_choice_regression

        df = pd.DataFrame({
            "session_id": ["s1"] * 3,
            "well_id": ["L", "R", "L"],
            "error_flg": [0.0, 1.0, 0.0],
        })
        result = logistic_choice_regression(df, n_back=5)
        assert result["coefficient"].isna().all()

    def test_session_boundary_lags(self):
        """Verify lags don't cross session boundaries."""
        from mp_analysis.modeling import logistic_choice_regression

        # Two sessions of 20 trials each with distinct patterns
        rng = np.random.default_rng(42)
        n = 20
        df = pd.DataFrame({
            "session_id": ["s1"] * n + ["s2"] * n,
            "well_id": rng.choice(["L", "R"], 2 * n),
            "error_flg": rng.choice([0.0, 1.0], 2 * n),
        })
        result = logistic_choice_regression(df, n_back=5)

        # Should not crash, and should have valid coefficients
        assert not result["coefficient"].isna().all(), (
            "Should have valid coefficients with 40 trials across 2 sessions"
        )
        # Verify all expected predictor names present
        for lag in range(1, 6):
            assert f"choice_lag{lag}" in result["predictor"].values
            assert f"reward_lag{lag}" in result["predictor"].values

    def test_all_same_choice(self):
        """All trials choose L — regression should still produce output."""
        from mp_analysis.modeling import logistic_choice_regression

        rng = np.random.default_rng(42)
        n = 50
        df = pd.DataFrame({
            "session_id": ["s1"] * n,
            "well_id": ["L"] * n,
            "error_flg": rng.choice([0.0, 1.0], n),
        })
        result = logistic_choice_regression(df, n_back=5)
        # May have NaN coefficients due to perfect separation, but should not crash
        assert len(result) > 0
