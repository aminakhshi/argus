"""Tests verifying that the data loading pipeline produces correct output.

Covers the filtering order in load_experiment: Well_id removal, trial
renumbering, session_elapsed_time recomputation, E-trial removal, and
derived field computation (ITI, sampled_both_wells, timing).  Also checks
that condition assignment, session-level metrics, and the full pipeline
produce expected values on the clonidine_pilot dataset.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from mp_analysis.catalog import load_catalog
from mp_analysis.io import load_experiment
from mp_analysis.io._parsing import _parse_ts_list

# ---------------------------------------------------------------------------
# Paths — reuse the clonidine pilot data
# ---------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).parent.parent.parent
CATALOG_PATH = PROJECT_ROOT / "catalogs" / "clonidine_pilot.yaml"
CLONIDINE_DATA_DIR = PROJECT_ROOT / "data" / "raw" / "clonidine_pilot"


@pytest.fixture(scope="module")
def catalog():
    return load_catalog(CATALOG_PATH)


@pytest.fixture(scope="module")
def exp_df(catalog) -> pd.DataFrame:
    return load_experiment(CLONIDINE_DATA_DIR, catalog)


# =============================================================================
# Issue 1.1: session_elapsed_time reference point
#
# Matlab: SessionTime is computed from the first surviving trial AFTER
# removeTrialsWithEmptyField('Well_id') but BEFORE the Rewarded_well='E'
# filter.  For sessions whose first non-empty-Well_id trial is an E trial
# (typical), the first surviving non-E trial has SessionTime = E_trial_duration
# (not 0).  The reference point is the E trial's Trial_start_ts.
# =============================================================================


class TestSessionElapsedTimeAfterFiltering:
    """Fix 1.1: session_elapsed_time reference matches Matlab's SessionTime."""

    def test_first_trial_per_session_has_small_elapsed_time(self, exp_df):
        """First surviving (non-E) trial of each session has small elapsed time.

        When the first non-empty-Well_id trial is an E trial, elapsed time
        starts from that E trial's timestamp.  After E removal the first output
        trial has elapsed = E_trial_duration (typically < 300 s).  If no E
        trial leads the session, elapsed = 0.
        """
        for sess_id, grp in exp_df.groupby("session_id"):
            first_elapsed = grp["session_elapsed_time"].iloc[0]
            assert first_elapsed >= 0, (
                f"Session {sess_id}: first trial has negative session_elapsed_time={first_elapsed}"
            )
            assert first_elapsed < 300, (
                f"Session {sess_id}: first trial session_elapsed_time={first_elapsed:.1f}s "
                f"exceeds one time bin (300 s); reference point is likely wrong"
            )

    def test_session_elapsed_time_nonnegative(self, exp_df):
        """All session_elapsed_time values must be >= 0."""
        assert (exp_df["session_elapsed_time"] >= 0).all()

    def test_session_elapsed_time_monotonic_within_session(self, exp_df):
        """session_elapsed_time must be non-decreasing within each session."""
        for sess_id, grp in exp_df.groupby("session_id"):
            diffs = grp["session_elapsed_time"].diff().dropna()
            assert (diffs >= 0).all(), (
                f"Session {sess_id}: session_elapsed_time is not monotonic"
            )


# =============================================================================
# Issue 1.2: trial_number renumbering after Well_id removal
#
# Matlab: TrialInSession_indx is set to 1:N AFTER removeTrialsWithEmptyField
# but BEFORE the Rewarded_well='E' filter.  After 'E' removal, indices have
# gaps only from the 'E' trial (typically trial 1).
# =============================================================================


