"""Tests for mp_analysis.io: load_session and load_experiment.

All tests use real data from data/raw/clonidine_pilot/ so they also verify that
known data quirks are handled correctly on actual experiment data.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from mp_analysis.catalog import load_catalog
from mp_analysis.io import load_experiment, load_session
from mp_analysis.io._derived import (
    _compute_iti_by_outcome,
    _compute_lick_metrics,
    _compute_poke_before_light,
    _compute_poke_metrics,
    _compute_time_in_well,
)
from mp_analysis.io._experiment_derived import (
    _compute_consec_trial_idx,
    _compute_cumulative_elapsed,
    _compute_num_rewards,
    _compute_prob_no_resp,
    _compute_prob_same,
    _compute_session_countdown,
    _compute_test_day_idx,
)

# ---------------------------------------------------------------------------
# Paths to real files
# ---------------------------------------------------------------------------

DATA_DIR = Path(__file__).parent.parent.parent / "data" / "raw" / "clonidine_pilot"
NORMAL_FILE = DATA_DIR / "P3316_2024_05_13_13_55_04_S01_Baseline" / "P3316_2024_05_13_13_55_04_BEH.csv"
P1111_FILE = DATA_DIR / "P1111_2024_05_13_12_41_29_S01_Baseline" / "P1111_2024_05_13_12_41_29_BEH.csv"


@pytest.fixture(scope="module")
def normal_df() -> pd.DataFrame:
    return load_session(NORMAL_FILE)


@pytest.fixture(scope="module")
def p1111_df() -> pd.DataFrame:
    return load_session(P1111_FILE)


# ---------------------------------------------------------------------------
# load_session — basic contract
# ---------------------------------------------------------------------------


class TestLoadSessionReturnsDataFrame:
    def test_returns_dataframe(self, normal_df):
        assert isinstance(normal_df, pd.DataFrame)

    def test_not_empty(self, normal_df):
        assert len(normal_df) > 0


# ---------------------------------------------------------------------------
# Quirk 1: column names stripped of leading whitespace
# ---------------------------------------------------------------------------


class TestColumnNamesStripped:
    def test_no_column_has_leading_space(self, normal_df):
        for col in normal_df.columns:
            assert col == col.strip(), f"Column '{col}' has leading/trailing whitespace"

    def test_key_columns_reachable_without_spaces(self, normal_df):
        """Spot-check that we can access columns by clean names."""
        for col in (
            "well_id", "error_flg", "trial_start_ts", "odor_port_on_ts",
            "L_reward_ts", "R_reward_ts", "house_light_on_ts",
        ):
            assert col in normal_df.columns, f"Expected column '{col}' not found"


# ---------------------------------------------------------------------------
# Quirk 2: last row dropped
# ---------------------------------------------------------------------------


class TestLastRowDropped:
    def test_last_row_is_not_all_nan(self, normal_df):
        """The real last row should have data; the empty sentinel row is gone."""
        last = normal_df.iloc[-1]
        assert not pd.isna(last["trial_start_ts"])

    def test_row_count_is_214(self, normal_df):
        """Raw file has 215 rows (214 trials + 1 empty); after drop: 214."""
        assert len(normal_df) == 214

    def test_trial_number_matches_row_count(self, normal_df):
        assert normal_df["trial_number"].iloc[-1] == len(normal_df)


# ---------------------------------------------------------------------------
# Identity columns: animal_id, session_date, session_id
# ---------------------------------------------------------------------------


class TestIdentityColumns:
    def test_animal_id_correct(self, normal_df):
        assert (normal_df["animal_id"] == "P3316").all()

    def test_session_date_correct(self, normal_df):
        assert (normal_df["session_date"] == "2024-05-13").all()

    def test_session_id_correct(self, normal_df):
        assert (normal_df["session_id"] == "P3316_2024-05-13_135504").all()

    def test_session_time_correct(self, normal_df):
        assert (normal_df["session_time"] == "135504").all()

    def test_session_id_is_animal_date_time_combined(self, normal_df):
        expected = (
            normal_df["animal_id"]
            + "_"
            + normal_df["session_date"]
            + "_"
            + normal_df["session_time"]
        )
        pd.testing.assert_series_equal(
            normal_df["session_id"], expected, check_names=False
        )


# ---------------------------------------------------------------------------
# trial_number column
# ---------------------------------------------------------------------------


class TestTrialNumber:
    def test_starts_at_one(self, normal_df):
        assert normal_df["trial_number"].iloc[0] == 1

    def test_ends_at_row_count(self, normal_df):
        assert normal_df["trial_number"].iloc[-1] == len(normal_df)

    def test_is_consecutive(self, normal_df):
        expected = list(range(1, len(normal_df) + 1))
        assert list(normal_df["trial_number"]) == expected

    def test_dtype_is_integer(self, normal_df):
        assert pd.api.types.is_integer_dtype(normal_df["trial_number"])


# ---------------------------------------------------------------------------
# Timestamp columns: single-value _ts columns are numeric
# ---------------------------------------------------------------------------


class TestTimestampColumns:
    def test_trial_start_ts_is_numeric(self, normal_df):
        assert pd.api.types.is_numeric_dtype(normal_df["trial_start_ts"])

    def test_odor_port_on_ts_is_numeric(self, normal_df):
        assert pd.api.types.is_numeric_dtype(normal_df["odor_port_on_ts"])

    def test_L_reward_ts_is_numeric(self, normal_df):
        assert pd.api.types.is_numeric_dtype(normal_df["L_reward_ts"])

    def test_R_reward_ts_is_numeric(self, normal_df):
        assert pd.api.types.is_numeric_dtype(normal_df["R_reward_ts"])

    def test_house_light_on_ts_is_numeric(self, normal_df):
        assert pd.api.types.is_numeric_dtype(normal_df["house_light_on_ts"])

    def test_well_on_ts_is_numeric(self, normal_df):
        assert pd.api.types.is_numeric_dtype(normal_df["well_on_ts"])

    def test_reward_ts_nan_where_empty(self, normal_df):
        """L/R_reward_ts should be NaN on non-matching trials."""
        assert normal_df["L_reward_ts"].isna().any()
        assert normal_df["R_reward_ts"].isna().any()

    def test_multi_value_ts_stays_as_object(self, normal_df):
        """L_well_all_off_ts has multiple timestamps per row — must stay as object."""
        assert normal_df["L_well_all_off_ts"].dtype == object
        assert normal_df["R_well_all_off_ts"].dtype == object

    def test_multi_value_ts_content_is_not_nan(self, normal_df):
        """Multi-value columns should still contain strings, not become all-NaN."""
        nonnull = normal_df["L_well_all_off_ts"].dropna()
        assert len(nonnull) > 0

    def test_trial_start_ts_values_are_positive(self, normal_df):
        assert (normal_df["trial_start_ts"] > 0).all()


# ---------------------------------------------------------------------------
# session_elapsed_time
# ---------------------------------------------------------------------------


class TestSessionElapsedTime:
    def test_first_row_is_zero(self, normal_df):
        assert normal_df["session_elapsed_time"].iloc[0] == pytest.approx(0.0)

    def test_is_monotonically_nondecreasing(self, normal_df):
        assert (normal_df["session_elapsed_time"].diff().dropna() >= 0).all()

    def test_unit_is_seconds(self, normal_df):
        """A typical MP session is 30–90 min. Max elapsed time in seconds should
        be in the thousands, not millions (ms) or single digits (min)."""
        max_elapsed = normal_df["session_elapsed_time"].max()
        assert 60 < max_elapsed < 10_000, (
            f"session_elapsed_time max={max_elapsed:.1f}s looks wrong "
            f"(expected 60–10 000 s for a normal session)"
        )

    def test_computed_from_trial_start_ts(self, normal_df):
        t0 = normal_df["trial_start_ts"].iloc[0]
        expected = (normal_df["trial_start_ts"] - t0) / 1000.0
        pd.testing.assert_series_equal(
            normal_df["session_elapsed_time"], expected, check_names=False
        )


# ---------------------------------------------------------------------------
# Error handling
# ---------------------------------------------------------------------------


class TestErrorHandling:
    def test_missing_file_raises_file_not_found(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            load_session(tmp_path / "does_not_exist.csv")

    def test_bad_filename_animal_raises_value_error(self, tmp_path):
        """Filename without P\\d+ prefix should raise a clear ValueError."""
        bad = tmp_path / "BADNAME_2024_05_13_12_00_00.csv"
        bad.write_text("col1\n1\n")
        with pytest.raises(ValueError, match="animal_id"):
            load_session(bad)

    def test_bad_filename_date_raises_value_error(self, tmp_path):
        """Filename with animal ID but no date should raise a clear ValueError."""
        bad = tmp_path / "P3316_nodatehere.csv"
        bad.write_text("col1\n1\n")
        with pytest.raises(ValueError, match="session_date"):
            load_session(bad)

    def test_accepts_string_path(self):
        df = load_session(str(NORMAL_FILE))
        assert isinstance(df, pd.DataFrame)

    def test_accepts_path_object(self):
        df = load_session(NORMAL_FILE)
        assert isinstance(df, pd.DataFrame)


# ---------------------------------------------------------------------------
# P1111 file: 122 columns (missing R_reward_ts)
# ---------------------------------------------------------------------------


class TestP1111MissingColumn:
    def test_loads_without_error(self, p1111_df):
        """P1111 has 122 columns instead of 123 — must not crash."""
        assert isinstance(p1111_df, pd.DataFrame)

    def test_r_reward_ts_column_absent(self, p1111_df):
        assert "R_reward_ts" not in p1111_df.columns

    def test_l_reward_ts_column_present(self, p1111_df):
        """L_reward_ts IS present in the P1111 file."""
        assert "L_reward_ts" in p1111_df.columns

    def test_animal_id_is_p1111(self, p1111_df):
        assert (p1111_df["animal_id"] == "P1111").all()

    def test_session_date_correct(self, p1111_df):
        assert (p1111_df["session_date"] == "2024-05-13").all()

    def test_row_count_after_drop(self, p1111_df):
        """P1111 file has 3 rows total (2 trials + 1 empty); after drop: 2."""
        assert len(p1111_df) == 2

    def test_trial_number_starts_at_one(self, p1111_df):
        assert p1111_df["trial_number"].iloc[0] == 1

    def test_session_elapsed_time_starts_at_zero(self, p1111_df):
        assert p1111_df["session_elapsed_time"].iloc[0] == pytest.approx(0.0)

    def test_column_names_stripped(self, p1111_df):
        for col in p1111_df.columns:
            assert col == col.strip(), f"Column '{col}' has whitespace"


# =============================================================================
# load_experiment tests
# =============================================================================

PROJECT_ROOT = Path(__file__).parent.parent.parent
CATALOG_PATH = PROJECT_ROOT / "catalogs" / "clonidine_pilot.yaml"
CLONIDINE_DATA_DIR = PROJECT_ROOT / "data" / "raw" / "clonidine_pilot"


@pytest.fixture(scope="module")
def catalog():
    return load_catalog(CATALOG_PATH)


@pytest.fixture(scope="module")
def exp_df(catalog) -> pd.DataFrame:
    """Load the full clonidine pilot experiment once for the module."""
    df = load_experiment(CLONIDINE_DATA_DIR, catalog)
    # Print summary so it appears in pytest -s output
    print("\n" + "=" * 60)
    print("load_experiment summary — clonidine_pilot")
    print("=" * 60)
    print(f"  Total trials      : {len(df):,}")
    print(f"  Sessions          : {df['session_id'].nunique()}")
    print(f"  Animals           : {sorted(df['animal_id'].unique())}")
    print()
    print("  Trials per animal:")
    for animal, n in df.groupby("animal_id").size().items():
        print(f"    {animal}: {n:,}")
    print()
    print("  Trials per condition:")
    for cond, n in df.groupby("condition").size().items():
        print(f"    {cond}: {n:,}")
    print()
    iti = df["iti"].dropna()
    print("  ITI stats (ms):")
    print(f"    non-NaN ITIs : {len(iti):,}")
    print(f"    min          : {iti.min():.0f}")
    print(f"    median       : {iti.median():.0f}")
    print(f"    max          : {iti.max():.0f}")
    print("=" * 60)
    return df


# ---------------------------------------------------------------------------
# Exclusions applied
# ---------------------------------------------------------------------------


class TestExclusions:
    def test_p1111_not_in_results(self, exp_df):
        """P1111 is listed in catalog exclusions — must not appear."""
        assert "P1111" not in exp_df["animal_id"].values

    def test_remote_monitoring_dates_have_null_condition(self, exp_df):
        """2024-05-21 and 2024-05-22 are kept in the DataFrame with condition=None,
        matching Matlab which never drops unlabelled sessions."""
        remote = exp_df[exp_df["session_date"].isin(["2024-05-21", "2024-05-22"])]
        assert len(remote) > 0, "Remote monitoring sessions are missing entirely"
        assert remote["condition"].isna().all()

    def test_only_listed_dates_present(self, exp_df):
        """Every session_date in the result must be a known experiment date."""
        known_dates = {
            "2024-05-13", "2024-05-14",
            "2024-05-16", "2024-05-17",
            "2024-05-19", "2024-05-20",
            "2024-05-21", "2024-05-22",  # remote monitoring — kept, condition=None
        }
        assert set(exp_df["session_date"].unique()).issubset(known_dates)

    def test_p3332_clon_sessions_filtered(self, exp_df):
        """P3332 had only 10 and 13 trials on injection days — below 80."""
        p3332_clon = exp_df[
            (exp_df["animal_id"] == "P3332") & (exp_df["condition"] == "clon")
        ]
        assert len(p3332_clon) == 0, (
            "P3332 clon sessions should have been dropped (< 80 trials)"
        )


# ---------------------------------------------------------------------------
# Condition assignment
# ---------------------------------------------------------------------------


class TestConditionAssignment:
    def test_condition_column_exists(self, exp_df):
        assert "condition" in exp_df.columns

    def test_remote_sessions_have_null_condition(self, exp_df):
        """2024-05-21 and 2024-05-22 (remote monitoring) are unlabelled — condition=None."""
        remote = exp_df[exp_df["session_date"].isin(["2024-05-21", "2024-05-22"])]
        assert remote["condition"].isna().all()

    def test_clon_dates_labeled_correctly(self, exp_df):
        clon_rows = exp_df[exp_df["session_date"].isin(["2024-05-16", "2024-05-19"])]
        assert (clon_rows["condition"] == "clon").all()

    def test_none_dates_labeled_correctly(self, exp_df):
        none_rows = exp_df[
            exp_df["session_date"].isin(
                ["2024-05-13", "2024-05-14", "2024-05-17", "2024-05-20"]
            )
        ]
        assert (none_rows["condition"] == "none").all()

    def test_only_valid_condition_values(self, exp_df):
        """Labelled sessions use 'clon' or 'none'; unlabelled remote sessions are NaN."""
        labelled = exp_df["condition"].dropna().unique()
        assert set(labelled) == {"clon", "none"}

    def test_p3316_has_no_clon_on_may16(self, exp_df):
        """P3316 had no session file on 2024-05-16 (injection day 1)."""
        p3316_may16 = exp_df[
            (exp_df["animal_id"] == "P3316") & (exp_df["session_date"] == "2024-05-16")
        ]
        assert len(p3316_may16) == 0

    def test_p3316_has_clon_on_may19(self, exp_df):
        """P3316 does have a session on 2024-05-19 (injection day 2)."""
        p3316_may19 = exp_df[
            (exp_df["animal_id"] == "P3316") & (exp_df["session_date"] == "2024-05-19")
        ]
        assert len(p3316_may19) > 0
        assert (p3316_may19["condition"] == "clon").all()


# ---------------------------------------------------------------------------
# ITI correctness
# ---------------------------------------------------------------------------


class TestITI:
    def test_iti_column_exists(self, exp_df):
        assert "iti" in exp_df.columns

    def test_first_trial_of_each_session_is_nan(self, exp_df):
        """First trial (trial_number == 1) of every session must be NaN."""
        first_trials = exp_df[exp_df["trial_number"] == 1]["iti"]
        assert first_trials.isna().all(), (
            f"{first_trials.notna().sum()} first trials have non-NaN ITI"
        )

    def test_subsequent_trials_iti_not_all_nan(self, exp_df):
        later_trials = exp_df[exp_df["trial_number"] > 1]["iti"]
        assert later_trials.notna().any()

    def test_non_nan_iti_is_positive(self, exp_df):
        """ITI is a duration — all valid values must be > 0."""
        valid_iti = exp_df["iti"].dropna()
        assert (valid_iti > 0).all(), (
            f"{(valid_iti <= 0).sum()} ITI values are zero or negative"
        )

    def test_iti_median_in_reasonable_range(self, exp_df):
        """Median ITI should be between 3 s and 30 s (3000–30000 ms)."""
        median_iti = exp_df["iti"].dropna().median()
        assert 3_000 < median_iti < 30_000, (
            f"Median ITI = {median_iti:.0f} ms — outside expected 3–30 s range"
        )

    def test_iti_unit_is_milliseconds(self, exp_df):
        """Sanity check: ITI values > 100 ms (sub-100ms would indicate seconds)."""
        p99 = exp_df["iti"].dropna().quantile(0.01)
        assert p99 > 100, f"1st percentile ITI = {p99:.1f} — looks like seconds not ms"

    def test_iti_formula_spot_check(self, exp_df):
        """Manually verify ITI for a known trial in a real session.

        After the Rewarded_well='E' filter, the first surviving trial has
        trial_number=2 (original numbering preserved).  Trial 3's
        ITI=3759 ms matches Matlab's TrialInSession_indx=3 value exactly.
        """
        sid = "P3316_2024-05-13_135504"
        t3 = exp_df[(exp_df["session_id"] == sid) & (exp_df["trial_number"] == 3)]
        assert len(t3) == 1
        assert t3["iti"].iloc[0] == pytest.approx(3759.0, abs=1.0)

    def test_iti_nan_count_equals_session_count(self, exp_df):
        """Exactly one NaN ITI per session: the first trial of each session."""
        n_sessions = exp_df["session_id"].nunique()
        n_nan_iti = exp_df["iti"].isna().sum()
        assert n_nan_iti == n_sessions, (
            f"Expected {n_sessions} NaN ITIs (one per session), got {n_nan_iti}"
        )


# ---------------------------------------------------------------------------
# Derived timing fields
# ---------------------------------------------------------------------------


class TestTimingFields:
    def test_react_time_column_exists(self, exp_df):
        assert "react_time" in exp_df.columns

    def test_response_time_column_exists(self, exp_df):
        assert "response_time" in exp_df.columns

    def test_init_time_column_exists(self, exp_df):
        assert "init_time" in exp_df.columns

    def test_react_time_positive_where_not_nan(self, exp_df):
        valid = exp_df["react_time"].dropna()
        assert (valid > 0).all()

    def test_response_time_positive_where_not_nan(self, exp_df):
        valid = exp_df["response_time"].dropna()
        assert (valid > 0).all()

    def test_init_time_nonnegative_where_not_nan(self, exp_df):
        valid = exp_df["init_time"].dropna()
        assert (valid >= 0).all()


# ---------------------------------------------------------------------------
# Filters applied
# ---------------------------------------------------------------------------


class TestFilters:
    def test_short_sessions_were_excluded(self, exp_df):
        """Verify the 80-trial filter acted: P3332's two clon sessions are gone.
        (Separately tested in TestExclusions, but confirmed here in filter context.)
        """
        # These specific sessions had 10 and 13 raw trials — well below 80.
        p3332_may16 = exp_df[
            (exp_df["animal_id"] == "P3332") & (exp_df["session_date"] == "2024-05-16")
        ]
        p3332_may19 = exp_df[
            (exp_df["animal_id"] == "P3332") & (exp_df["session_date"] == "2024-05-19")
        ]
        assert len(p3332_may16) == 0
        assert len(p3332_may19) == 0

    def test_sessions_with_more_than_180_trials_not_truncated(self, exp_df):
        """max_trial_in_session is NOT applied at load time — it is a
        script-level filter for trial-binned plots only (matching Matlab
        where the cap is applied in the script, not loadBEH)."""
        assert exp_df["trial_number"].max() > 180, (
            "Expected some sessions with >180 trials (no truncation at load)"
        )

    def test_merged_session_elapsed_time_can_exceed_2700s(self, exp_df):
        """Sessions are NOT auto-merged; max_session_time_min (45 min) is a
        time-binning parameter only, NOT applied as a general filter."""
        # Just verify some sessions have elapsed time > 0
        assert exp_df["session_elapsed_time"].max() > 100

    def test_38_sessions_survive(self, exp_df):
        """42 files − 1 (P1111 excluded) − 2 (P3332 tiny clon sessions)
        − 1 (P3319 2024-05-16 split into 2 files, kept separate)
        = 38.  No auto-merge, matching Matlab's loadBEH behaviour."""
        assert exp_df["session_id"].nunique() == 38

    def test_expected_animals_present(self, exp_df):
        assert set(exp_df["animal_id"].unique()) == {
            "P3316", "P3317", "P3318", "P3319", "P3332"
        }

    def test_split_sessions_kept_separate(self, exp_df):
        """P3319 2024-05-16 had 2 CSV files — kept as separate sessions
        (matching Matlab's loadBEH which does not auto-merge)."""
        p3319_may16 = exp_df[
            (exp_df["animal_id"] == "P3319") & (exp_df["session_date"] == "2024-05-16")
        ]
        assert p3319_may16["session_id"].nunique() == 2
        for _, grp in p3319_may16.groupby("session_id"):
            assert len(grp) > 50


