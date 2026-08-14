"""Smoke tests for mp_analysis.viz module.

Each test creates a small synthetic DataFrame, calls a viz function,
asserts it returns a Figure with the expected number of axes, and closes
the figure to prevent memory leaks.
"""

from __future__ import annotations

import matplotlib
matplotlib.use("Agg")  # non-interactive backend for testing

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import pytest
from matplotlib.figure import Figure

from mp_analysis.viz import (
    condition_color,
    plot_auc_comparison,
    plot_coefficient_scatter,
    plot_correlation,
    plot_iti_effect_comparison,
    plot_iti_per_subject,
    plot_session_detailed,
    plot_slope_histogram,
    plot_errorbar_comparison,
    plot_group_summary,
    plot_iti_comparison,
    plot_iti_full,
    plot_iti_regression,
    plot_metric_grid,
    plot_session_overview,
    plot_session_summary,
    plot_time_binned,
    plot_trial_binned,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def session_df():
    """Minimal DataFrame for session-level plots."""
    rng = np.random.default_rng(42)
    n = 100
    return pd.DataFrame({
        "session_id": ["S1"] * n,
        "animal_id": ["A1"] * n,
        "session_date": ["2024-05-13"] * n,
        "condition": ["none"] * n,
        "trial_number": np.arange(1, n + 1),
        "well_id": rng.choice(["L", "R"], n),
        "error_flg": rng.choice([0.0, 1.0], n),
        "session_elapsed_time": np.linspace(0, 2700, n),
    })


@pytest.fixture()
def multi_cond_df():
    """Two conditions, two animals, two sessions each."""
    rng = np.random.default_rng(42)
    rows = []
    for animal in ["A1", "A2"]:
        for cond, dates in [("none", ["2024-05-13", "2024-05-14"]),
                            ("clon", ["2024-05-16", "2024-05-19"])]:
            for date in dates:
                for t in range(1, 51):
                    rows.append({
                        "session_id": f"{animal}_{date}",
                        "animal_id": animal,
                        "session_date": date,
                        "condition": cond,
                        "trial_number": t,
                        "well_id": rng.choice(["L", "R"]),
                        "error_flg": rng.choice([0.0, 1.0]),
                        "session_elapsed_time": t * 30.0,
                        "iti": rng.uniform(1000, 10000),
                        "lose_switch": rng.choice([0.0, 1.0, float("nan")]),
                        "win_stay": rng.choice([0.0, 1.0, float("nan")]),
                    })
    return pd.DataFrame(rows)


@pytest.fixture()
def iti_params():
    return {
        "bin_start_ms": 1000,
        "bin_step_ms": 1000,
        "bin_end_ms": 10000,
        "poly_order": 1,
        "min_trials_per_bin": 10,
        "regression_max_time_ms": 11000,
    }


# ---------------------------------------------------------------------------
# condition_color
# ---------------------------------------------------------------------------


class TestConditionColor:
    def test_known_label(self):
        assert condition_color("none") == "#0072B2"
        assert condition_color("clon") == "#E69F00"

    def test_unknown_label(self):
        c = condition_color("totally_new_condition")
        assert isinstance(c, str)
        assert c.startswith("#")


# ---------------------------------------------------------------------------
# plot_session_summary
# ---------------------------------------------------------------------------


class TestPlotSessionSummary:
    def test_returns_figure(self, session_df):
        fig = plot_session_summary(session_df, "S1")
        assert isinstance(fig, Figure)
        assert len(fig.axes) == 3
        plt.close(fig)

    def test_invalid_session_raises(self, session_df):
        with pytest.raises(ValueError, match="No trials"):
            plot_session_summary(session_df, "NONEXISTENT")


# ---------------------------------------------------------------------------
# plot_trial_binned
# ---------------------------------------------------------------------------


class TestPlotTrialBinned:
    def test_returns_figure(self, multi_cond_df):
        fig = plot_trial_binned(multi_cond_df, "error_flg", bin_size=10)
        assert isinstance(fig, Figure)
        assert len(fig.axes) == 1
        plt.close(fig)


# ---------------------------------------------------------------------------
# plot_time_binned
# ---------------------------------------------------------------------------


class TestPlotTimeBinned:
    def test_returns_figure(self, multi_cond_df):
        fig = plot_time_binned(multi_cond_df, "error_flg", bin_seconds=300)
        assert isinstance(fig, Figure)
        assert len(fig.axes) == 1
        plt.close(fig)


# ---------------------------------------------------------------------------
# plot_group_summary
# ---------------------------------------------------------------------------


class TestPlotGroupSummary:
    def test_returns_figure(self, multi_cond_df):
        fig = plot_group_summary(multi_cond_df, "error_flg")
        assert isinstance(fig, Figure)
        plt.close(fig)

    def test_single_condition(self, session_df):
        fig = plot_group_summary(session_df, "error_flg")
        assert isinstance(fig, Figure)
        plt.close(fig)


# ---------------------------------------------------------------------------
# plot_iti_regression
# ---------------------------------------------------------------------------


class TestPlotItiRegression:
    def test_returns_axes(self):
        binned = pd.DataFrame({
            "x": [0.3, 0.5, 0.7, 0.9],
            "mean": [0.4, 0.5, 0.6, 0.7],
            "sem": [0.02, 0.03, 0.02, 0.04],
            "n_total": [100, 120, 110, 90],
        })
        reg = {
            "coef": np.array([0.5, 0.2]),
            "r2": 0.95,
            "r2_adj": 0.93,
            "n_bins": 4,
        }
        ax = plot_iti_regression(binned, reg, condition_label="test", poly_order=1)
        assert ax is not None
        plt.close(ax.figure)


# ---------------------------------------------------------------------------
# plot_iti_comparison
# ---------------------------------------------------------------------------


class TestPlotItiComparison:
    def test_returns_figure(self, multi_cond_df, iti_params):
        fig = plot_iti_comparison(multi_cond_df, "lose_switch", iti_params)
        assert isinstance(fig, Figure)
        plt.close(fig)


# ---------------------------------------------------------------------------
# plot_errorbar_comparison
# ---------------------------------------------------------------------------


class TestPlotErrorbarComparison:
    def test_basic_errorbar(self):
        summary = pd.DataFrame({
            "trial_bin": [1, 2, 3, 1, 2, 3],
            "condition": ["a", "a", "a", "b", "b", "b"],
            "mean": [0.5, 0.6, 0.7, 0.3, 0.4, 0.5],
            "sem": [0.02, 0.03, 0.02, 0.03, 0.02, 0.04],
            "count": [5, 5, 5, 5, 5, 5],
        })
        fig = plot_errorbar_comparison(summary, "trial_bin", group_col="condition")
        assert isinstance(fig, Figure)
        plt.close(fig)

    def test_with_individual_overlay(self):
        summary = pd.DataFrame({
            "condition": ["a", "b"],
            "mean": [0.5, 0.7],
            "sem": [0.05, 0.03],
            "count": [3, 3],
        })
        indiv = pd.DataFrame({
            "condition": ["a", "a", "a", "b", "b", "b"],
            "animal_id": ["X", "Y", "Z", "X", "Y", "Z"],
            "value": [0.4, 0.5, 0.6, 0.6, 0.7, 0.8],
        })
        fig = plot_errorbar_comparison(
            summary, "condition", group_col=None,
            show_individual=True, individual_df=indiv,
        )
        assert isinstance(fig, Figure)
        plt.close(fig)

    def test_group_order(self):
        summary = pd.DataFrame({
            "x": [1, 1],
            "group": ["b", "a"],
            "mean": [0.5, 0.6],
            "sem": [0.01, 0.02],
            "count": [5, 5],
        })
        fig = plot_errorbar_comparison(
            summary, "x", group_col="group",
            group_order=["a", "b"],
        )
        assert isinstance(fig, Figure)
        plt.close(fig)

    def test_bar_style(self):
        summary = pd.DataFrame({
            "x": [1, 2], "mean": [0.5, 0.6],
            "sem": [0.02, 0.03], "count": [5, 5],
        })
        fig = plot_errorbar_comparison(summary, "x", style="bar")
        assert isinstance(fig, Figure)
        plt.close(fig)


# ---------------------------------------------------------------------------
# plot_iti_full
# ---------------------------------------------------------------------------


class TestPlotItiFull:
    def test_returns_figure_with_five_panels(self, multi_cond_df, iti_params):
        fig = plot_iti_full(multi_cond_df, "lose_switch", iti_params)
        assert isinstance(fig, Figure)
        assert len(fig.axes) == 5  # hist, CDF, regression, counts, slopes
        plt.close(fig)

    def test_single_condition(self, session_df, iti_params):
        """Works with one condition (no KS test)."""
        df = session_df.copy()
        df["iti"] = np.random.default_rng(42).uniform(1000, 10000, len(df))
        df["lose_switch"] = np.random.default_rng(42).choice([0.0, 1.0], len(df))
        fig = plot_iti_full(df, "lose_switch", iti_params)
        assert isinstance(fig, Figure)
        plt.close(fig)


# ---------------------------------------------------------------------------
# plot_session_overview
# ---------------------------------------------------------------------------


class TestPlotSessionOverview:
    def test_returns_figure(self, multi_cond_df):
        fig = plot_session_overview(multi_cond_df)
        assert isinstance(fig, Figure)
        assert len(fig.axes) >= 1
        plt.close(fig)

    def test_custom_metrics(self, multi_cond_df):
        fig = plot_session_overview(
            multi_cond_df,
            metrics=["session_performance", "session_entropy"],
        )
        assert isinstance(fig, Figure)
        assert len(fig.axes) == 2
        plt.close(fig)


# ---------------------------------------------------------------------------
# plot_metric_grid
# ---------------------------------------------------------------------------


class TestPlotMetricGrid:
    """Tests for plot_metric_grid across all three modes."""

    # -- trial_binned --------------------------------------------------------

    def test_trial_binned_returns_figure(self, multi_cond_df):
        fig = plot_metric_grid(multi_cond_df, ["win_stay", "lose_switch"], mode="trial_binned")
        assert isinstance(fig, Figure)
        plt.close(fig)

    def test_trial_binned_correct_axes_count(self, multi_cond_df):
        """4 metrics with ncols=3 → 2 rows × 3 cols = 6 axes (2 hidden)."""
        fig = plot_metric_grid(
            multi_cond_df, ["win_stay", "lose_switch", "iti", "win_stay"],
            mode="trial_binned", ncols=3,
        )
        assert isinstance(fig, Figure)
        assert len(fig.axes) == 6
        plt.close(fig)

    def test_trial_binned_single_metric(self, multi_cond_df):
        """One metric produces a 1×1 grid."""
        fig = plot_metric_grid(multi_cond_df, ["win_stay"], mode="trial_binned")
        assert isinstance(fig, Figure)
        assert len(fig.axes) == 1
        plt.close(fig)

    def test_trial_binned_custom_bin_size(self, multi_cond_df):
        fig = plot_metric_grid(multi_cond_df, ["win_stay"], mode="trial_binned", bin_size=10)
        assert isinstance(fig, Figure)
        plt.close(fig)

    def test_trial_binned_with_title(self, multi_cond_df):
        fig = plot_metric_grid(
            multi_cond_df, ["win_stay"], mode="trial_binned", title="Test Title"
        )
        assert isinstance(fig, Figure)
        plt.close(fig)

    # -- time_binned ---------------------------------------------------------

    def test_time_binned_returns_figure(self, multi_cond_df):
        fig = plot_metric_grid(multi_cond_df, ["win_stay", "lose_switch"], mode="time_binned")
        assert isinstance(fig, Figure)
        plt.close(fig)

    def test_time_binned_correct_axes_count(self, multi_cond_df):
        """3 metrics with ncols=3 → 1 row × 3 cols = 3 axes."""
        fig = plot_metric_grid(
            multi_cond_df, ["win_stay", "lose_switch", "iti"],
            mode="time_binned", ncols=3,
        )
        assert len(fig.axes) == 3
        plt.close(fig)

    # -- session -------------------------------------------------------------

    def test_session_returns_figure(self, multi_cond_df):
        fig = plot_metric_grid(multi_cond_df, ["win_stay", "lose_switch"], mode="session")
        assert isinstance(fig, Figure)
        plt.close(fig)

    def test_session_correct_axes_count(self, multi_cond_df):
        """2 metrics, ncols=2 → 1×2 grid."""
        fig = plot_metric_grid(
            multi_cond_df, ["win_stay", "lose_switch"], mode="session", ncols=2
        )
        assert len(fig.axes) == 2
        plt.close(fig)

    def test_session_with_session_metrics(self, multi_cond_df):
        """Session-level columns broadcast per session work in session mode."""
        from mp_analysis.metrics import add_session_metrics
        df = add_session_metrics(multi_cond_df)
        fig = plot_metric_grid(
            df,
            ["session_performance", "session_prob_win_stay"],
            mode="session",
        )
        assert isinstance(fig, Figure)
        plt.close(fig)

    # -- edge cases ----------------------------------------------------------

    def test_missing_column_skipped_with_warning(self, multi_cond_df):
        """Columns not in df emit a UserWarning and are skipped."""
        with pytest.warns(UserWarning, match="not found"):
            fig = plot_metric_grid(
                multi_cond_df,
                ["win_stay", "nonexistent_col"],
                mode="trial_binned",
            )
        assert isinstance(fig, Figure)
        assert len(fig.axes) == 1
        plt.close(fig)

    def test_all_missing_columns_raises(self, multi_cond_df):
        """All missing columns raises ValueError."""
        with pytest.raises(ValueError, match="None of the requested"):
            with pytest.warns(UserWarning):
                plot_metric_grid(multi_cond_df, ["bad_col"], mode="trial_binned")

    def test_invalid_mode_raises(self, multi_cond_df):
        with pytest.raises(ValueError, match="mode must be one of"):
            plot_metric_grid(multi_cond_df, ["win_stay"], mode="invalid")

    def test_custom_figsize(self, multi_cond_df):
        fig = plot_metric_grid(
            multi_cond_df, ["win_stay"], mode="trial_binned", figsize=(6, 4)
        )
        assert isinstance(fig, Figure)
        plt.close(fig)

    def test_no_condition_rows_raises(self, multi_cond_df):
        """DataFrame with all-NaN conditions raises ValueError."""
        df_bad = multi_cond_df.copy()
        df_bad["condition"] = None
        with pytest.raises(ValueError, match="No rows with a non-null condition"):
            plot_metric_grid(df_bad, ["win_stay"], mode="trial_binned")


# ============================================================================
# Phase 7: Stats and extended ITI plots
# ============================================================================


class TestPlotCorrelation:
    def test_basic(self):
        rng = np.random.default_rng(7)
        df = pd.DataFrame({"x": rng.normal(0, 1, 30), "y": rng.normal(0, 1, 30)})
        fig = plot_correlation(df, "x", "y")
        assert isinstance(fig, Figure)
        plt.close(fig)

    def test_with_group(self):
        rng = np.random.default_rng(7)
        df = pd.DataFrame({
            "x": rng.normal(0, 1, 40),
            "y": rng.normal(0, 1, 40),
            "group": ["A"] * 20 + ["B"] * 20,
        })
        fig = plot_correlation(df, "x", "y", group_col="group")
        assert isinstance(fig, Figure)
        plt.close(fig)


class TestPlotSlopeHistogram:
    def test_basic(self):
        slopes = np.random.default_rng(3).normal(0.1, 0.05, 20)
        fig = plot_slope_histogram(slopes)
        assert isinstance(fig, Figure)
        plt.close(fig)

    def test_with_groups(self):
        slopes = np.random.default_rng(3).normal(0, 0.1, 20)
        labels = np.array(["A"] * 10 + ["B"] * 10)
        fig = plot_slope_histogram(slopes, group_labels=labels)
        assert isinstance(fig, Figure)
        plt.close(fig)


class TestPlotCoefficientScatter:
    def test_basic(self):
        df = pd.DataFrame({
            "coef_0": np.random.default_rng(1).normal(0, 1, 10),
            "coef_1": np.random.default_rng(2).normal(0, 1, 10),
            "condition": ["A"] * 5 + ["B"] * 5,
        })
        fig = plot_coefficient_scatter(df, "coef_0", "coef_1", group_col="condition")
        assert isinstance(fig, Figure)
        plt.close(fig)


class TestPlotITIPerSubject:
    def test_basic(self):
        rng = np.random.default_rng(42)
        rows = []
        for animal in ["A1", "A2"]:
            for cond in ["base", "treat"]:
                iti = rng.exponential(1500, 200) + 100
                metric = 0.5 + rng.normal(0, 0.1, 200)
                for i in range(200):
                    rows.append({
                        "animal_id": animal, "condition": cond,
                        "session_id": f"{animal}_{cond}",
                        "iti": iti[i], "lose_switch": metric[i],
                    })
        df = pd.DataFrame(rows)
        iti_params = {
            "bin_start_ms": 100, "bin_step_ms": 200, "bin_end_ms": 5000,
            "poly_order": 1, "min_trials_per_bin": 5, "regression_max_time_ms": 11000,
        }
        fig = plot_iti_per_subject(df, "lose_switch", iti_params)
        assert isinstance(fig, Figure)
        plt.close(fig)


class TestPlotITIEffectComparison:
    def test_basic(self):
        sd = pd.DataFrame({
            "animal_id": ["A1", "A2", "A3"],
            "baseline_observed": [0.5, 0.6, 0.55],
            "treatment_observed": [0.6, 0.7, 0.65],
            "treatment_predicted": [0.52, 0.62, 0.57],
            "direct_effect": [0.08, 0.08, 0.08],
        })
        effect_result = {"subject_data": sd}
        fig = plot_iti_effect_comparison(effect_result)
        assert isinstance(fig, Figure)
        assert len(fig.get_axes()) == 2
        plt.close(fig)


class TestPlotAUCComparison:
    def test_basic(self):
        auc_result = {
            "pct_change": pd.Series([10.0, -5.0, 15.0, 8.0]),
            "mean_pct_change": 7.0,
            "sem_pct_change": 4.0,
            "ttest": {"t_stat": 1.75, "p_value": 0.18, "n": 4,
                      "mean": 7.0, "sem": 4.0, "ci_95": (-3.7, 17.7)},
        }
        fig = plot_auc_comparison(auc_result)
        assert isinstance(fig, Figure)
        plt.close(fig)


# ============================================================================
# Phase 8: Extended session summary
# ============================================================================


class TestPlotSessionDetailed:
    @pytest.fixture
    def session_df(self):
        rng = np.random.default_rng(42)
        n = 50
        return pd.DataFrame({
            "session_id": ["s1"] * n,
            "trial_number": np.arange(1, n + 1),
            "well_id": rng.choice(["L", "R"], n),
            "error_flg": rng.choice([0.0, 1.0], n),
            "response_time": rng.uniform(200, 800, n),
            "licks_total": rng.poisson(5, n).astype(float),
        })

    def test_all_panels(self, session_df):
        fig = plot_session_detailed(session_df, "s1")
        assert isinstance(fig, Figure)
        assert len(fig.get_axes()) == 6
        plt.close(fig)

    def test_subset_panels(self, session_df):
        fig = plot_session_detailed(session_df, "s1", panels=["choice", "performance"])
        assert isinstance(fig, Figure)
        assert len(fig.get_axes()) == 2
        plt.close(fig)

    def test_missing_columns(self):
        df = pd.DataFrame({
            "session_id": ["s1"] * 10,
            "trial_number": np.arange(1, 11),
            "well_id": ["L"] * 5 + ["R"] * 5,
            "error_flg": [0.0, 1.0] * 5,
        })
        # Should skip licks and response_time panels
        fig = plot_session_detailed(df, "s1")
        assert isinstance(fig, Figure)
        plt.close(fig)