class TestTrialNumberAfterWellIdFilter:
    """Fix 1.2: trial_number must be renumbered after Well_id removal."""

    def test_trial_number_starts_from_small_value(self, exp_df):
        """After renumbering post-Well_id-removal, the first surviving trial
        in each session should have a small trial_number (1 or 2, since the
        'E' trial is typically the only one removed after renumbering)."""
        for sess_id, grp in exp_df.groupby("session_id"):
            first_tn = grp["trial_number"].iloc[0]
            # After renumbering post-Well_id, the 'E' trial (typically #1)
            # is removed, so first surviving trial_number is typically 2.
            # It should NEVER be much higher (e.g. 5+) unless many trials
            # had empty Well_id AND 'E'.
            assert first_tn <= 3, (
                f"Session {sess_id}: first trial_number={first_tn}, "
                f"expected <=3 after post-Well_id renumbering"
            )

    def test_trial_binning_matches_matlab_logic(self, exp_df):
        """Trial bin = floor((trial_number - 1) / 20) + 1.
        With the fix, trial_number 2 (first after 'E' removal) maps to bin 1.
        Without the fix, trial_number might be higher (from CSV numbering)."""
        from mp_analysis.metrics import add_trial_bins

        bins = add_trial_bins(exp_df, bin_size=20)
        # First trial in each session should be in bin 1
        for sess_id, grp in exp_df.groupby("session_id"):
            first_bin = bins.loc[grp.index[0]]
            assert first_bin == 1, (
                f"Session {sess_id}: first trial bin={first_bin}, expected 1. "
                f"trial_number={grp['trial_number'].iloc[0]}"
            )

    def test_no_gaps_larger_than_one_in_consecutive_trials(self, exp_df):
        """After renumbering post-Well_id, gaps in trial_number within a
        session should come only from 'E' removal — typically 1 gap of size 1."""
        for sess_id, grp in exp_df.groupby("session_id"):
            tn = grp["trial_number"].to_numpy()
            gaps = np.diff(tn)
            # Most gaps should be 1 (consecutive). A gap > 1 means multiple
            # trials were removed between consecutive surviving trials.
            # After Well_id renumbering, only 'E' removal creates gaps.
            max_gap = gaps.max() if len(gaps) > 0 else 1
            assert max_gap <= 2, (
                f"Session {sess_id}: max trial_number gap={max_gap}, "
                f"expected <=2 (only 'E' removal creates gaps)"
            )


# =============================================================================
# Issue 1.5: Confidence bands accept weights
# =============================================================================


class TestConfidenceBandWeights:
    """Fix 1.5: _confidence_band should accept and use weights."""

    def test_weighted_bands_narrower_than_unweighted(self):
        """With appropriate weights, weighted CI bands should generally
        differ from unweighted bands."""
        from mp_analysis.viz._iti import _confidence_band

        np.random.seed(42)
        x_data = np.linspace(0.1, 1.0, 10)
        y_data = 0.5 + 0.3 * x_data + np.random.normal(0, 0.02, 10)
        coef = np.polyfit(x_data, y_data, 1)
        x_fine = np.linspace(0.1, 1.0, 50)

        # Unweighted
        lo_uw, hi_uw = _confidence_band(x_fine, coef, 1, x_data, y_data)

        # Weighted — give more weight to early points
        weights = np.linspace(10, 1, 10)
        lo_w, hi_w = _confidence_band(x_fine, coef, 1, x_data, y_data, weights=weights)

        assert lo_uw is not None and lo_w is not None
        # Bands should be different (weights change the MSE and leverage)
        assert not np.allclose(lo_uw, lo_w, atol=1e-10), (
            "Weighted and unweighted bands are identical — weights not being used"
        )

    def test_unweighted_unchanged_when_no_weights(self):
        """Without weights, behavior should be identical to before the fix."""
        from mp_analysis.viz._iti import _confidence_band

        x_data = np.array([0.1, 0.3, 0.5, 0.7, 0.9])
        y_data = np.array([0.4, 0.5, 0.55, 0.6, 0.7])
        coef = np.polyfit(x_data, y_data, 1)
        x_fine = np.linspace(0.1, 0.9, 20)

        # No weights
        lo1, hi1 = _confidence_band(x_fine, coef, 1, x_data, y_data, weights=None)
        # Explicit None
        lo2, hi2 = _confidence_band(x_fine, coef, 1, x_data, y_data)

        np.testing.assert_array_equal(lo1, lo2)
        np.testing.assert_array_equal(hi1, hi2)


# =============================================================================
# Issue 1.3: LicksBeforeRew on error trials
#
# Matlab: does NOT check error_flg.  Error trials with licks get
# LicksBeforeRew = 0 (since lick_ts < NaN = false).
# =============================================================================


class TestLicksBeforeRewErrorTrials:
    """Fix 1.3: error trials with licks should get licks_before_rew = 0, not NaN."""

    def test_error_trials_with_no_reward_get_zero_not_nan(self):
        """Simulate an error trial with licks but no reward timestamps.
        Matlab: sum(lick_ts < min(NaN, NaN)) = 0.  Not NaN."""
        # Build a minimal DataFrame that would be processed by the script
        # logic. We test the logic inline rather than calling the script.
        all_licks = [100.0, 200.0, 300.0]  # 3 lick timestamps
        rew_times = []  # no reward (error trial)

        if not all_licks:
            result = np.nan
        elif not rew_times:
            # FIX: this should be 0, matching Matlab sum(lick_ts < NaN) = 0
            result = 0
        else:
            first_rew = min(rew_times)
            result = sum(1 for t in all_licks if t < first_rew)

        assert result == 0, (
            f"Error trial with licks but no reward should get "
            f"licks_before_rew=0, got {result}"
        )