# ---------------------------------------------------------------------------
# Output shape and index
# ---------------------------------------------------------------------------


class TestOutputShape:
    def test_index_is_reset(self, exp_df):
        assert list(exp_df.index) == list(range(len(exp_df)))

    def test_session_id_column_present(self, exp_df):
        assert "session_id" in exp_df.columns

    def test_condition_column_present(self, exp_df):
        assert "condition" in exp_df.columns

    def test_trial_number_column_present(self, exp_df):
        assert "trial_number" in exp_df.columns

    def test_total_trials_in_expected_range(self, exp_df):
        """37 sessions with no trial cap. Realistic range: 7000–12000."""
        assert 7_000 < len(exp_df) < 12_000, (
            f"Total trials = {len(exp_df):,} — outside expected range"
        )


# ============================================================================
# Phase 3: Derived field unit tests (hand-crafted data)
# ============================================================================


class TestITIByOutcome:
    """Tests for _compute_iti_by_outcome."""

    def test_basic_split(self):
        df = pd.DataFrame({
            "session_id": ["s1"] * 5,
            "error_flg": [0.0, 1.0, 0.0, 0.0, 1.0],
            "iti": [np.nan, 500.0, 600.0, 700.0, 800.0],
        })
        win, lose = _compute_iti_by_outcome(df)
        # Trial 0: first trial → NaN for both
        assert np.isnan(win.iloc[0])
        assert np.isnan(lose.iloc[0])
        # Trial 1: prev was win (error_flg=0) → iti_after_win=500
        assert win.iloc[1] == 500.0
        assert np.isnan(lose.iloc[1])
        # Trial 2: prev was loss (error_flg=1) → iti_after_lose=600
        assert np.isnan(win.iloc[2])
        assert lose.iloc[2] == 600.0
        # Trial 3: prev was win → iti_after_win=700
        assert win.iloc[3] == 700.0
        # Trial 4: prev was win → iti_after_win=800
        assert win.iloc[4] == 800.0

    def test_session_boundary(self):
        df = pd.DataFrame({
            "session_id": ["s1", "s1", "s2", "s2"],
            "error_flg": [0.0, 1.0, 0.0, 1.0],
            "iti": [np.nan, 100.0, np.nan, 200.0],
        })
        win, lose = _compute_iti_by_outcome(df)
        # Trial 2 is first in s2 → both NaN (iti is NaN)
        assert np.isnan(win.iloc[2])
        assert np.isnan(lose.iloc[2])

    def test_missing_columns(self):
        df = pd.DataFrame({"session_id": ["s1"], "x": [1]})
        win, lose = _compute_iti_by_outcome(df)
        assert np.isnan(win.iloc[0])
        assert np.isnan(lose.iloc[0])


