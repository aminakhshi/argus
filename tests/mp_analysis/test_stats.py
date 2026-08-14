"""Tests for mp_analysis.stats module."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from mp_analysis.stats import (
    correlation,
    cross_predict,
    grouped_summary,
    ks_test,
    one_sample_ttest,
    paired_ttest,
    rsquare,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def multi_session_df():
    """Two animals, two conditions, two sessions each.

    animal_id  condition  session_id  metric
    A1         cond_a     s1          0.5, 0.7     → session mean 0.6
    A1         cond_a     s2          0.3, 0.5     → session mean 0.4
    A1         cond_b     s3          0.8, 0.6     → session mean 0.7
    A2         cond_a     s4          0.4, 0.6     → session mean 0.5
    A2         cond_b     s5          0.9, 0.7     → session mean 0.8

    Hierarchical (session→animal→condition) for cond_a:
      A1: mean(0.6, 0.4) = 0.5
      A2: mean(0.5)       = 0.5
      → cond_a mean = 0.5, sem across 2 animals

    For cond_b:
      A1: mean(0.7)       = 0.7
      A2: mean(0.8)       = 0.8
      → cond_b mean = 0.75, sem across 2 animals
    """
    return pd.DataFrame(
        {
            "animal_id": ["A1", "A1", "A1", "A1", "A1", "A1", "A2", "A2", "A2", "A2"],
            "condition": [
                "cond_a", "cond_a", "cond_a", "cond_a",
                "cond_b", "cond_b",
                "cond_a", "cond_a",
                "cond_b", "cond_b",
            ],
            "session_id": [
                "s1", "s1", "s2", "s2",
                "s3", "s3",
                "s4", "s4",
                "s5", "s5",
            ],
            "metric": [0.5, 0.7, 0.3, 0.5, 0.8, 0.6, 0.4, 0.6, 0.9, 0.7],
        }
    )


# ---------------------------------------------------------------------------
# grouped_summary tests
# ---------------------------------------------------------------------------


class TestGroupedSummary:
    def test_no_hierarchy_pools_all_trials(self):
        """Without avg_levels, pools all trials directly."""
        df = pd.DataFrame(
            {
                "condition": ["a", "a", "a", "b", "b"],
                "metric": [1.0, 2.0, 3.0, 4.0, 5.0],
            }
        )
        result = grouped_summary(df, "metric", ["condition"])
        assert len(result) == 2
        row_a = result[result["condition"] == "a"].iloc[0]
        assert row_a["mean"] == pytest.approx(2.0)
        assert row_a["count"] == 3

    def test_session_hierarchy_matches_known(self, multi_session_df):
        """Session→animal→condition averaging produces expected values."""
        result = grouped_summary(
            multi_session_df,
            "metric",
            ["condition"],
            avg_levels=["session_id"],
        )
        row_a = result[result["condition"] == "cond_a"].iloc[0]
        row_b = result[result["condition"] == "cond_b"].iloc[0]

        assert row_a["mean"] == pytest.approx(0.5)
        assert row_a["count"] == 2  # 2 animals
        assert row_b["mean"] == pytest.approx(0.75)
        assert row_b["count"] == 2

    def test_median_stat_func(self):
        """median stat_func returns correct median."""
        df = pd.DataFrame(
            {
                "condition": ["a", "a", "a"],
                "metric": [1.0, 2.0, 10.0],
            }
        )
        result = grouped_summary(df, "metric", ["condition"], stat_func="median")
        assert "median" in result.columns
        assert result.iloc[0]["median"] == pytest.approx(2.0)

    def test_custom_callable(self):
        """Custom callable stat_func works."""
        df = pd.DataFrame(
            {"condition": ["a", "a", "a"], "metric": [1.0, 2.0, 3.0]}
        )
        result = grouped_summary(
            df, "metric", ["condition"], stat_func=lambda x: x.max()
        )
        assert result.iloc[0]["mean"] == pytest.approx(3.0)

    def test_nan_excluded(self):
        """NaN metric values are excluded from computation."""
        df = pd.DataFrame(
            {"condition": ["a", "a", "a"], "metric": [1.0, float("nan"), 3.0]}
        )
        result = grouped_summary(df, "metric", ["condition"])
        assert result.iloc[0]["mean"] == pytest.approx(2.0)
        assert result.iloc[0]["count"] == 2

    def test_single_group_col(self):
        """Works with a single group column."""
        df = pd.DataFrame({"g": ["x", "x", "y"], "metric": [1.0, 2.0, 3.0]})
        result = grouped_summary(df, "metric", ["g"])
        assert len(result) == 2

    def test_empty_avg_levels_same_as_none(self):
        """Empty list avg_levels behaves like None."""
        df = pd.DataFrame({"g": ["a", "a"], "metric": [1.0, 3.0]})
        r1 = grouped_summary(df, "metric", ["g"], avg_levels=None)
        r2 = grouped_summary(df, "metric", ["g"], avg_levels=[])
        assert r1["mean"].values == pytest.approx(r2["mean"].values)

    def test_missing_avg_level_col_ignored(self):
        """avg_levels referencing a missing column are silently ignored."""
        df = pd.DataFrame({"g": ["a", "a"], "metric": [1.0, 3.0]})
        result = grouped_summary(
            df, "metric", ["g"], avg_levels=["nonexistent_col"]
        )
        assert result.iloc[0]["mean"] == pytest.approx(2.0)

    def test_no_group_cols(self):
        """Works with empty group_cols (single grand-mean row)."""
        df = pd.DataFrame({"metric": [1.0, 2.0, 3.0]})
        result = grouped_summary(df, "metric", [])
        assert len(result) == 1
        assert result.iloc[0]["mean"] == pytest.approx(2.0)

    def test_invalid_stat_func_raises(self):
        """Invalid stat_func raises ValueError."""
        df = pd.DataFrame({"g": ["a"], "metric": [1.0]})
        with pytest.raises(ValueError, match="stat_func"):
            grouped_summary(df, "metric", ["g"], stat_func="invalid")


class TestGroupedSummaryBackwardCompat:
    """Verify that grouped_summary with avg_levels=["session_id"]
    produces results matching the existing metrics._hierarchical_means."""

    def test_matches_hierarchical_means(self, multi_session_df):
        from mp_analysis.metrics import _hierarchical_means

        old = _hierarchical_means(multi_session_df, "metric", ["condition"])
        new = grouped_summary(
            multi_session_df,
            "metric",
            ["condition"],
            avg_levels=["session_id"],
        )
        # Sort both by condition for comparison
        old = old.sort_values("condition").reset_index(drop=True)
        new = new.sort_values("condition").reset_index(drop=True)

        np.testing.assert_allclose(old["mean"].values, new["mean"].values)
        np.testing.assert_allclose(old["count"].values, new["count"].values)


# ---------------------------------------------------------------------------
# rsquare tests
# ---------------------------------------------------------------------------


class TestRsquare:
    def test_perfect_fit(self):
        y = np.array([1.0, 2.0, 3.0, 4.0])
        result = rsquare(y, y)
        assert result["r2"] == pytest.approx(1.0)
        assert result["rmse"] == pytest.approx(0.0)

    def test_known_values(self):
        """Hand-computed R² for simple data."""
        y = np.array([1.0, 2.0, 3.0])
        f = np.array([1.1, 2.0, 2.9])
        ss_res = 0.01 + 0.0 + 0.01  # 0.02
        ss_tot = 1.0 + 0.0 + 1.0  # 2.0
        expected_r2 = 1.0 - 0.02 / 2.0  # 0.99
        result = rsquare(y, f)
        assert result["r2"] == pytest.approx(expected_r2)
        assert result["rmse"] == pytest.approx(np.sqrt(0.02 / 3))

    def test_without_constant(self):
        """Uncentered R² uses sum(y²) in denominator."""
        y = np.array([1.0, 2.0, 3.0])
        f = np.array([1.1, 2.0, 2.9])
        ss_res = 0.02
        ss_y2 = 1.0 + 4.0 + 9.0  # 14.0
        expected = 1.0 - ss_res / ss_y2
        result = rsquare(y, f, with_constant=False)
        assert result["r2"] == pytest.approx(expected)

    def test_constant_y(self):
        """When y is constant, ss_tot=0 → R²=NaN."""
        y = np.array([5.0, 5.0, 5.0])
        f = np.array([5.0, 5.0, 5.0])
        result = rsquare(y, f)
        assert math.isnan(result["r2"])

    def test_nan_filtering(self):
        """NaN in either array → row excluded."""
        y = np.array([1.0, float("nan"), 3.0])
        f = np.array([1.0, 2.0, 3.0])
        result = rsquare(y, f)
        assert result["r2"] == pytest.approx(1.0)

    def test_empty_after_nan(self):
        """All NaN → NaN results."""
        y = np.array([float("nan")])
        f = np.array([1.0])
        result = rsquare(y, f)
        assert math.isnan(result["r2"])
        assert math.isnan(result["rmse"])


# ---------------------------------------------------------------------------
# correlation tests
# ---------------------------------------------------------------------------


class TestCorrelation:
    def test_perfect_linear(self):
        """y = 2x + 1 → R²=1, slope=2, intercept=1."""
        df = pd.DataFrame(
            {"x": [1.0, 2.0, 3.0, 4.0, 5.0], "y": [3.0, 5.0, 7.0, 9.0, 11.0]}
        )
        result = correlation(df, "x", "y")
        assert len(result) == 1
        row = result.iloc[0]
        assert row["slope"] == pytest.approx(2.0)
        assert row["intercept"] == pytest.approx(1.0)
        assert row["r2"] == pytest.approx(1.0)
        assert row["n"] == 5

    def test_no_relationship(self):
        """Constant x → polyfit degeneracy, handled gracefully."""
        df = pd.DataFrame(
            {"x": [1.0, 1.0, 1.0, 1.0], "y": [1.0, 2.0, 3.0, 4.0]}
        )
        result = correlation(df, "x", "y")
        # polyfit on constant x is degenerate
        assert result.iloc[0]["n"] == 4

    def test_grouped(self):
        """Separate regressions per group."""
        df = pd.DataFrame(
            {
                "g": ["a", "a", "a", "b", "b", "b"],
                "x": [1.0, 2.0, 3.0, 1.0, 2.0, 3.0],
                "y": [2.0, 4.0, 6.0, 3.0, 3.0, 3.0],
            }
        )
        result = correlation(df, "x", "y", group_col="g")
        assert len(result) == 2
        row_a = result[result["g"] == "a"].iloc[0]
        assert row_a["slope"] == pytest.approx(2.0)
        assert row_a["r2"] == pytest.approx(1.0)

    def test_nan_handling(self):
        """NaN rows excluded from regression."""
        df = pd.DataFrame(
            {"x": [1.0, 2.0, float("nan"), 4.0], "y": [2.0, 4.0, 6.0, 8.0]}
        )
        result = correlation(df, "x", "y")
        assert result.iloc[0]["n"] == 3

    def test_insufficient_data(self):
        """n < 3 → NaN results."""
        df = pd.DataFrame({"x": [1.0, 2.0], "y": [3.0, 4.0]})
        result = correlation(df, "x", "y")
        assert math.isnan(result.iloc[0]["r2"])


# ---------------------------------------------------------------------------
# hypothesis tests
# ---------------------------------------------------------------------------


class TestPairedTtest:
    def test_identical_samples(self):
        """Identical samples → mean_diff=0, t=NaN (zero-variance difference)."""
        x = np.array([1.0, 2.0, 3.0, 4.0])
        result = paired_ttest(x, x)
        # scipy.stats.ttest_rel returns NaN when difference has zero variance
        assert math.isnan(result["t_stat"])
        assert math.isnan(result["p_value"])
        assert result["n"] == 4
        assert result["mean_diff"] == pytest.approx(0.0, abs=1e-10)

    def test_known_difference(self):
        """Constant difference → large t, small p."""
        x = np.array([10.0, 20.0, 30.0, 40.0, 50.0])
        y = np.array([11.0, 21.0, 31.0, 41.0, 51.0])
        result = paired_ttest(x, y)
        assert result["mean_diff"] == pytest.approx(-1.0)
        assert result["p_value"] < 0.01  # constant difference → very significant

    def test_single_pair_returns_nan(self):
        result = paired_ttest(np.array([1.0]), np.array([2.0]))
        assert math.isnan(result["t_stat"])
        assert result["n"] == 1

    def test_nan_filtered(self):
        x = np.array([1.0, float("nan"), 3.0])
        y = np.array([2.0, 3.0, 4.0])
        result = paired_ttest(x, y)
        assert result["n"] == 2


class TestOneSampleTtest:
    def test_centered_at_zero(self):
        """Symmetric around 0 → p~1."""
        x = np.array([-1.0, 1.0, -1.0, 1.0])
        result = one_sample_ttest(x, popmean=0.0)
        assert result["mean"] == pytest.approx(0.0, abs=1e-10)
        assert result["p_value"] == pytest.approx(1.0)

    def test_clearly_different(self):
        x = np.array([10.0, 11.0, 12.0, 10.5, 11.5])
        result = one_sample_ttest(x, popmean=0.0)
        assert result["p_value"] < 0.001


class TestKsTest:
    def test_identical_distributions(self):
        np.random.seed(42)
        x = np.random.normal(0, 1, 1000)
        result = ks_test(x, x)
        assert result["statistic"] == pytest.approx(0.0)
        assert result["p_value"] == pytest.approx(1.0)

    def test_different_distributions(self):
        np.random.seed(42)
        x = np.random.normal(0, 1, 500)
        y = np.random.normal(5, 1, 500)
        result = ks_test(x, y)
        assert result["p_value"] < 0.001

    def test_empty_input(self):
        result = ks_test(np.array([]), np.array([1.0, 2.0]))
        assert math.isnan(result["statistic"])


# ---------------------------------------------------------------------------
# Phase 1: One-sided t-tests
# ---------------------------------------------------------------------------


class TestOneSampleTtestAlternative:
    """Tests for the alternative parameter on one_sample_ttest."""

    def test_default_is_two_sided(self):
        x = np.array([10.0, 11.0, 12.0, 10.5, 11.5])
        r_default = one_sample_ttest(x, popmean=0.0)
        r_explicit = one_sample_ttest(x, popmean=0.0, alternative="two-sided")
        assert r_default["p_value"] == pytest.approx(r_explicit["p_value"])

    def test_greater_halves_p_when_true(self):
        """When mean > popmean, greater gives p ~ half of two-sided."""
        x = np.array([10.0, 11.0, 12.0, 10.5, 11.5])
        r_two = one_sample_ttest(x, popmean=0.0, alternative="two-sided")
        r_gt = one_sample_ttest(x, popmean=0.0, alternative="greater")
        assert r_gt["p_value"] == pytest.approx(r_two["p_value"] / 2.0, rel=1e-10)

    def test_less_gives_large_p_when_mean_above(self):
        """When mean > popmean, less gives p ~ 1 - (two_sided / 2)."""
        x = np.array([10.0, 11.0, 12.0, 10.5, 11.5])
        r_two = one_sample_ttest(x, popmean=0.0, alternative="two-sided")
        r_lt = one_sample_ttest(x, popmean=0.0, alternative="less")
        assert r_lt["p_value"] == pytest.approx(1.0 - r_two["p_value"] / 2.0, rel=1e-10)

    def test_ci_greater_has_negative_inf(self):
        x = np.array([10.0, 11.0, 12.0])
        result = one_sample_ttest(x, popmean=0.0, alternative="greater")
        assert result["ci_95"][0] != float("-inf")  # lower bound is finite
        assert result["ci_95"][1] == float("inf")  # upper bound is +inf

    def test_ci_less_has_positive_inf(self):
        x = np.array([10.0, 11.0, 12.0])
        result = one_sample_ttest(x, popmean=0.0, alternative="less")
        assert result["ci_95"][0] == float("-inf")
        assert result["ci_95"][1] != float("inf")


class TestPairedTtestAlternative:
    """Tests for the alternative parameter on paired_ttest."""

    def test_default_is_two_sided(self):
        x = np.array([10.0, 11.0, 12.0, 13.0, 14.0])
        y = np.array([5.0, 6.0, 7.0, 8.0, 9.0])
        r_default = paired_ttest(x, y)
        r_explicit = paired_ttest(x, y, alternative="two-sided")
        assert r_default["p_value"] == pytest.approx(r_explicit["p_value"])

    def test_greater_halves_p_when_x_gt_y(self):
        x = np.array([10.0, 11.0, 12.0, 13.0, 14.0])
        y = np.array([5.0, 6.0, 7.0, 8.0, 9.0])
        r_two = paired_ttest(x, y, alternative="two-sided")
        r_gt = paired_ttest(x, y, alternative="greater")
        assert r_gt["p_value"] == pytest.approx(r_two["p_value"] / 2.0, rel=1e-10)

    def test_ci_greater(self):
        x = np.array([10.0, 11.0, 12.0])
        y = np.array([1.0, 2.0, 3.0])
        result = paired_ttest(x, y, alternative="greater")
        assert result["ci_95"][1] == float("inf")


# ---------------------------------------------------------------------------
# Phase 1: SEM and MeanCI stat types
# ---------------------------------------------------------------------------


class TestGroupedSummarySem:
    """Tests for stat_func='sem' in grouped_summary."""

    def test_sem_returns_sem_column(self):
        df = pd.DataFrame({
            "condition": ["A"] * 4 + ["B"] * 4,
            "val": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0],
        })
        result = grouped_summary(df, "val", ["condition"], stat_func="sem")
        assert "sem" in result.columns
        # SEM of [1,2,3,4] = std(ddof=1)/sqrt(4) = 1.2909.../2 = 0.6454...
        expected_sem_a = pd.Series([1.0, 2.0, 3.0, 4.0]).sem()
        assert result.loc[result["condition"] == "A", "sem"].iloc[0] == pytest.approx(
            expected_sem_a, abs=1e-10
        )

    def test_sem_count_correct(self):
        df = pd.DataFrame({
            "condition": ["A"] * 3,
            "val": [1.0, 2.0, 3.0],
        })
        result = grouped_summary(df, "val", ["condition"], stat_func="sem")
        assert result["count"].iloc[0] == 3


class TestGroupedSummaryMeanci:
    """Tests for stat_func='meanci' in grouped_summary."""

    def test_meanci_returns_ci_columns(self):
        df = pd.DataFrame({
            "condition": ["A"] * 10,
            "val": np.arange(1.0, 11.0),
        })
        result = grouped_summary(df, "val", ["condition"], stat_func="meanci")
        assert "ci_lower" in result.columns
        assert "ci_upper" in result.columns
        assert "count" in result.columns
        # Mean = 5.5, CI should contain 5.5
        assert result["ci_lower"].iloc[0] < 5.5
        assert result["ci_upper"].iloc[0] > 5.5

    def test_meanci_symmetric_around_mean(self):
        df = pd.DataFrame({
            "condition": ["A"] * 20,
            "val": np.arange(1.0, 21.0),
        })
        result = grouped_summary(df, "val", ["condition"], stat_func="meanci")
        mean_val = 10.5
        ci_lo = result["ci_lower"].iloc[0]
        ci_hi = result["ci_upper"].iloc[0]
        # CI should be symmetric around the mean
        assert (mean_val - ci_lo) == pytest.approx(ci_hi - mean_val, abs=1e-10)

    def test_meanci_single_value_returns_nan(self):
        df = pd.DataFrame({"condition": ["A"], "val": [5.0]})
        result = grouped_summary(df, "val", ["condition"], stat_func="meanci")
        assert math.isnan(result["ci_lower"].iloc[0])
        assert math.isnan(result["ci_upper"].iloc[0])


# ---------------------------------------------------------------------------
# Phase 1: Cross-predict
# ---------------------------------------------------------------------------


class TestCrossPredict:
    """Tests for cross_predict function."""

    def test_same_data_perfect_r2(self):
        """Polynomial evaluated on its own training data gives R²=1."""
        x = np.array([1.0, 2.0, 3.0, 4.0, 5.0])
        y = 2.0 * x + 1.0  # perfect linear
        coef = np.polyfit(x, y, 1)
        result = cross_predict(coef, x, y)
        assert result["r2"] == pytest.approx(1.0, abs=1e-10)
        assert result["rmse"] == pytest.approx(0.0, abs=1e-10)
        np.testing.assert_allclose(result["residuals"], 0.0, atol=1e-10)

    def test_different_data(self):
        """Model from linear data tested on noisy data gives R²<1."""
        x_train = np.array([1.0, 2.0, 3.0, 4.0, 5.0])
        y_train = 2.0 * x_train + 1.0
        coef = np.polyfit(x_train, y_train, 1)

        x_test = np.array([1.5, 2.5, 3.5, 4.5])
        y_test = np.array([4.5, 6.0, 9.0, 10.5])  # noisy
        result = cross_predict(coef, x_test, y_test)
        assert 0.0 < result["r2"] < 1.0
        assert result["rmse"] > 0.0

    def test_quadratic_coef(self):
        """Works with polynomial order > 1."""
        x = np.array([1.0, 2.0, 3.0, 4.0, 5.0])
        y = x**2 + 2 * x + 1
        coef = np.polyfit(x, y, 2)
        result = cross_predict(coef, x, y)
        assert result["r2"] == pytest.approx(1.0, abs=1e-8)

    def test_residuals_correct(self):
        coef = np.array([1.0, 0.0])  # y = x
        x_test = np.array([1.0, 2.0, 3.0])
        y_test = np.array([1.5, 2.0, 3.5])
        result = cross_predict(coef, x_test, y_test)
        expected_residuals = np.array([0.5, 0.0, 0.5])
        np.testing.assert_allclose(result["residuals"], expected_residuals, atol=1e-10)