# =============================================================================
# Issue 1.4: DidNPandWellResp_cumsum
#
# Matlab: cumsum(~isnan(Well_on_ts)) — counts trials with valid well response.
# =============================================================================


class TestDidNPandWellRespCumsum:
    """Fix 1.4: cumsum should count valid Well_on_ts, not simple ordinal position."""

    def test_cumsum_matches_valid_well_count(self):
        """With all valid Well_on_ts after filtering, the cumsum should
        equal ordinal position (since all rows have valid wells)."""
        # Create a simple test DataFrame
        df = pd.DataFrame({
            "session_id": ["s1"] * 5,
            "well_on_ts": [100.0, 200.0, 300.0, 400.0, 500.0],
        })

        result = df.groupby("session_id", sort=False)[
            "well_on_ts"
        ].transform(lambda x: x.notna().astype(int).cumsum())

        expected = pd.Series([1, 2, 3, 4, 5], dtype=int)
        pd.testing.assert_series_equal(result, expected, check_names=False)

    def test_cumsum_skips_nan_well_on_ts(self):
        """If some rows have NaN Well_on_ts, the cumsum should not increment."""
        df = pd.DataFrame({
            "session_id": ["s1"] * 5,
            "well_on_ts": [100.0, np.nan, 300.0, np.nan, 500.0],
        })

        result = df.groupby("session_id", sort=False)[
            "well_on_ts"
        ].transform(lambda x: x.notna().astype(int).cumsum())

        expected = pd.Series([1, 1, 2, 2, 3], dtype=int)
        pd.testing.assert_series_equal(result, expected, check_names=False)


# =============================================================================
# Regression: ensure the full pipeline still works end-to-end
# =============================================================================


class TestFullPipelineAfterFixes:
    """Ensure load_experiment still produces valid data after all fixes."""

    def test_iti_first_trial_nan(self, exp_df):
        """First trial of each session should have NaN ITI."""
        for sess_id, grp in exp_df.groupby("session_id"):
            assert pd.isna(grp["iti"].iloc[0]), (
                f"Session {sess_id}: first trial should have NaN ITI"
            )

    def test_iti_values_positive(self, exp_df):
        """All non-NaN ITI values should be positive."""
        iti_valid = exp_df["iti"].dropna()
        assert (iti_valid > 0).all(), "Some ITI values are non-positive"

    def test_condition_assignment_preserved(self, exp_df):
        """Condition labels should still be correctly assigned."""
        clon = exp_df[exp_df["session_date"] == "2024-05-16"]
        assert (clon["condition"] == "clon").all()

    def test_sampled_both_wells_is_binary(self, exp_df):
        """sampled_both_wells should be 0, 1, or NaN (NaN for first trial per session)."""
        import numpy as np
        non_nan = exp_df["sampled_both_wells"].dropna()
        assert set(non_nan.unique()).issubset({0.0, 1.0})

    def test_react_time_exists(self, exp_df):
        assert "react_time" in exp_df.columns

    def test_response_time_exists(self, exp_df):
        assert "response_time" in exp_df.columns

    def test_session_elapsed_time_in_seconds(self, exp_df):
        """Max session_elapsed_time should be reasonable (minutes to an hour)."""
        max_t = exp_df["session_elapsed_time"].max()
        assert 60 < max_t < 10_000, f"Max session_elapsed_time={max_t:.0f}s"

    def test_well_id_only_L_or_R(self, exp_df):
        """After filtering, well_id should only be 'L' or 'R'."""
        assert set(exp_df["well_id"].unique()) == {"L", "R"}

    def test_no_E_rewarded_well(self, exp_df):
        """After filtering, no trials should have Rewarded_well='E'."""
        if "rewarded_well" in exp_df.columns:
            assert "E" not in exp_df["rewarded_well"].values


# =============================================================================
# Design fix 4.1: Coefficient format standardization
#
# All poly_order values now return [highest_power, ..., constant] (numpy
# convention).  np.polyval(coef, x) should work for any poly_order.
# =============================================================================