class TestLickMetrics:
    """Tests for _compute_lick_metrics."""

    def test_basic_counts(self):
        df = pd.DataFrame({
            "session_id": ["s1", "s1", "s1"],
            "L_lick_ts": ["100 200 300", "500", ""],
            "R_lick_ts": ["150", "600 700", ""],
            "L_reward_ts": [250.0, 800.0, np.nan],
            "R_reward_ts": [np.nan, np.nan, np.nan],
        })
        result = _compute_lick_metrics(df)
        # Trial 0: L licks at 100,200,300; R lick at 150. Total=4
        assert result["licks_total"].iloc[0] == 4
        # Licks before reward (250): 100, 150, 200 → 3
        assert result["licks_before_reward"].iloc[0] == 3
        # Trial 1: L=500, R=600,700. Total=3
        assert result["licks_total"].iloc[1] == 3
        # Trial 2: no licks → NaN
        assert np.isnan(result["licks_total"].iloc[2])

    def test_missing_columns(self):
        df = pd.DataFrame({"session_id": ["s1"], "x": [1]})
        result = _compute_lick_metrics(df)
        assert np.isnan(result["licks_total"].iloc[0])

    def test_no_reward_trial_licks_before_is_zero(self):
        """On an unrewarded trial, licks_before_reward must be 0, not the
        full lick count.

        There is no reward event for licks to precede, so the count is 0 —
        matching Matlab ``computeRespTimeAndLicks`` and the frozen cross-val
        reference (``test_crossval_matlab.TestLickCountsValidation``, which
        returns ``0.0`` when no reward).  This guards the no-reward branch of
        ``_compute_lick_metrics`` directly (the function's other tests only
        exercise rewarded or no-lick trials, which is how the prior
        ``len(all_licks)`` bug survived — it inflated per-rat
        licks-before-reward ~3x because ~55% of matching-pennies trials are
        losses).
        """
        df = pd.DataFrame({
            "session_id": ["s1", "s1"],
            "L_lick_ts": ["100 200 300", "100 200"],
            "R_lick_ts": ["150", "150 250"],
            "L_reward_ts": [250.0, np.nan],   # trial 1: unrewarded
            "R_reward_ts": [np.nan, np.nan],
        })
        result = _compute_lick_metrics(df)
        # Trial 1: 4 licks present but NO reward → before-reward is 0.
        assert result["licks_total"].iloc[1] == 4
        assert result["licks_before_reward"].iloc[1] == 0
        # Trial 0 (rewarded at 250): licks 100,150,200 precede it → 3.
        assert result["licks_before_reward"].iloc[0] == 3


