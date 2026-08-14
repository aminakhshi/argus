"""Integration tests for the full mp_analysis pipeline.

These tests chain multiple modules together to verify the end-to-end
workflow works correctly — from data loading through metrics computation
to grouped statistics and visualization.

Uses synthetic data (no real experiment files required).
"""

from __future__ import annotations

import matplotlib
matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import pytest
from matplotlib.figure import Figure


# ---------------------------------------------------------------------------
# Shared synthetic experiment data
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def experiment_df():
    """Synthetic experiment: 3 animals, 2 conditions, 2 sessions each.

    Mimics the structure returned by io.load_experiment().
    """
    rng = np.random.default_rng(42)
    rows = []
    for animal in ["A1", "A2", "A3"]:
        for cond, dates in [
            ("baseline", ["2024-05-13", "2024-05-14"]),
            ("treatment", ["2024-05-16", "2024-05-19"]),
        ]:
            for date in dates:
                n_trials = rng.integers(80, 120)
                for t in range(1, n_trials + 1):
                    choice = rng.choice(["L", "R"])
                    error = float(rng.random() > 0.55)  # ~55% correct
                    iti = rng.exponential(3000) + 500  # ms
                    rows.append({
                        "animal_id": animal,
                        "session_id": f"{animal}_{date}",
                        "session_date": date,
                        "condition": cond,
                        "trial_number": t,
                        "well_id": choice,
                        "error_flg": error,
                        "session_elapsed_time": t * 25.0,
                        "iti": iti,
                    })
    return pd.DataFrame(rows)


@pytest.fixture(scope="module")
def iti_params():
    return {
        "bin_start_ms": 500,
        "bin_step_ms": 500,
        "bin_end_ms": 15000,
        "poly_order": 1,
        "min_trials_per_bin": 20,
        "regression_max_time_ms": 11000,
    }


# ---------------------------------------------------------------------------
# Pipeline: add metrics → compute bin means → verify structure
# ---------------------------------------------------------------------------


class TestMetricsPipeline:
    def test_add_wsls_and_session_metrics(self, experiment_df):
        """Full metrics computation pipeline."""
        from mp_analysis.metrics import add_session_metrics, add_wsls

        df = add_wsls(experiment_df, variant="all")
        assert "win_stay" in df.columns
        assert "lose_switch" in df.columns

        df = add_session_metrics(df, entropy_window=4)
        assert "session_performance" in df.columns
        assert "session_entropy" in df.columns
        assert "session_prob_win_stay" in df.columns
        assert "session_prob_lose_switch" in df.columns
        assert "session_num_trials" in df.columns

        # Session metrics should be constant within each session
        for _, grp in df.groupby("session_id"):
            assert grp["session_performance"].nunique() == 1

    def test_trial_bin_means_structure(self, experiment_df):
        """Trial binning + hierarchical averaging produces expected columns."""
        from mp_analysis.metrics import compute_trial_bin_means

        result = compute_trial_bin_means(experiment_df, "error_flg", bin_size=20)
        assert "condition" in result.columns
        assert "trial_bin" in result.columns
        assert "mean" in result.columns
        assert "sem" in result.columns
        assert "count" in result.columns
        # Should have rows for both conditions
        assert set(result["condition"].unique()) == {"baseline", "treatment"}

    def test_time_bin_means_structure(self, experiment_df):
        """Time binning + hierarchical averaging produces expected columns."""
        from mp_analysis.metrics import compute_time_bin_means

        result = compute_time_bin_means(experiment_df, "error_flg", bin_seconds=300)
        assert "condition" in result.columns
        assert "time_bin" in result.columns
        assert "mean" in result.columns


# ---------------------------------------------------------------------------
# Pipeline: grouped_summary → plot_errorbar_comparison
# ---------------------------------------------------------------------------


