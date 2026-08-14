"""Cross-validation tests for trial-binned and time-binned metrics against Matlab.

Tests skip gracefully when data or Matlab reference files are unavailable.

Run:
    pytest tests/test_crossval_binned.py -v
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


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def experiment_data():
    """Load the full clonidine_pilot experiment with WSLS columns."""
    from mp_analysis.catalog import get_analysis_defaults, load_catalog
    from mp_analysis.io import load_experiment
    from mp_analysis.metrics import add_wsls

    catalog = load_catalog(CATALOG_PATH)
    params = get_analysis_defaults(catalog)
    df = load_experiment(DATA_DIR, catalog)
    variant = params["wsls_variant"]
    df = add_wsls(df, variant=variant)

    return df, catalog, params


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _load_matlab_csv(name: str) -> pd.DataFrame | None:
    """Load a Matlab reference CSV, returning None if not found."""
    path = MATLAB_DIR / name
    if not path.exists():
        return None
    return pd.read_csv(path)


def _aggregate_to_condition(ml_df: pd.DataFrame) -> pd.DataFrame:
    """Average per-rat Matlab rows to condition-level means.

    Matlab exports are at Drug × trial_bin/time_bin × Rat_id level.
    Python's compute_*_bin_means already does hierarchical averaging,
    so we average the per-rat Matlab rows to match.
    """
    group_col = "trial_bin" if "trial_bin" in ml_df.columns else "time_bin"
    return (
        ml_df.groupby(["drug", group_col])["mean"]
        .mean()
        .reset_index()
    )


def _check_bins(py_df: pd.DataFrame, ml_agg: pd.DataFrame,
                bin_col: str, label: str) -> int:
    """Compare py_df vs ml_agg row by row; return number of matched bins.

    Uses abs tolerance 1e-9 for all metrics (actual differences are at
    floating-point epsilon ~1e-16 to 1e-11 after Python/Matlab alignment).
    """
    matched = 0
    for _, mrow in ml_agg.iterrows():
        drug = mrow["drug"]
        tbin = int(mrow[bin_col])
        ml_mean = mrow["mean"]

        py_row = py_df[(py_df["condition"] == drug) & (py_df[bin_col] == tbin)]
        if py_row.empty:
            continue

        py_mean = float(py_row["mean"].iloc[0])
        if np.isnan(ml_mean) and np.isnan(py_mean):
            matched += 1
            continue
        assert py_mean == pytest.approx(ml_mean, abs=1e-9), (
            f"{label} {drug} bin {tbin}: "
            f"Python={py_mean:.10f} vs Matlab={ml_mean:.10f}"
        )
        matched += 1
    return matched


# ---------------------------------------------------------------------------
# Trial-binned validation
# ---------------------------------------------------------------------------


class TestTrialBinnedValidation:
    """Compare Python trial-bin means against Matlab trial_binned_*.csv files.

    Matlab exports per-rat rows; we average to condition level before comparing.
    The trial cap (trial_number < max_trial_in_session) matches Matlab's filter.
    """

    @pytest.mark.parametrize("metric,csv_name", [
        ("lose_switch",        "trial_binned_ls.csv"),
        ("response_time",      "trial_binned_response_time.csv"),
        ("win_stay",           "trial_binned_win_stay.csv"),
        ("sampled_both_wells", "trial_binned_sampled_both_wells.csv"),
        ("iti",                "trial_binned_iti.csv"),
    ])
    def test_trial_bin_means_match(self, experiment_data, metric, csv_name):
        from mp_analysis.metrics import compute_trial_bin_means

        df, _, params = experiment_data
        df_cond = df[df["condition"].notna()]

        ml_df = _load_matlab_csv(csv_name)
        if ml_df is None:
            pytest.skip(f"{csv_name} not found")

        max_trial = params.get("max_trial_in_session", 180)
        df_trial = df_cond[df_cond["trial_number"] < max_trial].copy()

        py_tb = compute_trial_bin_means(df_trial, metric, bin_size=20)
        ml_agg = _aggregate_to_condition(ml_df)

        matched = _check_bins(py_tb, ml_agg, "trial_bin", metric)
        assert matched > 0, f"No trial bins matched for metric '{metric}'"


# ---------------------------------------------------------------------------
# Time-binned validation
# ---------------------------------------------------------------------------


class TestTimeBinnedValidation:
    """Compare Python time-bin means against Matlab time_binned_*.csv files.

    Trials where session_elapsed_time == 0 (first trial) are excluded to
    match Matlab's time-binning behaviour.
    """

    @pytest.mark.parametrize("metric", [
        "iti",
        "response_time",
        "sampled_both_wells",
        "win_stay",
    ])
    def test_time_bin_means_match(self, experiment_data, metric):
        from mp_analysis.metrics import compute_time_bin_means

        df, _, params = experiment_data
        df_cond = df[df["condition"].notna()]

        csv_name = f"time_binned_{metric}.csv"
        ml_df = _load_matlab_csv(csv_name)
        if ml_df is None:
            pytest.skip(f"{csv_name} not found")

        bin_seconds = params["time_bin_seconds"]
        max_time_min = params["max_session_time_min"]
        df_time = df_cond[
            (df_cond["session_elapsed_time"] > 0)
            & (df_cond["session_elapsed_time"] / 60 < max_time_min)
        ].copy()

        py_tb = compute_time_bin_means(df_time, metric, bin_seconds=bin_seconds)
        ml_agg = _aggregate_to_condition(ml_df)

        matched = _check_bins(py_tb, ml_agg, "time_bin", metric)
        assert matched > 0, f"No time bins matched for metric '{metric}'"
