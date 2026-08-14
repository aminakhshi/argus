"""Tests for photometry_analysis.stats."""

import numpy as np
import pandas as pd
import pytest

from photometry_analysis.epochs import EpochData
from photometry_analysis.stats import (
    anova_epoch_binned,
    cluster_permutation_test,
    test_between_groups as stat_between_groups,
    test_event_vs_baseline as stat_event_vs_baseline,
    test_trial_types as stat_trial_types,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_epoch_data(n_trials=50, n_time=700, fs=100.0,
                     peak_amplitude=1.0, peak_time_idx=350,
                     noise_std=0.3, seed=42):
    """Create synthetic EpochData with a known peak.

    Signal: Gaussian peak at peak_time_idx + noise.
    """
    rng = np.random.default_rng(seed)
    time = np.arange(n_time) / fs - 3.5  # roughly -3.5 to 3.5s

    epochs = rng.normal(0, noise_std, (n_trials, n_time))
    # Add peak
    for i in range(n_time):
        dt = (i - peak_time_idx) / fs
        epochs[:, i] += peak_amplitude * np.exp(-dt**2 / (2 * 0.2**2))

    outcomes = np.array([0.0, 1.0] * ((n_trials + 1) // 2))[:n_trials]

    trial_info = pd.DataFrame({
        "trial_number": np.arange(1, n_trials + 1),
        "outcome": outcomes,
        "choice": np.array(["L", "R"] * ((n_trials + 1) // 2))[:n_trials],
        "animal_id": "P9999",
        "session_id": "P9999_2026-01-01",
    })

    return EpochData(epochs=epochs, time=time, trial_info=trial_info)


def _make_epoch_pair(effect_size=1.0, n_a=30, n_b=30, n_time=500,
                     seed=42):
    """Create two EpochData groups, one with a signal peak and one without."""
    rng = np.random.default_rng(seed)
    time = np.arange(n_time) / 100.0 - 2.5

    # Group A: peak at t=0
    epochs_a = rng.normal(0, 0.3, (n_a, n_time))
    for i in range(n_time):
        dt = time[i]
        epochs_a[:, i] += effect_size * np.exp(-dt**2 / (2 * 0.2**2))

    # Group B: no peak (noise only)
    epochs_b = rng.normal(0, 0.3, (n_b, n_time))

    info_a = pd.DataFrame({
        "trial_number": np.arange(1, n_a + 1),
        "outcome": 0.0,
        "animal_id": "P0001",
        "session_id": "P0001_2026-01-01",
    })
    info_b = pd.DataFrame({
        "trial_number": np.arange(1, n_b + 1),
        "outcome": 1.0,
        "animal_id": "P0001",
        "session_id": "P0001_2026-01-01",
    })

    ed_a = EpochData(epochs=epochs_a, time=time, trial_info=info_a)
    ed_b = EpochData(epochs=epochs_b, time=time, trial_info=info_b)
    return ed_a, ed_b


# ---------------------------------------------------------------------------
# 6a — test_event_vs_baseline
# ---------------------------------------------------------------------------

class TestEventVsBaseline:
    """Tests for test_event_vs_baseline."""

    def test_significant_when_peak_present(self):
        ed = _make_epoch_data(peak_amplitude=1.0, noise_std=0.3)
        result = stat_event_vs_baseline(
            ed, event_window=(0, 1), baseline_window=(-3, -1)
        )
        assert result["p_value"] < 0.05
        assert result["event_mean"] > result["baseline_mean"]

    def test_not_significant_when_no_peak(self):
        ed = _make_epoch_data(peak_amplitude=0.0, noise_std=0.3)
        result = stat_event_vs_baseline(
            ed, event_window=(0, 1), baseline_window=(-3, -1)
        )
        assert result["p_value"] > 0.05

    def test_returns_expected_keys(self):
        ed = _make_epoch_data()
        result = stat_event_vs_baseline(
            ed, event_window=(0, 1), baseline_window=(-3, -1)
        )
        assert "t_stat" in result
        assert "p_value" in result
        assert "effect_size" in result
        assert "n" in result
        assert "ci_95" in result

    def test_wilcoxon_method(self):
        ed = _make_epoch_data(peak_amplitude=1.0, noise_std=0.3)
        result = stat_event_vs_baseline(
            ed, event_window=(0, 1), baseline_window=(-3, -1),
            method="wilcoxon",
        )
        assert result["p_value"] < 0.05

    def test_n_matches_trials(self):
        ed = _make_epoch_data(n_trials=40)
        result = stat_event_vs_baseline(
            ed, event_window=(0, 1), baseline_window=(-3, -1)
        )
        assert result["n"] == 40


# ---------------------------------------------------------------------------
# 6b — test_trial_types
# ---------------------------------------------------------------------------

class TestTrialTypes:
    """Tests for test_trial_types."""

    def test_t_test_significant_with_effect(self):
        ed_a, ed_b = _make_epoch_pair(effect_size=1.0)
        result = stat_trial_types(ed_a, ed_b, method="t_test",
                                  window=(0, 1))
        assert result["p_value"] < 0.05
        assert result["mean_a"] > result["mean_b"]

    def test_t_test_not_significant_no_effect(self):
        ed_a, ed_b = _make_epoch_pair(effect_size=0.0)
        result = stat_trial_types(ed_a, ed_b, method="t_test",
                                  window=(0, 1))
        assert result["p_value"] > 0.05

    def test_t_test_returns_expected_keys(self):
        ed_a, ed_b = _make_epoch_pair()
        result = stat_trial_types(ed_a, ed_b, method="t_test",
                                  window=(0, 1))
        for key in ["t_stat", "p_value", "mean_a", "mean_b",
                     "effect_size", "n_a", "n_b"]:
            assert key in result

    def test_t_test_requires_window(self):
        ed_a, ed_b = _make_epoch_pair()
        with pytest.raises(ValueError, match="window"):
            stat_trial_types(ed_a, ed_b, method="t_test")

    def test_permutation_returns_expected_keys(self):
        ed_a, ed_b = _make_epoch_pair(effect_size=1.0)
        result = stat_trial_types(ed_a, ed_b, method="permutation",
                                  n_perms=200)
        assert "clusters" in result
        assert "p_values" in result
        assert "t_values" in result
        assert "time" in result
        assert "significant_times" in result

    def test_permutation_finds_significant_cluster(self):
        ed_a, ed_b = _make_epoch_pair(effect_size=1.5, n_a=40, n_b=40)
        result = stat_trial_types(ed_a, ed_b, method="permutation",
                                  n_perms=500)
        # Should find at least one cluster near t=0
        assert len(result["clusters"]) > 0
        # At least one cluster should be significant
        sig_p = [p for p in result["p_values"] if p < 0.05]
        assert len(sig_p) > 0


# ---------------------------------------------------------------------------
# Cluster permutation test
# ---------------------------------------------------------------------------

class TestClusterPermutation:
    """Tests for cluster_permutation_test."""

    def test_returns_expected_keys(self):
        rng = np.random.default_rng(0)
        data_a = rng.normal(0, 1, (20, 100))
        data_b = rng.normal(0, 1, (20, 100))
        result = cluster_permutation_test(data_a, data_b, n_perms=100)
        assert "clusters" in result
        assert "p_values" in result
        assert "t_values" in result
        assert len(result["t_values"]) == 100

    def test_no_clusters_when_identical(self):
        rng = np.random.default_rng(42)
        data = rng.normal(0, 1, (30, 100))
        result = cluster_permutation_test(data, data, n_perms=100)
        # Identical data should produce no significant clusters
        sig = [p for p in result["p_values"] if p < 0.05]
        assert len(sig) == 0


# ---------------------------------------------------------------------------
# 6c — anova_epoch_binned
# ---------------------------------------------------------------------------

class TestAnovaEpochBinned:
    """Tests for anova_epoch_binned."""

    def test_returns_expected_keys(self):
        """Basic smoke test with synthetic multi-subject data."""
        rng = np.random.default_rng(42)
        n_time = 500
        time = np.arange(n_time) / 100.0 - 2.5

        # 3 subjects, 10 trials each, 2 outcomes
        rows_epochs = []
        rows_info = []
        for subj in ["P1", "P2", "P3"]:
            for trial_idx in range(10):
                epoch = rng.normal(0, 0.3, n_time)
                # Add effect for outcome=0 near t=0
                outcome = float(trial_idx % 2)
                if outcome == 0:
                    for i in range(n_time):
                        epoch[i] += 0.5 * np.exp(-(time[i])**2 / 0.08)
                rows_epochs.append(epoch)
                rows_info.append({
                    "trial_number": trial_idx + 1,
                    "outcome": outcome,
                    "animal_id": subj,
                    "session_id": f"{subj}_2026-01-01",
                })

        ed = EpochData(
            epochs=np.array(rows_epochs),
            time=time,
            trial_info=pd.DataFrame(rows_info),
        )

        time_bins = [(-2, -1), (-1, 0), (0, 1), (1, 2)]
        result = anova_epoch_binned(
            ed, time_bins=time_bins,
            factors=["outcome"], subject_col="animal_id",
        )

        assert "anova_table" in result
        assert "binned_means" in result
        assert result["anova_table"] is not None
        assert len(result["binned_means"]) > 0


# ---------------------------------------------------------------------------
# 6d — test_between_groups
# ---------------------------------------------------------------------------

class TestBetweenGroups:
    """Tests for test_between_groups."""

    def test_significant_with_difference(self):
        rng = np.random.default_rng(42)
        summary_a = pd.DataFrame({
            "animal_id": [f"A{i}" for i in range(15)],
            "peak_amplitude": rng.normal(1.0, 0.3, 15),
        })
        summary_b = pd.DataFrame({
            "animal_id": [f"B{i}" for i in range(15)],
            "peak_amplitude": rng.normal(0.0, 0.3, 15),
        })
        result = stat_between_groups(summary_a, summary_b, "peak_amplitude")
        assert result["p_value"] < 0.05
        assert result["group_means"][0] > result["group_means"][1]

    def test_not_significant_no_difference(self):
        rng = np.random.default_rng(42)
        summary_a = pd.DataFrame({
            "peak_amplitude": rng.normal(0.5, 0.3, 15),
        })
        summary_b = pd.DataFrame({
            "peak_amplitude": rng.normal(0.5, 0.3, 15),
        })
        result = stat_between_groups(summary_a, summary_b, "peak_amplitude")
        assert result["p_value"] > 0.05

    def test_returns_expected_keys(self):
        summary_a = pd.DataFrame({"metric": [1, 2, 3, 4, 5.0]})
        summary_b = pd.DataFrame({"metric": [6, 7, 8, 9, 10.0]})
        result = stat_between_groups(summary_a, summary_b, "metric")
        for key in ["t_stat", "p_value", "effect_size",
                     "group_means", "group_sems", "n_a", "n_b"]:
            assert key in result

    def test_mann_whitney(self):
        rng = np.random.default_rng(42)
        summary_a = pd.DataFrame({"val": rng.normal(1.0, 0.3, 15)})
        summary_b = pd.DataFrame({"val": rng.normal(0.0, 0.3, 15)})
        result = stat_between_groups(summary_a, summary_b, "val",
                                     method="mann_whitney")
        assert result["p_value"] < 0.05
        assert "u_stat" in result

    def test_sample_sizes(self):
        summary_a = pd.DataFrame({"val": [1, 2, 3.0]})
        summary_b = pd.DataFrame({"val": [4, 5, 6, 7, 8.0]})
        result = stat_between_groups(summary_a, summary_b, "val")
        assert result["n_a"] == 3
        assert result["n_b"] == 5