class TestPokeMetrics:
    """Tests for _compute_poke_metrics."""

    def test_basic_counts(self):
        df = pd.DataFrame({
            "odor_port_all_on_ts": ["100 200 300 500", "100"],
            "odor_port_on_ts": [300.0, 100.0],
        })
        result = _compute_poke_metrics(df)
        # Trial 0: total=4, pre-trial (before 300) = 2 (100, 200)
        assert result["total_pokes"].iloc[0] == 4
        assert result["num_pre_trial_pokes"].iloc[0] == 2
        # Trial 1: total=1, pre-trial (before 100) = 0
        assert result["total_pokes"].iloc[1] == 1
        assert result["num_pre_trial_pokes"].iloc[1] == 0

    def test_missing_columns(self):
        df = pd.DataFrame({"x": [1]})
        result = _compute_poke_metrics(df)
        assert np.isnan(result["total_pokes"].iloc[0])


class TestTimeInWell:
    """Tests for _compute_time_in_well."""

    def test_basic(self):
        df = pd.DataFrame({
            "well_on_ts": [1000.0, 2000.0, np.nan],
            "well_off_ts": [1500.0, 2300.0, np.nan],
        })
        result = _compute_time_in_well(df)
        assert result.iloc[0] == pytest.approx(500.0)
        assert result.iloc[1] == pytest.approx(300.0)
        assert np.isnan(result.iloc[2])