class TestGroupedSummaryToPlot:
    def test_summary_to_errorbar_plot(self, experiment_df):
        """grouped_summary output feeds directly into plot_errorbar_comparison."""
        from mp_analysis.stats import grouped_summary
        from mp_analysis.viz import plot_errorbar_comparison

        summary = grouped_summary(
            experiment_df, "error_flg",
            group_cols=["condition"],
            avg_levels=["session_id"],
        )
        assert len(summary) == 2  # baseline + treatment

        fig = plot_errorbar_comparison(summary, "condition")
        assert isinstance(fig, Figure)
        plt.close(fig)

    def test_trial_binned_summary_to_plot(self, experiment_df):
        """Trial-binned grouped_summary with condition → errorbar plot."""
        from mp_analysis.metrics import add_trial_bins
        from mp_analysis.stats import grouped_summary
        from mp_analysis.viz import plot_errorbar_comparison

        work = experiment_df.copy()
        work["trial_bin"] = add_trial_bins(work, bin_size=20)

        summary = grouped_summary(
            work, "error_flg",
            group_cols=["condition", "trial_bin"],
            avg_levels=["session_id"],
        )
        fig = plot_errorbar_comparison(
            summary, "trial_bin", group_col="condition",
            style="errorbar",
        )
        assert isinstance(fig, Figure)
        plt.close(fig)


# ---------------------------------------------------------------------------
# Pipeline: run_iti_analysis → plot_iti_full
# ---------------------------------------------------------------------------


class TestItiPipeline:
    def test_iti_analysis_to_full_plot(self, experiment_df, iti_params):
        """run_iti_analysis → plot_iti_full chain."""
        from mp_analysis.iti_analysis import run_iti_analysis
        from mp_analysis.viz import plot_iti_full

        results = run_iti_analysis(experiment_df, "error_flg", iti_params)
        assert "baseline" in results
        assert "treatment" in results
        assert "binned" in results["baseline"]
        assert "regression" in results["baseline"]

        fig = plot_iti_full(experiment_df, "error_flg", iti_params)
        assert isinstance(fig, Figure)
        assert len(fig.axes) == 5  # histogram, CDF, regression, trial counts, slope histogram
        plt.close(fig)

    def test_iti_comparison_plot(self, experiment_df, iti_params):
        """plot_iti_comparison works end-to-end."""
        from mp_analysis.viz import plot_iti_comparison

        fig = plot_iti_comparison(experiment_df, "error_flg", iti_params)
        assert isinstance(fig, Figure)
        plt.close(fig)


# ---------------------------------------------------------------------------
# Pipeline: session overview
# ---------------------------------------------------------------------------


class TestSessionOverviewPipeline:
    def test_session_overview_end_to_end(self, experiment_df):
        """Session overview auto-computes metrics and plots."""
        from mp_analysis.viz import plot_session_overview

        fig = plot_session_overview(experiment_df)
        assert isinstance(fig, Figure)
        plt.close(fig)


# ---------------------------------------------------------------------------
# Full analysis script simulation
# ---------------------------------------------------------------------------


class TestFullAnalysisScript:
    """Simulates the Python equivalent of example_PM_clonidinePilot.m."""

    def test_full_clonidine_pilot_workflow(self, experiment_df, iti_params):
        """End-to-end: metrics → session overview → trial binned →
        time binned → ITI regression for two metrics."""
        from mp_analysis.metrics import add_session_metrics, add_wsls
        from mp_analysis.viz import (
            plot_iti_full,
            plot_session_overview,
            plot_time_binned,
            plot_trial_binned,
        )

        # Step 1: Add metrics
        df = add_wsls(experiment_df, variant="all")
        df = add_session_metrics(df, entropy_window=4)

        # Step 2: Session overview
        fig1 = plot_session_overview(df)
        assert isinstance(fig1, Figure)
        plt.close(fig1)

        # Step 3: Trial-binned plots
        fig2 = plot_trial_binned(df, "error_flg", bin_size=20)
        assert isinstance(fig2, Figure)
        plt.close(fig2)

        # Step 4: Time-binned plots
        fig3 = plot_time_binned(df, "error_flg", bin_seconds=300)
        assert isinstance(fig3, Figure)
        plt.close(fig3)

        # Step 5: ITI regression (lose_switch equivalent)
        fig4 = plot_iti_full(df, "error_flg", iti_params)
        assert isinstance(fig4, Figure)
        assert len(fig4.axes) == 5
        plt.close(fig4)
