"""Cross-validation tests against Matlab exported CSV reference values.

These tests load the real clonidine_pilot experiment data, compute metrics
in Python, and compare against Matlab-exported values in tests/matlab_output/.

Tests skip gracefully when data or Matlab reference files are unavailable.

Run:
    pytest tests/test_crossval_matlab.py -v
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
CATALOG_PATH = PROJECT_ROOT / "catalogs" / "clonidine_pilot.yaml"
DATA_DIR = PROJECT_ROOT / "data" / "raw" / "clonidine_pilot"
MATLAB_DIR = Path(__file__).resolve().parent / "matlab_output"

# Skip all tests if real data is not available
pytestmark = pytest.mark.skipif(
    not DATA_DIR.exists() or not MATLAB_DIR.exists(),
    reason="Real experiment data or Matlab output not available",
)

# Tolerance: all Python/Matlab differences are at floating-point epsilon
# (≤ 1e-11 for hierarchical averages; ≤ 1e-15 for single-level means).
# 1e-9 is tight enough to catch any real regression while accommodating
# floating-point rounding in long averaging chains.
ABS_TOL = 1e-9


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def experiment_data():
    """Load the full clonidine_pilot experiment with BOTH wsls variants."""
    from mp_analysis.catalog import get_analysis_defaults, load_catalog
    from mp_analysis.io import load_experiment
    from mp_analysis.metrics import add_session_metrics, add_wsls, win_stay, lose_switch

    catalog = load_catalog(CATALOG_PATH)
    params = get_analysis_defaults(catalog)
    df = load_experiment(DATA_DIR, catalog)

    # Add NoMultWellResp variant (catalog default)
    variant = params["wsls_variant"]
    df = add_wsls(df, variant=variant)
    df = add_session_metrics(df, entropy_window=4, wsls_variant=variant)

    # Also compute "all" variant for trial-level spot-check comparison
    df["win_stay_all"] = win_stay(df, variant="all")
    df["lose_switch_all"] = lose_switch(df, variant="all")

    return df, catalog, params


@pytest.fixture(scope="module")
def matlab_sessions():
    """Load Matlab session summary CSV."""
    path = MATLAB_DIR / "session_summary.csv"
    if not path.exists():
        pytest.skip("session_summary.csv not found")
    return pd.read_csv(path)


@pytest.fixture(scope="module")
def matlab_trial_spot():
    """Load Matlab trial spot-check CSV."""
    path = MATLAB_DIR / "trial_spot_check.csv"
    if not path.exists():
        pytest.skip("trial_spot_check.csv not found")
    return pd.read_csv(path)


def _find_matching_session(df, rat, date, ml_num_trials):
    """Find Python session matching a Matlab row by (rat, date, trial_count).

    When multiple sessions exist for the same (rat, date), match by
    closest trial count to handle split sessions.
    """
    candidates = df[
        (df["animal_id"] == rat) & (df["session_date"] == date)
    ]
    if candidates.empty:
        return None

    # Get unique session_ids and their trial counts
    session_counts = (
        candidates.groupby("session_id")
        .size()
        .reset_index(name="n_trials")
    )
    # Find the session with closest trial count to Matlab
    session_counts["diff"] = (session_counts["n_trials"] - ml_num_trials).abs()
    best = session_counts.loc[session_counts["diff"].idxmin()]
    best_sid = best["session_id"]

    return candidates[candidates["session_id"] == best_sid]


# ---------------------------------------------------------------------------
# Session-level metric validation
# ---------------------------------------------------------------------------


class TestSessionMetricsValidation:
    """Compare Python session metrics against Matlab session_summary.csv.

    Matches sessions by (rat_id, date, num_trials) to handle cases where
    multiple sessions exist per (rat, date).
    """

    @pytest.mark.parametrize("metric_pair", [
        ("session_performance", "pct_correct"),
        ("session_entropy", "entropy"),
        ("session_prob_r", "prob_r"),
        ("session_prob_win_stay", "prob_win_stay"),
        ("session_prob_lose_switch", "prob_lose_switch"),
    ])
    def test_session_metric_matches(self, experiment_data, matlab_sessions, metric_pair):
        py_col, ml_col = metric_pair
        df, _, _ = experiment_data
        ml = matlab_sessions

        matched = 0
        for _, mrow in ml.iterrows():
            rat, date = mrow["rat_id"], mrow["date"]
            ml_val = mrow[ml_col]
            ml_n = mrow["num_trials"]

            sess = _find_matching_session(df, rat, date, ml_n)
            if sess is None:
                continue

            py_val = sess[py_col].iloc[0]
            assert py_val == pytest.approx(ml_val, abs=ABS_TOL), (
                f"{py_col} {rat} {date} (n={ml_n}): "
                f"Python={py_val:.6f} vs Matlab={ml_val:.6f}"
            )
            matched += 1

        assert matched > 0, f"No sessions matched for {py_col}"

    def test_session_timing_means_match(self, experiment_data, matlab_sessions):
        """Compare per-session mean_iti, mean_react_time, mean_response_time."""
        df, _, _ = experiment_data
        ml = matlab_sessions

        # Compute session-level means not included in add_session_metrics
        sess_means = df.groupby("session_id").agg(
            mean_iti=("iti", "mean"),
            mean_react_time=("react_time", "mean"),
            mean_response_time=("response_time", "mean"),
        )

        matched = 0
        for _, mrow in ml.iterrows():
            rat, date, ml_n = mrow["rat_id"], mrow["date"], mrow["num_trials"]
            sess = _find_matching_session(df, rat, date, ml_n)
            if sess is None:
                continue

            sid = sess["session_id"].iloc[0]
            for py_col, ml_col in [
                ("mean_iti", "mean_iti"),
                ("mean_react_time", "mean_react_time"),
                ("mean_response_time", "mean_response_time"),
            ]:
                py_val = float(sess_means.loc[sid, py_col])
                ml_val = mrow[ml_col]
                assert py_val == pytest.approx(ml_val, abs=ABS_TOL), (
                    f"{py_col} {rat} {date}: Python={py_val:.4f} vs Matlab={ml_val:.4f}"
                )
            matched += 1

        assert matched > 0, "No sessions matched for timing means"


# ---------------------------------------------------------------------------
# Trial-level spot-check validation
# ---------------------------------------------------------------------------


class TestTrialSpotCheck:
    """Compare Python trial-level values against Matlab trial_spot_check.csv.

    The spot-check CSV contains trials 2-11 from P3316 on 2024-05-13.
    Uses the 'all' WSLS variant for comparison (Matlab exports both variants).
    """

    def test_wsls_all_variant_match(self, experiment_data, matlab_trial_spot):
        """Compare win_stay_all and lose_switch_all against Matlab 'all' variant."""
        df, _, _ = experiment_data
        ml = matlab_trial_spot

        sess = df[
            (df["animal_id"] == "P3316") & (df["session_date"] == "2024-05-13")
        ].sort_values("trial_number")

        for _, mrow in ml.iterrows():
            trial_num = int(mrow["trial_number"])
            py_trial = sess[sess["trial_number"] == trial_num]
            if py_trial.empty:
                continue

            # Win-stay (all variant)
            ml_ws = mrow["win_stay_all"]
            py_ws = py_trial["win_stay_all"].iloc[0]
            if np.isnan(ml_ws):
                assert np.isnan(py_ws), f"Trial {trial_num} win_stay_all: expected NaN, got {py_ws}"
            else:
                assert py_ws == pytest.approx(ml_ws, abs=1e-6), (
                    f"Trial {trial_num} win_stay_all: Python={py_ws} vs Matlab={ml_ws}"
                )

            # Lose-switch (all variant)
            ml_ls = mrow["lose_switch_all"]
            py_ls = py_trial["lose_switch_all"].iloc[0]
            if np.isnan(ml_ls):
                assert np.isnan(py_ls), f"Trial {trial_num} lose_switch_all: expected NaN, got {py_ls}"
            else:
                assert py_ls == pytest.approx(ml_ls, abs=1e-6), (
                    f"Trial {trial_num} lose_switch_all: Python={py_ls} vs Matlab={ml_ls}"
                )

    def test_trial_timing_match(self, experiment_data, matlab_trial_spot):
        """Compare iti, react_time, response_time, init_time for P3316 2024-05-13."""
        df, _, _ = experiment_data
        ml = matlab_trial_spot

        sess = df[
            (df["animal_id"] == "P3316") & (df["session_date"] == "2024-05-13")
        ].sort_values("trial_number")

        timing_fields = [
            ("iti",           "iti"),
            ("react_time",    "react_time"),
            ("response_time", "response_time"),
            ("init_time",     "init_time"),
        ]
        matched = 0
        for _, mrow in ml.iterrows():
            trial_num = int(mrow["trial_number"])
            py_trial = sess[sess["trial_number"] == trial_num]
            if py_trial.empty:
                continue
            for py_col, ml_col in timing_fields:
                ml_val = mrow[ml_col]
                py_val = float(py_trial[py_col].iloc[0])
                if np.isnan(ml_val):
                    assert np.isnan(py_val), (
                        f"Trial {trial_num} {py_col}: expected NaN, got {py_val}"
                    )
                else:
                    assert py_val == pytest.approx(ml_val, abs=ABS_TOL), (
                        f"Trial {trial_num} {py_col}: Python={py_val:.3f} vs Matlab={ml_val:.3f}"
                    )
            matched += 1

        assert matched > 0, "No trials matched for timing check"

    def test_sampled_both_wells_match(self, experiment_data, matlab_trial_spot):
        df, _, _ = experiment_data
        ml = matlab_trial_spot

        sess = df[
            (df["animal_id"] == "P3316") & (df["session_date"] == "2024-05-13")
        ].sort_values("trial_number")

        for _, mrow in ml.iterrows():
            trial_num = int(mrow["trial_number"])
            ml_val = mrow["sampled_both_wells"]
            py_trial = sess[sess["trial_number"] == trial_num]
            if py_trial.empty:
                continue

            py_val = py_trial["sampled_both_wells"].iloc[0]
            if np.isnan(ml_val):
                assert pd.isna(py_val), (
                    f"Trial {trial_num} sampled_both_wells: expected NaN, got {py_val}"
                )
            else:
                assert py_val == ml_val, (
                    f"Trial {trial_num} sampled_both_wells: Python={py_val} vs Matlab={ml_val}"
                )

    def test_wsls_nomult_variant_match(self, experiment_data, matlab_trial_spot):
        """Compare win_stay and lose_switch with NoMultWellResp variant."""
        from mp_analysis.metrics import win_stay, lose_switch

        df, _, _ = experiment_data
        ml = matlab_trial_spot

        sess_df = df[
            (df["animal_id"] == "P3316") & (df["session_date"] == "2024-05-13")
        ].copy().sort_values("trial_number")
        sess_df["win_stay_nomult"] = win_stay(sess_df, variant="NoMultWellResp")
        sess_df["lose_switch_nomult"] = lose_switch(sess_df, variant="NoMultWellResp")

        for _, mrow in ml.iterrows():
            trial_num = int(mrow["trial_number"])
            py_trial = sess_df[sess_df["trial_number"] == trial_num]
            if py_trial.empty:
                continue

            for py_col, ml_col in [
                ("win_stay_nomult", "win_stay_nomult"),
                ("lose_switch_nomult", "lose_switch_nomult"),
            ]:
                ml_val = mrow[ml_col]
                py_val = py_trial[py_col].iloc[0]
                if np.isnan(ml_val):
                    assert np.isnan(py_val), (
                        f"Trial {trial_num} {py_col}: expected NaN, got {py_val}"
                    )
                else:
                    assert py_val == pytest.approx(ml_val, abs=1e-9), (
                        f"Trial {trial_num} {py_col}: Python={py_val} vs Matlab={ml_val}"
                    )

    def test_well_id_and_error_flg_match(self, experiment_data, matlab_trial_spot):
        """Compare well_id and error_flg for P3316 2024-05-13."""
        df, _, _ = experiment_data
        ml = matlab_trial_spot

        sess = df[
            (df["animal_id"] == "P3316") & (df["session_date"] == "2024-05-13")
        ].sort_values("trial_number")

        matched = 0
        for _, mrow in ml.iterrows():
            trial_num = int(mrow["trial_number"])
            py_trial = sess[sess["trial_number"] == trial_num]
            if py_trial.empty:
                continue

            assert py_trial["well_id"].iloc[0] == mrow["well_id"], (
                f"Trial {trial_num} well_id: Python={py_trial['well_id'].iloc[0]} "
                f"vs Matlab={mrow['well_id']}"
            )
            assert float(py_trial["error_flg"].iloc[0]) == pytest.approx(
                float(mrow["error_flg"]), abs=1e-9
            ), (
                f"Trial {trial_num} error_flg: Python={py_trial['error_flg'].iloc[0]} "
                f"vs Matlab={mrow['error_flg']}"
            )
            matched += 1

        assert matched > 0, "No trials matched for well_id/error_flg check"


# ---------------------------------------------------------------------------
# ITI binned summary validation
# ---------------------------------------------------------------------------


class TestItiBinnedValidation:
    """Compare Python ITI binned means against Matlab exported bin values."""

    @pytest.mark.parametrize("condition,filename,metric", [
        ("none", "iti_ls_binned_none.csv", "lose_switch"),
        ("clon", "iti_ls_binned_clon.csv", "lose_switch"),
        ("none", "iti_ws_binned_none.csv", "win_stay"),
        ("clon", "iti_ws_binned_clon.csv", "win_stay"),
    ])
    def test_iti_bins_match(self, experiment_data, condition, filename, metric):
        from mp_analysis.iti_analysis import iti_binned_summary, make_iti_bins

        df, _, params = experiment_data
        ml_path = MATLAB_DIR / filename
        if not ml_path.exists():
            pytest.skip(f"{filename} not found")
        ml_bins = pd.read_csv(ml_path)

        iti_params = params["iti"][metric]
        bin_edges = make_iti_bins(
            iti_params["bin_start_ms"],
            iti_params["bin_step_ms"],
            iti_params["bin_end_ms"],
        )

        cond_df = df[df["condition"] == condition]
        py_bins = iti_binned_summary(
            cond_df, metric, bin_edges,
            min_trials=int(iti_params["min_trials_per_bin"]),
            hierarchical=False, filter_nan_metric=True,
        )

        matched = 0
        for _, mrow in ml_bins.iterrows():
            ml_edge = mrow["right_edge_ms"]
            ml_mean = mrow["mean"]

            py_row = py_bins[
                np.isclose(py_bins["right_edge_ms"], ml_edge, atol=1)
            ]
            if py_row.empty:
                continue

            py_mean = py_row["mean"].iloc[0]
            assert py_mean == pytest.approx(ml_mean, abs=ABS_TOL), (
                f"{metric} {condition} bin {ml_edge}ms: "
                f"Python={py_mean:.6f} vs Matlab={ml_mean:.6f}"
            )
            matched += 1

        assert matched > 0, f"No bins matched for {metric} {condition}"


# ---------------------------------------------------------------------------
# Session lick count validation
# ---------------------------------------------------------------------------


class TestLickCountsValidation:
    """Compare Python session lick counts against Matlab session_lick_counts.csv.

    Matlab computes per-trial LicksTotal and LicksBeforeRew (with global
    outlier replacement), then averages per session.  Python replicates
    this using L/R lick timestamp columns.

    session_lick_counts.csv has no trial-count column, so matching is by
    (rat_id, date) with per-session value comparison to handle cases where
    multiple sessions exist per (rat, date).
    """

    @pytest.fixture(scope="class")
    def lick_data(self, experiment_data):
        """Compute per-trial lick counts and return session-level means.

        Exercises the REAL per-trial counting code
        (:func:`mp_analysis.io._derived._compute_lick_metrics`) rather than a
        reimplementation — this is the path that actually ships, so a
        regression in it (e.g. the no-reward rule) is caught here.  The
        function is called with ``cap_outliers=False`` to get the raw
        per-trial counts, and Matlab's *global* outlier cap is applied below
        (the function's built-in cap is *per-session*, which is a deliberate
        difference; for Matlab reproduction we cap globally).
        """
        from mp_analysis.io._derived import _compute_lick_metrics

        df, _, _ = experiment_data
        df = df.copy()

        # Real per-trial measurement (raw counts; we apply the global cap below).
        raw = _compute_lick_metrics(df, cap_outliers=False)
        df["_licks_total"] = raw["licks_total"].to_numpy()
        df["_licks_before_rew"] = raw["licks_before_reward"].to_numpy()

        # Global outlier replacement matching Matlab (mean + 4*std → replace with mean)
        for col in ("_licks_total", "_licks_before_rew"):
            vals = df[col].dropna()
            mean_v, std_v = vals.mean(), vals.std()
            threshold = mean_v + 4.0 * std_v
            df.loc[df[col] > threshold, col] = mean_v

        sess_means = df.groupby("session_id").agg(
            animal_id=("animal_id", "first"),
            session_date=("session_date", "first"),
            mean_licks_total=("_licks_total", "mean"),
            mean_licks_before_rew=("_licks_before_rew", "mean"),
        ).reset_index()
        return sess_means

    def test_lick_counts_match(self, lick_data):
        """Compare mean_licks_total and mean_licks_before_rew per session."""
        ml_path = MATLAB_DIR / "session_lick_counts.csv"
        if not ml_path.exists():
            pytest.skip("session_lick_counts.csv not found")
        ml = pd.read_csv(ml_path)
        sess_means = lick_data

        # For each Matlab row, find the Python session with the closest values
        # (can't match by trial count since the CSV lacks that column).
        matched = 0
        for _, mrow in ml.iterrows():
            rat, date = mrow["rat_id"], mrow["date"]
            cands = sess_means[
                (sess_means["animal_id"] == rat)
                & (sess_means["session_date"] == date)
            ]
            if cands.empty:
                continue

            # Among all candidate sessions, find one that matches by total licks
            ml_total = mrow["mean_licks_total"]
            ml_before = mrow["mean_licks_before_rew"]
            best = cands.iloc[
                (cands["mean_licks_total"] - ml_total).abs().argsort()[:1].values
            ]
            py_total = float(best["mean_licks_total"].iloc[0])
            py_before = float(best["mean_licks_before_rew"].iloc[0])

            assert py_total == pytest.approx(ml_total, abs=ABS_TOL), (
                f"{rat} {date} mean_licks_total: Python={py_total:.4f} vs Matlab={ml_total:.4f}"
            )
            assert py_before == pytest.approx(ml_before, abs=ABS_TOL), (
                f"{rat} {date} mean_licks_before_rew: Python={py_before:.4f} vs Matlab={ml_before:.4f}"
            )
            matched += 1

        assert matched > 0, "No sessions matched for lick counts"