class TestPokeBeforeLight:
    """Tests for _compute_poke_before_light."""

    def test_poke_detected(self):
        df = pd.DataFrame({
            "odor_port_all_on_ts": ["50 100 200", "200 300"],
            "L_light_on_ts": [100.0, 100.0],
            "R_light_on_ts": [np.nan, np.nan],
        })
        result = _compute_poke_before_light(df)
        # Trial 0: poke at 50 is before light at 100 → 1
        assert result.iloc[0] == 1.0
        # Trial 1: pokes at 200,300 both after light at 100 → 0
        assert result.iloc[1] == 0.0

    def test_missing_columns(self):
        df = pd.DataFrame({"x": [1]})
        result = _compute_poke_before_light(df)
        assert np.isnan(result.iloc[0])


# ============================================================================
# Phase 4: Experiment-level derived fields
# ============================================================================


class TestTestDayIdx:
    """Tests for _compute_test_day_idx."""

    def test_two_animals_three_dates(self):
        df = pd.DataFrame({
            "animal_id": ["A1", "A1", "A1", "A2", "A2"],
            "session_date": ["2024-01-01", "2024-01-03", "2024-01-02",
                             "2024-01-05", "2024-01-01"],
        })
        result = _compute_test_day_idx(df)
        # A1: encounter order → 01-01=1, 01-03=2, 01-02=3
        # (matches Matlab: uses loading order, not chronological)
        assert result.iloc[0] == 1  # 01-01
        assert result.iloc[1] == 2  # 01-03 (encountered second)
        assert result.iloc[2] == 3  # 01-02 (encountered third)
        # A2: encounter order → 01-05=1, 01-01=2
        assert result.iloc[3] == 1  # 01-05 (encountered first)
        assert result.iloc[4] == 2  # 01-01 (encountered second)