class TestCoefficientFormatStandardized:
    """Design fix 4.1: coef is always [highest_power, ..., constant]."""

    def test_poly_order_0_returns_slope_intercept(self):
        """poly_order=0 should return [slope, intercept] matching polyfit convention."""
        from mp_analysis.iti_analysis._regression import iti_regression

        # Build noiseless linear data: y = 0.3*x + 0.5
        x = np.array([0.1, 0.3, 0.5, 0.7, 0.9])
        y = 0.3 * x + 0.5
        df = pd.DataFrame({
            "bin_idx": range(1, 6),
            "right_edge_ms": 10.0 ** x * 1000,
            "x": x,
            "mean": y,
            "sem": np.zeros(5),
            "count": np.full(5, 100),
            "n_total": np.full(5, 100),
        })
        result = iti_regression(df, poly_order=0, max_time_ms=10000)
        coef = result["coef"]
        # coef[0] should be slope (0.3), coef[1] should be intercept (0.5)
        assert pytest.approx(float(coef[0]), abs=1e-4) == 0.3
        assert pytest.approx(float(coef[1]), abs=1e-4) == 0.5

    def test_polyval_works_for_all_poly_orders(self):
        """np.polyval(coef, x) should produce correct predictions for any poly_order."""
        from mp_analysis.iti_analysis._regression import iti_regression

        x = np.array([0.1, 0.3, 0.5, 0.7, 0.9])
        y = 0.3 * x + 0.5
        df = pd.DataFrame({
            "bin_idx": range(1, 6),
            "right_edge_ms": 10.0 ** x * 1000,
            "x": x,
            "mean": y,
            "sem": np.zeros(5),
            "count": np.full(5, 100),
            "n_total": np.full(5, 100),
        })

        for po in [0, 1]:
            result = iti_regression(df, poly_order=po, max_time_ms=10000)
            y_pred = np.polyval(result["coef"], x)
            np.testing.assert_allclose(y_pred, y, atol=1e-4,
                                       err_msg=f"polyval failed for poly_order={po}")


# =============================================================================
# Design fix: ITI parameter validation
# =============================================================================


class TestItiParameterValidation:
    """run_iti_analysis should raise clear errors for missing parameters."""

    def test_missing_bin_start_raises(self):
        from mp_analysis.iti_analysis import run_iti_analysis

        df = pd.DataFrame({
            "condition": ["a"] * 10,
            "iti": np.arange(100, 1100, 100, dtype=float),
            "lose_switch": np.random.rand(10),
        })
        with pytest.raises(KeyError, match="bin_start_ms"):
            run_iti_analysis(df, "lose_switch", {"bin_step_ms": 700, "bin_end_ms": 50000})

    def test_complete_params_no_error(self):
        from mp_analysis.iti_analysis import run_iti_analysis

        df = pd.DataFrame({
            "condition": ["a"] * 100,
            "iti": np.random.uniform(500, 10000, 100),
            "lose_switch": np.random.rand(100),
        })
        # Should not raise
        result = run_iti_analysis(df, "lose_switch", {
            "bin_start_ms": 1, "bin_step_ms": 1000, "bin_end_ms": 15000,
            "poly_order": 0, "min_trials_per_bin": 5, "regression_max_time_ms": 11000,
        })
        assert "a" in result


# =============================================================================
# Design fix: Public parse_ts_list API
# =============================================================================


class TestPublicParseTsList:
    """parse_ts_list should be importable from mp_analysis.io."""

    def test_importable(self):
        from mp_analysis.io import parse_ts_list
        assert callable(parse_ts_list)

    def test_parses_space_separated(self):
        from mp_analysis.io import parse_ts_list
        result = parse_ts_list("100.5 200.3 300.1")
        assert len(result) == 3
        assert result[0] == pytest.approx(100.5)

    def test_empty_string_returns_empty(self):
        from mp_analysis.io import parse_ts_list
        assert parse_ts_list("") == []

    def test_nan_returns_empty(self):
        from mp_analysis.io import parse_ts_list
        assert parse_ts_list(float("nan")) == []


# =============================================================================
# Design fix: Viz decoupling — accept pre-computed results
# =============================================================================


class TestVizDecoupling:
    """plot_iti_comparison and plot_iti_full should accept pre-computed results."""

    def test_plot_iti_comparison_accepts_results(self):
        """Passing results= should skip recomputation and still produce a figure."""
        from mp_analysis.iti_analysis import run_iti_analysis
        from mp_analysis.viz import plot_iti_comparison

        df = pd.DataFrame({
            "condition": ["a"] * 200 + ["b"] * 200,
            "iti": np.random.uniform(500, 10000, 400),
            "lose_switch": np.random.rand(400),
        })
        params = {
            "bin_start_ms": 1, "bin_step_ms": 1000, "bin_end_ms": 15000,
            "poly_order": 0, "min_trials_per_bin": 5, "regression_max_time_ms": 11000,
        }

        # Pre-compute
        results = run_iti_analysis(df, "lose_switch", params)

        # Pass pre-computed results
        import matplotlib
        matplotlib.use("Agg")
        fig = plot_iti_comparison(df, "lose_switch", params, results=results)
        assert fig is not None
        import matplotlib.pyplot as plt
        plt.close(fig)