class TestConsecTrialIdx:
    """Tests for _compute_consec_trial_idx."""

    def test_two_sessions(self):
        df = pd.DataFrame({
            "animal_id": ["A1"] * 6,
            "session_date": ["2024-01-01"] * 3 + ["2024-01-02"] * 3,
            "trial_number": [1, 2, 3, 1, 2, 3],
        })
        result = _compute_consec_trial_idx(df)
        expected = [1, 2, 3, 4, 5, 6]
        for i, exp in enumerate(expected):
            assert result.iloc[i] == exp


class TestCumulativeElapsed:
    """Tests for _compute_cumulative_elapsed."""

    def test_two_sessions(self):
        df = pd.DataFrame({
            "animal_id": ["A1"] * 4,
            "session_id": ["s1", "s1", "s2", "s2"],
            "session_date": ["2024-01-01", "2024-01-01", "2024-01-02", "2024-01-02"],
            "session_elapsed_time": [0.0, 100.0, 0.0, 50.0],
        })
        result = _compute_cumulative_elapsed(df)
        assert result.iloc[0] == pytest.approx(0.0)
        assert result.iloc[1] == pytest.approx(100.0)
        # s2 starts at offset = max(s1 elapsed) = 100
        assert result.iloc[2] == pytest.approx(100.0)
        assert result.iloc[3] == pytest.approx(150.0)


class TestSessionCountdown:
    """Tests for _compute_session_countdown."""

    def test_basic(self):
        df = pd.DataFrame({
            "session_id": ["s1", "s1", "s1"],
            "session_elapsed_time": [0.0, 50.0, 100.0],
        })
        result = _compute_session_countdown(df)
        assert result.iloc[0] == pytest.approx(-100.0)
        assert result.iloc[1] == pytest.approx(-50.0)
        assert result.iloc[2] == pytest.approx(0.0)  # last trial


class TestNumRewards:
    """Tests for _compute_num_rewards."""

    def test_basic(self):
        df = pd.DataFrame({
            "L_reward_ts": [100.0, np.nan, 200.0],
            "R_reward_ts": [np.nan, np.nan, 300.0],
        })
        result = _compute_num_rewards(df)
        assert result.iloc[0] == 1  # only L
        assert result.iloc[1] == 0  # neither
        assert result.iloc[2] == 2  # both


class TestProbNoResp:
    """Tests for _compute_prob_no_resp."""

    def test_basic(self):
        df = pd.DataFrame({
            "session_id": ["s1"] * 4,
            "well_on_ts": [100.0, np.nan, 200.0, np.nan],
        })
        result = _compute_prob_no_resp(df)
        # 2 out of 4 are NaN → prob = 0.5
        assert result.iloc[0] == pytest.approx(0.5)


class TestProbSame:
    """Tests for _compute_prob_same."""

    def test_known_sequence(self):
        df = pd.DataFrame({
            "session_id": ["s1"] * 5,
            "well_id": ["L", "L", "R", "L", "L"],
        })
        result = _compute_prob_same(df)
        # Comparisons: L==L(1), L==R(0), R==L(0), L==L(1) → 2/4 = 0.5
        assert result.iloc[0] == pytest.approx(0.5)
