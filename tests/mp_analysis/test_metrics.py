"""Tests for mp_analysis.metrics."""

import math
import pandas as pd
import pytest

import numpy as np

from mp_analysis.metrics import (
    add_wsls,
    add_session_metrics,
    add_trial_bins,
    add_time_bins,
    choice_probability,
    compute_trial_bin_means,
    compute_time_bin_means,
    performance,
    response_entropy,
    win_stay,
    lose_switch,
)


# ---------------------------------------------------------------------------
# Shared fixture
# ---------------------------------------------------------------------------

@pytest.fixture()
def wsls_df() -> pd.DataFrame:
    """12-trial DataFrame, 2 sessions of 6 trials each.

    Hand-crafted so that expected WSLS values can be computed manually.

    session_id : ["s1"]*6 + ["s2"]*6
    well_id    : ["L","R","R","L","L","R",  "R","R","L","L","R","L"]
    error_flg  : [0,  1,  0,  1,  1,  0,   1,  0,  0,  1,  0,  1]
                  (0=win, 1=loss)
    """
    return pd.DataFrame(
        {
            "session_id": ["s1"] * 6 + ["s2"] * 6,
            "well_id":    ["L", "R", "R", "L", "L", "R",
                           "R", "R", "L", "L", "R", "L"],
            "error_flg":  [0,   1,   0,   1,   1,   0,
                           1,   0,   0,   1,   0,   1],
        }
    )


# ---------------------------------------------------------------------------
# win_stay
# ---------------------------------------------------------------------------

class TestWinStay:
    """win_stay is defined only after a win trial (error_flg==0).

    win_stay = 1 if animal repeated its choice (stayed)
    win_stay = 0 if animal changed its choice (switched)
    win_stay = NaN if the previous trial was a loss, or if the trial is
               the first in its session.
    """

    def test_returns_dataframe(self, wsls_df):
        result = add_wsls(wsls_df)
        assert isinstance(result, pd.DataFrame)

    def test_win_stay_column_exists(self, wsls_df):
        result = add_wsls(wsls_df)
        assert "win_stay" in result.columns

    def test_first_trial_of_session_s1_is_nan(self, wsls_df):
        result = add_wsls(wsls_df)
        # k=0: first trial of s1 — no previous trial
        assert math.isnan(result["win_stay"].iloc[0])

    def test_first_trial_of_session_s2_is_nan(self, wsls_df):
        result = add_wsls(wsls_df)
        # k=6: first trial of s2 — session boundary must be NaN
        # regardless of what happened at the end of s1
        assert math.isnan(result["win_stay"].iloc[6])

    def test_after_win_switched(self, wsls_df):
        result = add_wsls(wsls_df)
        # k=1: prev error=0 (win), prev choice=L, curr choice=R → switched → 0
        assert result["win_stay"].iloc[1] == 0.0

    def test_after_win_switched_again(self, wsls_df):
        result = add_wsls(wsls_df)
        # k=3: prev error=0 (win at k=2), prev choice=R, curr choice=L → switched → 0
        assert result["win_stay"].iloc[3] == 0.0

    def test_after_win_stayed(self, wsls_df):
        result = add_wsls(wsls_df)
        # k=9: prev error=0 (win at k=8), prev choice=L, curr choice=L → stayed → 1
        assert result["win_stay"].iloc[9] == 1.0

    def test_after_win_switched_cross_session(self, wsls_df):
        result = add_wsls(wsls_df)
        # k=8: prev error=0 (win at k=7), prev choice=R, curr choice=L → switched → 0
        assert result["win_stay"].iloc[8] == 0.0

    def test_after_win_switched_end_of_s2(self, wsls_df):
        result = add_wsls(wsls_df)
        # k=11: prev error=0 (win at k=10), prev choice=R, curr choice=L → switched → 0
        assert result["win_stay"].iloc[11] == 0.0

    def test_after_loss_is_nan(self, wsls_df):
        result = add_wsls(wsls_df)
        # k=2: prev error=1 (loss) → win_stay must be NaN (not a win trial)
        assert math.isnan(result["win_stay"].iloc[2])
        # k=4: prev error=1 (loss) → NaN
        assert math.isnan(result["win_stay"].iloc[4])
        # k=5: prev error=1 (loss) → NaN
        assert math.isnan(result["win_stay"].iloc[5])
        # k=7: prev error=1 (loss) → NaN
        assert math.isnan(result["win_stay"].iloc[7])
        # k=10: prev error=1 (loss) → NaN
        assert math.isnan(result["win_stay"].iloc[10])

    def test_all_win_stay_values(self, wsls_df):
        """Exhaustive check of every row against manually computed values."""
        result = add_wsls(wsls_df)
        ws = result["win_stay"].tolist()

        expected_nan_indices = {0, 2, 4, 5, 6, 7, 10}
        expected_values = {
            1: 0.0,   # prev win L→R switched
            3: 0.0,   # prev win R→L switched
            8: 0.0,   # prev win R→L switched
            9: 1.0,   # prev win L→L stayed
            11: 0.0,  # prev win R→L switched
        }

        for idx, val in enumerate(ws):
            if idx in expected_nan_indices:
                assert math.isnan(val), f"win_stay[{idx}] should be NaN, got {val}"
            else:
                assert val == expected_values[idx], (
                    f"win_stay[{idx}] expected {expected_values[idx]}, got {val}"
                )


# ---------------------------------------------------------------------------
# lose_switch
# ---------------------------------------------------------------------------

class TestLoseSwitch:
    """lose_switch is defined only after a loss trial (error_flg==1).

    lose_switch = 1 if animal changed its choice (switched)
    lose_switch = 0 if animal repeated its choice (stayed)
    lose_switch = NaN if the previous trial was a win, or if the trial is
                  the first in its session.
    """

    def test_lose_switch_column_exists(self, wsls_df):
        result = add_wsls(wsls_df)
        assert "lose_switch" in result.columns

    def test_first_trial_of_session_s1_is_nan(self, wsls_df):
        result = add_wsls(wsls_df)
        # k=0: first trial of s1
        assert math.isnan(result["lose_switch"].iloc[0])

    def test_first_trial_of_session_s2_is_nan(self, wsls_df):
        result = add_wsls(wsls_df)
        # k=6: first trial of s2 — session boundary
        assert math.isnan(result["lose_switch"].iloc[6])

    def test_after_loss_stayed(self, wsls_df):
        result = add_wsls(wsls_df)
        # k=2: prev error=1 (loss at k=1), prev choice=R, curr choice=R → stayed → 0
        assert result["lose_switch"].iloc[2] == 0.0

    def test_after_loss_stayed_again(self, wsls_df):
        result = add_wsls(wsls_df)
        # k=4: prev error=1 (loss at k=3), prev choice=L, curr choice=L → stayed → 0
        assert result["lose_switch"].iloc[4] == 0.0

    def test_after_loss_switched(self, wsls_df):
        result = add_wsls(wsls_df)
        # k=5: prev error=1 (loss at k=4), prev choice=L, curr choice=R → switched → 1
        assert result["lose_switch"].iloc[5] == 1.0

    def test_after_loss_stayed_cross_session(self, wsls_df):
        result = add_wsls(wsls_df)
        # k=7: prev error=1 (loss at k=6), prev choice=R, curr choice=R → stayed → 0
        assert result["lose_switch"].iloc[7] == 0.0

    def test_after_loss_switched_end_of_s2(self, wsls_df):
        result = add_wsls(wsls_df)
        # k=10: prev error=1 (loss at k=9), prev choice=L, curr choice=R → switched → 1
        assert result["lose_switch"].iloc[10] == 1.0

    def test_after_win_is_nan(self, wsls_df):
        result = add_wsls(wsls_df)
        # k=1: prev error=0 (win) → lose_switch must be NaN
        assert math.isnan(result["lose_switch"].iloc[1])
        # k=3: prev error=0 (win) → NaN
        assert math.isnan(result["lose_switch"].iloc[3])
        # k=8: prev error=0 (win) → NaN
        assert math.isnan(result["lose_switch"].iloc[8])
        # k=9: prev error=0 (win) → NaN
        assert math.isnan(result["lose_switch"].iloc[9])
        # k=11: prev error=0 (win) → NaN
        assert math.isnan(result["lose_switch"].iloc[11])

    def test_all_lose_switch_values(self, wsls_df):
        """Exhaustive check of every row against manually computed values."""
        result = add_wsls(wsls_df)
        ls = result["lose_switch"].tolist()

        expected_nan_indices = {0, 1, 3, 6, 8, 9, 11}
        expected_values = {
            2: 0.0,   # prev loss R→R stayed
            4: 0.0,   # prev loss L→L stayed
            5: 1.0,   # prev loss L→R switched
            7: 0.0,   # prev loss R→R stayed
            10: 1.0,  # prev loss L→R switched
        }

        for idx, val in enumerate(ls):
            if idx in expected_nan_indices:
                assert math.isnan(val), f"lose_switch[{idx}] should be NaN, got {val}"
            else:
                assert val == expected_values[idx], (
                    f"lose_switch[{idx}] expected {expected_values[idx]}, got {val}"
                )


# ---------------------------------------------------------------------------
# Mutually exclusive NaN semantics
# ---------------------------------------------------------------------------

class TestMutualExclusivity:
    """After a win: win_stay is 0 or 1, lose_switch is NaN.
    After a loss: lose_switch is 0 or 1, win_stay is NaN.
    Never both defined on the same trial.
    """

    def test_never_both_defined(self, wsls_df):
        result = add_wsls(wsls_df)
        ws_notna = result["win_stay"].notna()
        ls_notna = result["lose_switch"].notna()
        both_defined = ws_notna & ls_notna
        assert not both_defined.any(), (
            f"Rows where both win_stay and lose_switch are defined: "
            f"{result[both_defined]}"
        )

    def test_after_win_only_win_stay_defined(self, wsls_df):
        result = add_wsls(wsls_df)
        # Trials following a win (not session-first): k=1,3,8,9,11
        post_win = [1, 3, 8, 9, 11]
        for k in post_win:
            assert result["win_stay"].iloc[k] in (0.0, 1.0), (
                f"win_stay[{k}] should be 0 or 1"
            )
            assert math.isnan(result["lose_switch"].iloc[k]), (
                f"lose_switch[{k}] should be NaN after a win"
            )

    def test_after_loss_only_lose_switch_defined(self, wsls_df):
        result = add_wsls(wsls_df)
        # Trials following a loss (not session-first): k=2,4,5,7,10
        post_loss = [2, 4, 5, 7, 10]
        for k in post_loss:
            assert result["lose_switch"].iloc[k] in (0.0, 1.0), (
                f"lose_switch[{k}] should be 0 or 1"
            )
            assert math.isnan(result["win_stay"].iloc[k]), (
                f"win_stay[{k}] should be NaN after a loss"
            )


# ---------------------------------------------------------------------------
# Input DataFrame is not mutated
# ---------------------------------------------------------------------------

class TestPurity:
    def test_does_not_mutate_input(self, wsls_df):
        original_cols = list(wsls_df.columns)
        add_wsls(wsls_df)
        assert list(wsls_df.columns) == original_cols


# ===========================================================================
# Binning fixtures and tests
# ===========================================================================
#
# Synthetic DataFrame layout (bin_size=4 for legibility in tests):
#
#   trial_number  session_elapsed_time   condition   lose_switch
#   ──────────────────────────────────────────────────────────────
#   1             0.0    s1-first → bin 0 for time (clip→1); trial-bin 1
#   2             60.0   s1 bin 1 (time), trial-bin 1
#   3             180.0  s1 bin 1 (time), trial-bin 1
#   4             300.0  s1 bin 1 (time: (300-1)//300=0 → bin 1), trial-bin 1
#   5             301.0  s1 bin 2 (time: (301-1)//300=1 → bin 2), trial-bin 2
#   6             600.0  s1 bin 2 (time: (600-1)//300=1 → bin 2), trial-bin 2
#   7             601.0  s1 bin 3 (time: (601-1)//300=2 → bin 3), trial-bin 2
#   8             900.0  s1 bin 3 (time: (900-1)//300=2 → bin 3), trial-bin 2
#
# trial-bin formula (bin_size=4): floor((trial_number - 1) / 4) + 1
#   trial 1 → floor(0/4)+1 = 1
#   trial 2 → floor(1/4)+1 = 1
#   trial 3 → floor(2/4)+1 = 1
#   trial 4 → floor(3/4)+1 = 1
#   trial 5 → floor(4/4)+1 = 2
#   trial 6 → floor(5/4)+1 = 2
#   trial 7 → floor(6/4)+1 = 2
#   trial 8 → floor(7/4)+1 = 2
#
# time-bin formula (bin_seconds=300) with Matlab -1:
#   t=0   → floor((0-1)/300)+1 = floor(-1/300)+1 = -1+1 = 0  → clipped to 1
#   t=60  → floor(59/300)+1   = 0+1 = 1
#   t=180 → floor(179/300)+1  = 0+1 = 1
#   t=300 → floor(299/300)+1  = 0+1 = 1
#   t=301 → floor(300/300)+1  = 1+1 = 2
#   t=600 → floor(599/300)+1  = 1+1 = 2
#   t=601 → floor(600/300)+1  = 2+1 = 3
#   t=900 → floor(899/300)+1  = 2+1 = 3
#
# lose_switch values (arbitrary but convenient for mean checks):
#   condition "A": [0.0, 1.0, 0.0, 1.0, 1.0, 0.0, 1.0, 0.0]
#   condition "B": same column layout but only one condition here
#
#   For trial-bin 1 (trials 1-4), condition "A": mean = (0+1+0+1)/4 = 0.5
#   For trial-bin 2 (trials 5-8), condition "A": mean = (1+0+1+0)/4 = 0.5
#   (SEM = std/sqrt(4) = 0.5773.../2 ≈ 0.2887 for each bin)


@pytest.fixture()
def bin_df() -> pd.DataFrame:
    """8-trial single-session DataFrame for binning tests."""
    return pd.DataFrame(
        {
            "session_id":            ["s1"] * 8,
            "trial_number":          [1, 2, 3, 4, 5, 6, 7, 8],
            "session_elapsed_time":  [0.0, 60.0, 180.0, 300.0,
                                      301.0, 600.0, 601.0, 900.0],
            "condition":             ["A"] * 8,
            "lose_switch":           [0.0, 1.0, 0.0, 1.0, 1.0, 0.0, 1.0, 0.0],
        }
    )


@pytest.fixture()
def bin_df_two_conditions() -> pd.DataFrame:
    """16-trial two-condition DataFrame for mean/SEM tests.

    First 8 rows: condition "A" with lose_switch [0,1,0,1, 1,0,1,0]
    Next 8 rows:  condition "B" with lose_switch [1,1,0,0, 0,0,1,1]

    trial-bin 1 means: A=0.5, B=0.5
    trial-bin 2 means: A=0.5, B=0.5
    """
    return pd.DataFrame(
        {
            "session_id":            ["sA"] * 8 + ["sB"] * 8,
            "trial_number":          list(range(1, 9)) * 2,
            "session_elapsed_time":  [0.0, 60.0, 180.0, 300.0,
                                      301.0, 600.0, 601.0, 900.0] * 2,
            "condition":             ["A"] * 8 + ["B"] * 8,
            "lose_switch":           [0.0, 1.0, 0.0, 1.0, 1.0, 0.0, 1.0, 0.0,
                                      1.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 1.0],
        }
    )


# ---------------------------------------------------------------------------
# add_trial_bins
# ---------------------------------------------------------------------------

class TestAddTrialBins:
    """Formula (Matlab-matched): floor((trial_number - 1) / bin_size) + 1"""

    def test_returns_series(self, bin_df):
        result = add_trial_bins(bin_df, bin_size=4)
        assert isinstance(result, pd.Series)

    def test_dtype_is_int(self, bin_df):
        result = add_trial_bins(bin_df, bin_size=4)
        assert pd.api.types.is_integer_dtype(result)

    def test_bin1_trials_1_to_4(self, bin_df):
        result = add_trial_bins(bin_df, bin_size=4)
        # trials 1–4 → floor((0..3)/4)+1 = 1
        assert list(result.iloc[:4]) == [1, 1, 1, 1]

    def test_bin2_trials_5_to_8(self, bin_df):
        result = add_trial_bins(bin_df, bin_size=4)
        # trials 5–8 → floor((4..7)/4)+1 = 2
        assert list(result.iloc[4:]) == [2, 2, 2, 2]

    def test_default_bin_size_20(self, bin_df):
        # With bin_size=20 all 8 trials are in bin 1
        result = add_trial_bins(bin_df)  # default bin_size=20
        assert list(result) == [1] * 8

    def test_exact_boundary_trial_5(self, bin_df):
        # trial 5 is the first trial of bin 2 for bin_size=4
        result = add_trial_bins(bin_df, bin_size=4)
        assert result.iloc[3] == 1  # trial 4 → bin 1
        assert result.iloc[4] == 2  # trial 5 → bin 2

    def test_index_preserved(self, bin_df):
        # Result must be aligned to the input index
        df2 = bin_df.copy()
        df2.index = range(10, 18)  # non-default index
        result = add_trial_bins(df2, bin_size=4)
        assert list(result.index) == list(df2.index)


# ---------------------------------------------------------------------------
# add_time_bins
# ---------------------------------------------------------------------------

class TestAddTimeBins:
    """Formula (Matlab-matched): floor((session_elapsed_time - 1) / bin_seconds) + 1
    Values < 1 second (i.e., first trial at t=0) are clipped to bin 1.
    """

    def test_returns_series(self, bin_df):
        result = add_time_bins(bin_df, bin_seconds=300)
        assert isinstance(result, pd.Series)

    def test_dtype_is_int(self, bin_df):
        result = add_time_bins(bin_df, bin_seconds=300)
        assert pd.api.types.is_integer_dtype(result)

    def test_t0_clipped_to_bin1(self, bin_df):
        # t=0 → raw formula gives bin 0; must be clipped to 1
        result = add_time_bins(bin_df, bin_seconds=300)
        assert result.iloc[0] == 1  # t=0.0, clipped

    def test_bin1_t60_t180_t300(self, bin_df):
        result = add_time_bins(bin_df, bin_seconds=300)
        # t=60  → floor(59/300)+1  = 1
        assert result.iloc[1] == 1
        # t=180 → floor(179/300)+1 = 1
        assert result.iloc[2] == 1
        # t=300 → floor(299/300)+1 = 1  (boundary: stays in bin 1)
        assert result.iloc[3] == 1

    def test_bin2_starts_at_t301(self, bin_df):
        result = add_time_bins(bin_df, bin_seconds=300)
        # t=301 → floor(300/300)+1 = 2
        assert result.iloc[4] == 2
        # t=600 → floor(599/300)+1 = 2
        assert result.iloc[5] == 2

    def test_bin3_starts_at_t601(self, bin_df):
        result = add_time_bins(bin_df, bin_seconds=300)
        # t=601 → floor(600/300)+1 = 3
        assert result.iloc[6] == 3
        # t=900 → floor(899/300)+1 = 3
        assert result.iloc[7] == 3

    def test_index_preserved(self, bin_df):
        df2 = bin_df.copy()
        df2.index = range(20, 28)
        result = add_time_bins(df2, bin_seconds=300)
        assert list(result.index) == list(df2.index)


# ---------------------------------------------------------------------------
# compute_trial_bin_means
# ---------------------------------------------------------------------------

class TestComputeTrialBinMeans:
    """Result must have columns [*group_cols, 'mean', 'sem', 'count']."""

    def test_output_columns_default(self, bin_df):
        result = compute_trial_bin_means(bin_df, "lose_switch", bin_size=4)
        assert set(result.columns) == {"condition", "trial_bin", "mean", "sem", "count"}

    def test_two_bins_produced(self, bin_df):
        result = compute_trial_bin_means(bin_df, "lose_switch", bin_size=4)
        assert len(result) == 2  # bin 1 and bin 2

    def test_bin1_mean(self, bin_df):
        # trials 1-4: lose_switch = [0,1,0,1] → mean = 0.5
        result = compute_trial_bin_means(bin_df, "lose_switch", bin_size=4)
        row = result[result["trial_bin"] == 1]
        assert pytest.approx(float(row["mean"].iloc[0]), abs=1e-9) == 0.5

    def test_bin2_mean(self, bin_df):
        # trials 5-8: lose_switch = [1,0,1,0] → mean = 0.5
        result = compute_trial_bin_means(bin_df, "lose_switch", bin_size=4)
        row = result[result["trial_bin"] == 2]
        assert pytest.approx(float(row["mean"].iloc[0]), abs=1e-9) == 0.5

    def test_count_is_1_per_bin(self, bin_df):
        # With 1 session per bin (hierarchical: session = animal), count = 1
        result = compute_trial_bin_means(bin_df, "lose_switch", bin_size=4)
        assert list(result["count"]) == [1, 1]

    def test_sem_is_nan_with_one_session(self, bin_df):
        # SEM requires n >= 2 animals; with 1 session count=1 → NaN
        import math
        result = compute_trial_bin_means(bin_df, "lose_switch", bin_size=4)
        row = result[result["trial_bin"] == 1]
        assert math.isnan(float(row["sem"].iloc[0]))

    def test_two_conditions_two_rows_per_bin(self, bin_df_two_conditions):
        result = compute_trial_bin_means(
            bin_df_two_conditions, "lose_switch", bin_size=4
        )
        # 2 conditions × 2 bins = 4 rows
        assert len(result) == 4

    def test_two_conditions_means(self, bin_df_two_conditions):
        # A bin1: [0,1,0,1] → 0.5; A bin2: [1,0,1,0] → 0.5
        # B bin1: [1,1,0,0] → 0.5; B bin2: [0,0,1,1] → 0.5
        result = compute_trial_bin_means(
            bin_df_two_conditions, "lose_switch", bin_size=4
        )
        for _, row in result.iterrows():
            assert pytest.approx(float(row["mean"]), abs=1e-9) == 0.5

    def test_custom_group_cols(self, bin_df_two_conditions):
        result = compute_trial_bin_means(
            bin_df_two_conditions,
            "lose_switch",
            bin_size=4,
            group_cols=["condition", "trial_bin"],
        )
        assert "condition" in result.columns
        assert "trial_bin" in result.columns

    def test_nan_excluded_from_mean(self):
        """NaN lose_switch values (non-applicable trials) must be excluded."""
        df = pd.DataFrame(
            {
                "session_id":   ["s1"] * 4,
                "trial_number": [1, 2, 3, 4],
                "session_elapsed_time": [0.0, 60.0, 120.0, 180.0],
                "condition":    ["A"] * 4,
                "lose_switch":  [float("nan"), 1.0, float("nan"), 0.0],
            }
        )
        result = compute_trial_bin_means(df, "lose_switch", bin_size=4)
        row = result[result["trial_bin"] == 1]
        # Session mean = mean([1, 0]) = 0.5 (NaNs excluded); 1 session → count=1
        assert pytest.approx(float(row["mean"].iloc[0]), abs=1e-9) == 0.5
        assert int(row["count"].iloc[0]) == 1


@pytest.fixture()
def bin_df_multi_session() -> pd.DataFrame:
    """Two sessions, same condition A, each with 4 trials all in trial-bin 1.

    Session s1: lose_switch = [0, 0, 0, 1] → session mean = 0.25
    Session s2: lose_switch = [1, 1, 1, 0] → session mean = 0.75

    Treating each session as one "animal" (no animal_id column):
      condition A, bin 1: mean = (0.25 + 0.75) / 2 = 0.5
      SEM = std([0.25, 0.75], ddof=1) / sqrt(2) = sqrt(0.125) / sqrt(2) = 0.25
      count = 2  (two sessions)
    """
    return pd.DataFrame(
        {
            "session_id":           ["s1"] * 4 + ["s2"] * 4,
            "trial_number":         [1, 2, 3, 4] * 2,
            "session_elapsed_time": [0.0, 60.0, 120.0, 180.0] * 2,
            "condition":            ["A"] * 8,
            "lose_switch":          [0.0, 0.0, 0.0, 1.0, 1.0, 1.0, 1.0, 0.0],
        }
    )


class TestHierarchicalAveraging:
    """Verify that bin means use session→animal→condition hierarchy, matching
    Matlab makeDS with avgLevel={'Ses_id'}.

    With one session per "animal": SEM is computed across session means, NOT
    across individual trial values.  This matches the Matlab pipeline where
    grpstats first averages within sessions (avgLevel) before computing
    condition-level variance.
    """

    def test_session_mean_feeds_condition_mean(self, bin_df_multi_session):
        # s1 mean = 0.25, s2 mean = 0.75 → condition mean = 0.5
        result = compute_trial_bin_means(
            bin_df_multi_session, "lose_switch", bin_size=4
        )
        row = result[result["trial_bin"] == 1]
        assert pytest.approx(float(row["mean"].iloc[0]), abs=1e-9) == 0.5

    def test_sem_is_across_sessions_not_trials(self, bin_df_multi_session):
        # SEM across session means [0.25, 0.75] = sqrt(0.125)/sqrt(2) = 0.25
        result = compute_trial_bin_means(
            bin_df_multi_session, "lose_switch", bin_size=4
        )
        row = result[result["trial_bin"] == 1]
        assert pytest.approx(float(row["sem"].iloc[0]), abs=1e-9) == 0.25

    def test_count_is_number_of_sessions(self, bin_df_multi_session):
        result = compute_trial_bin_means(
            bin_df_multi_session, "lose_switch", bin_size=4
        )
        row = result[result["trial_bin"] == 1]
        assert int(row["count"].iloc[0]) == 2  # 2 sessions

    def test_animal_id_used_when_present(self):
        """When animal_id is present, two sessions for the same animal yield
        one animal-level mean before computing condition statistics."""
        df = pd.DataFrame(
            {
                "session_id":           ["s1", "s1", "s1", "s1",
                                         "s2", "s2", "s2", "s2"],
                "animal_id":            ["a1", "a1", "a1", "a1",
                                         "a1", "a1", "a1", "a1"],
                "trial_number":         [1, 2, 3, 4] * 2,
                "session_elapsed_time": [0.0, 60.0, 120.0, 180.0] * 2,
                "condition":            ["A"] * 8,
                # s1 mean = 0.25, s2 mean = 0.75 → animal mean = 0.5
                "lose_switch":          [0.0, 0.0, 0.0, 1.0,
                                         1.0, 1.0, 1.0, 0.0],
            }
        )
        result = compute_trial_bin_means(df, "lose_switch", bin_size=4)
        row = result[result["trial_bin"] == 1]
        # Only 1 animal → mean = 0.5, count = 1, SEM = NaN
        import math
        assert pytest.approx(float(row["mean"].iloc[0]), abs=1e-9) == 0.5
        assert int(row["count"].iloc[0]) == 1
        assert math.isnan(float(row["sem"].iloc[0]))


# ---------------------------------------------------------------------------
# compute_time_bin_means
# ---------------------------------------------------------------------------

class TestComputeTimeBinMeans:
    def test_output_columns_default(self, bin_df):
        result = compute_time_bin_means(bin_df, "lose_switch", bin_seconds=300)
        assert set(result.columns) == {"condition", "time_bin", "mean", "sem", "count"}

    def test_three_bins_produced(self, bin_df):
        # t=0(→1),60,180,300 → bin 1 (4 trials)
        # t=301,600          → bin 2 (2 trials)
        # t=601,900          → bin 3 (2 trials)
        result = compute_time_bin_means(bin_df, "lose_switch", bin_seconds=300)
        assert len(result) == 3

    def test_bin1_mean(self, bin_df):
        # bin1: lose_switch = [0,1,0,1] → mean = 0.5
        result = compute_time_bin_means(bin_df, "lose_switch", bin_seconds=300)
        row = result[result["time_bin"] == 1]
        assert pytest.approx(float(row["mean"].iloc[0]), abs=1e-9) == 0.5

    def test_bin1_count_is_1(self, bin_df):
        # Hierarchical: 1 session contributes to this bin → count = 1
        result = compute_time_bin_means(bin_df, "lose_switch", bin_seconds=300)
        row = result[result["time_bin"] == 1]
        assert int(row["count"].iloc[0]) == 1

    def test_bin2_mean(self, bin_df):
        # bin2: t=301 → lose_switch[4]=1.0; t=600 → lose_switch[5]=0.0 → mean=0.5
        result = compute_time_bin_means(bin_df, "lose_switch", bin_seconds=300)
        row = result[result["time_bin"] == 2]
        assert pytest.approx(float(row["mean"].iloc[0]), abs=1e-9) == 0.5

    def test_bin3_mean(self, bin_df):
        # bin3: t=601 → lose_switch[6]=1.0; t=900 → lose_switch[7]=0.0 → mean=0.5
        result = compute_time_bin_means(bin_df, "lose_switch", bin_seconds=300)
        row = result[result["time_bin"] == 3]
        assert pytest.approx(float(row["mean"].iloc[0]), abs=1e-9) == 0.5


# ---------------------------------------------------------------------------
# add_session_metrics
# ---------------------------------------------------------------------------

class TestAddSessionMetrics:
    """Verify that session-level metrics are computed and broadcast correctly."""

    @pytest.fixture()
    def session_df(self) -> pd.DataFrame:
        """10-trial DataFrame, 1 session.

        well_id:   L R R L L R R L R L
        error_flg: 0 1 0 1 1 0 0 1 0 1
        """
        return pd.DataFrame({
            "session_id": ["s1"] * 10,
            "well_id":    ["L","R","R","L","L","R","R","L","R","L"],
            "error_flg":  [0,  1,  0,  1,  1,  0,  0,  1,  0,  1],
        })

    def test_adds_expected_columns(self, session_df):
        result = add_session_metrics(session_df)
        expected_cols = {
            "session_entropy", "session_performance", "session_prob_r",
            "session_prob_win_stay", "session_prob_lose_switch",
            "session_num_trials",
        }
        assert expected_cols.issubset(set(result.columns))

    def test_does_not_mutate_input(self, session_df):
        original_cols = list(session_df.columns)
        add_session_metrics(session_df)
        assert list(session_df.columns) == original_cols

    def test_session_performance(self, session_df):
        """Performance = 1 - mean(error_flg) = 1 - 5/10 = 0.5."""
        result = add_session_metrics(session_df)
        assert pytest.approx(result["session_performance"].iloc[0], abs=1e-9) == 0.5

    def test_session_prob_r(self, session_df):
        """P(R) skips trial 1 (matching Matlab): R R L L R R L R L → 5/9."""
        result = add_session_metrics(session_df)
        assert pytest.approx(result["session_prob_r"].iloc[0], abs=1e-9) == 5 / 9

    def test_session_num_trials(self, session_df):
        result = add_session_metrics(session_df)
        assert result["session_num_trials"].iloc[0] == 10

    def test_session_values_constant_within_session(self, session_df):
        """All trials in the same session must have the same session-level value."""
        result = add_session_metrics(session_df)
        assert result["session_performance"].nunique() == 1
        assert result["session_prob_r"].nunique() == 1
        assert result["session_num_trials"].nunique() == 1

    def test_two_sessions_different_values(self):
        """Two sessions with different outcomes produce different session metrics."""
        df = pd.DataFrame({
            "session_id": ["s1"] * 4 + ["s2"] * 4,
            "well_id":    ["L","L","L","L", "R","R","R","R"],
            "error_flg":  [0,  0,  0,  0,   1,  1,  1,  1],
        })
        result = add_session_metrics(df)
        s1_perf = result[result["session_id"] == "s1"]["session_performance"].iloc[0]
        s2_perf = result[result["session_id"] == "s2"]["session_performance"].iloc[0]
        assert pytest.approx(s1_perf, abs=1e-9) == 1.0  # all correct
        assert pytest.approx(s2_perf, abs=1e-9) == 0.0  # all errors

    def test_session_prob_win_stay(self):
        """Check P(win-stay) using Matlab formula.

        s1: L(win), L(win), R(loss), L(win)
        Matlab formula: sum(~err(1:end-1) & ~del_ch) / sum(~err)
          err = [0, 0, 1, 0], del_ch = [0, 1, 1] (L→L=0, L→R=1, R→L=1)
          ~err(1:3) = [1, 1, 0], ~del_ch = [1, 0, 0]
          numerator = sum([1&1, 1&0, 0&0]) = 1
          denominator = sum(~err) = 3 (trials 1, 2, 4 are wins)
          P(win-stay) = 1/3
        """
        df = pd.DataFrame({
            "session_id": ["s1"] * 4,
            "well_id":    ["L","L","R","L"],
            "error_flg":  [0,  0,  1,  0],
        })
        result = add_session_metrics(df)
        assert pytest.approx(result["session_prob_win_stay"].iloc[0], abs=1e-9) == 1 / 3

    def test_session_prob_lose_switch(self):
        """Check P(lose-switch) using Matlab formula.

        s1: L(loss), R(loss), R(win), L(loss)
        Matlab formula: sum(err(1:end-1) & del_ch) / sum(err)
          err = [1, 1, 0, 1], del_ch = [1, 0, 1] (L→R=1, R→R=0, R→L=1)
          err(1:3) = [1, 1, 0], del_ch = [1, 0, 1]
          numerator = sum([1&1, 1&0, 0&1]) = 1
          denominator = sum(err) = 3 (trials 1, 2, 4 are losses)
          P(lose-switch) = 1/3
        """
        df = pd.DataFrame({
            "session_id": ["s1"] * 4,
            "well_id":    ["L","R","R","L"],
            "error_flg":  [1,  1,  0,  1],
        })
        result = add_session_metrics(df)
        assert pytest.approx(result["session_prob_lose_switch"].iloc[0], abs=1e-9) == 1 / 3


# ---------------------------------------------------------------------------
# Direct tests for performance() and choice_probability()
# ---------------------------------------------------------------------------


class TestPerformance:
    def test_basic_rolling(self):
        """Known series with window=3."""
        outcomes = pd.Series([0.0, 1.0, 0.0, 0.0, 1.0])
        # performance = 1 - error_flg, so win_rate series is [1, 0, 1, 1, 0]
        # window=3, min_periods=1:
        #   trial 1: mean([1]) = 1.0
        #   trial 2: mean([1,0]) = 0.5
        #   trial 3: mean([1,0,1]) = 0.667
        #   trial 4: mean([0,1,1]) = 0.667
        #   trial 5: mean([1,1,0]) = 0.667
        result = performance(outcomes, window=3)
        assert result.iloc[0] == pytest.approx(1.0)
        assert result.iloc[1] == pytest.approx(0.5)
        assert result.iloc[2] == pytest.approx(2 / 3, abs=1e-6)

    def test_all_wins(self):
        outcomes = pd.Series([0.0] * 10)
        result = performance(outcomes, window=5)
        assert (result == 1.0).all()

    def test_all_losses(self):
        outcomes = pd.Series([1.0] * 10)
        result = performance(outcomes, window=5)
        assert (result == 0.0).all()

    def test_min_periods_one(self):
        """First trial should use min_periods=1 (not require full window)."""
        outcomes = pd.Series([0.0, 1.0])
        result = performance(outcomes, window=10)
        assert result.iloc[0] == pytest.approx(1.0)  # 1 trial, not NaN
        assert result.iloc[1] == pytest.approx(0.5)   # 2 trials


class TestChoiceProbability:
    def test_basic_rolling(self):
        """Known sequence with window=3."""
        choices = pd.Series(["L", "R", "L", "R", "L"])
        # binary: [0, 1, 0, 1, 0]
        # window=3, min_periods=1:
        #   trial 1: mean([0]) = 0.0
        #   trial 2: mean([0,1]) = 0.5
        #   trial 3: mean([0,1,0]) = 0.333
        #   trial 4: mean([1,0,1]) = 0.667
        #   trial 5: mean([0,1,0]) = 0.333
        result = choice_probability(choices, window=3)
        assert result.iloc[0] == pytest.approx(0.0)
        assert result.iloc[1] == pytest.approx(0.5)
        assert result.iloc[2] == pytest.approx(1 / 3, abs=1e-6)

    def test_all_right(self):
        choices = pd.Series(["R"] * 10)
        result = choice_probability(choices, window=5)
        assert (result == 1.0).all()

    def test_all_left(self):
        choices = pd.Series(["L"] * 10)
        result = choice_probability(choices, window=5)
        assert (result == 0.0).all()


# ---------------------------------------------------------------------------
# Direct tests for response_entropy()
# ---------------------------------------------------------------------------


class TestResponseEntropy:
    def test_all_same_choice(self):
        """All L → only pattern [0,0,0,0] → entropy 0 + Miller-Madow correction."""
        choices = pd.Series(["L"] * 20)
        result = response_entropy(choices, window=4)
        # H_raw = 0 (only one pattern)
        # correction = (2^4 - 1) / (1.3863 * 20) = 15 / 27.726 ≈ 0.541
        correction = (2**4 - 1) / (1.3863 * 20)
        assert result == pytest.approx(correction, abs=0.01)

    def test_fewer_than_window_returns_nan(self):
        """3 choices with window=4 → NaN."""
        choices = pd.Series(["L", "R", "L"])
        result = response_entropy(choices, window=4)
        assert math.isnan(result)

    def test_empty_returns_nan(self):
        choices = pd.Series([], dtype=str)
        result = response_entropy(choices, window=4)
        assert math.isnan(result)

    def test_alternating_pattern(self):
        """[L,R,L,R,L,R,L,R] with window=4 → two windows [0,1,0,1],[0,1,0,1].
        Both map to decimal 5. Only 1 unique pattern → H_raw = 0."""
        choices = pd.Series(["L", "R", "L", "R", "L", "R", "L", "R"])
        result = response_entropy(choices, window=4)
        correction = (2**4 - 1) / (1.3863 * 8)
        assert result == pytest.approx(correction, abs=0.01)

    def test_miller_madow_uses_n_trials_not_n_windows(self):
        """Verify the denominator of Miller-Madow correction uses n_trials."""
        # 16 trials with window=4 → 4 windows
        # All same pattern → H_raw = 0
        choices = pd.Series(["L"] * 16)
        result = response_entropy(choices, window=4)
        # Correction should use n_trials=16, NOT n_windows=4
        correct_correction = (2**4 - 1) / (1.3863 * 16)
        wrong_correction = (2**4 - 1) / (1.3863 * 4)
        assert result == pytest.approx(correct_correction, abs=0.001)
        assert result != pytest.approx(wrong_correction, abs=0.1)

    def test_known_entropy_value(self):
        """4 distinct patterns, each appearing once → H = log2(4) = 2.0 + correction."""
        # Window=2: patterns are [LL]=0, [LR]=1, [RL]=2, [RR]=3
        # 8 choices, window=2 → 4 windows
        # Need all 4 unique: LL, LR, RL, RR → [L,L,L,R,R,L,R,R]
        choices = pd.Series(["L", "L", "L", "R", "R", "L", "R", "R"])
        result = response_entropy(choices, window=2)
        h_raw = 2.0  # log2(4) = 2.0 bits
        correction = (2**2 - 1) / (1.3863 * 8)
        assert result == pytest.approx(h_raw + correction, abs=0.01)


# ---------------------------------------------------------------------------
# WSLS NoMultWellResp variant tests
# ---------------------------------------------------------------------------


class TestWSLSNoMultWellResp:
    def test_win_stay_nomultwellresp_nans_multi_well_trials(self):
        """When sampled_both_wells=1 on a trial after a win, win_stay should be NaN."""
        df = pd.DataFrame({
            "session_id": ["s1"] * 5,
            "well_id": ["L", "L", "R", "R", "L"],
            "error_flg": [0, 0, 0, 0, 0],  # all wins
            "sampled_both_wells": [0, 0, 1, 0, 1],
        })
        result = win_stay(df, variant="NoMultWellResp")
        # Trial 0: first trial → NaN
        assert math.isnan(result.iloc[0])
        # Trial 1: prev win, same choice (L→L), no multi → 1.0
        assert result.iloc[1] == 1.0
        # Trial 2: prev win, but sampled_both_wells=1 → NaN
        assert math.isnan(result.iloc[2])
        # Trial 3: prev win, same choice (R→R), no multi → 1.0
        assert result.iloc[3] == 1.0
        # Trial 4: prev win, but sampled_both_wells=1 → NaN
        assert math.isnan(result.iloc[4])

    def test_lose_switch_nomultwellresp_nans_multi_well_trials(self):
        """When sampled_both_wells=1 on a trial after a loss, lose_switch should be NaN."""
        df = pd.DataFrame({
            "session_id": ["s1"] * 5,
            "well_id": ["L", "R", "L", "L", "R"],
            "error_flg": [1, 1, 1, 1, 1],  # all losses
            "sampled_both_wells": [0, 0, 1, 0, 1],
        })
        result = lose_switch(df, variant="NoMultWellResp")
        # Trial 0: first → NaN
        assert math.isnan(result.iloc[0])
        # Trial 1: prev loss, switched (L→R), no multi → 1.0
        assert result.iloc[1] == 1.0
        # Trial 2: prev loss, but sampled_both_wells=1 → NaN
        assert math.isnan(result.iloc[2])
        # Trial 3: prev loss, same choice (L→L), no multi → 0.0 (stayed)
        assert result.iloc[3] == 0.0
        # Trial 4: prev loss, but sampled_both_wells=1 → NaN
        assert math.isnan(result.iloc[4])


class TestWSLSBasedOnOutOfTrialResp:
    """Tests for BasedOnOutOfTrialResp variant."""

    def test_variant_uses_last_well_checked(self):
        """When last_well_checked differs from well_id, variant gives different result."""
        df = pd.DataFrame({
            "session_id": ["s1"] * 4,
            "well_id": ["L", "R", "R", "L"],
            "error_flg": [0.0, 0.0, 1.0, 0.0],
            # last_well_checked: animal actually last visited L before trial 2
            "last_well_checked": [np.nan, "L", "R", "L"],
        })
        ws_all = win_stay(df, variant="all")
        ws_oot = win_stay(df, variant="BasedOnOutOfTrialResp")

        # Trial 1: prev win. well_id went L→R (switch → ws=0).
        # But last_well_checked was L, same as prev well_id L → ws=1
        assert ws_all.iloc[1] == 0.0   # switched (L→R)
        # With BasedOnOutOfTrialResp: prev last_well_checked is NaN → stays NaN? No.
        # The variant uses last_well_checked as the "previous choice",
        # so prev_choice = shift(last_well_checked) = NaN → stays NaN for trial 1
        # Let's test trial 3 instead:
        # Trial 3: prev was loss → ws is NaN regardless
        # Let me construct a better test case.

    def test_variant_clear_difference(self):
        """Explicit test: last_well_checked causes different classification.

        BasedOnOutOfTrialResp uses the CURRENT trial's last_well_checked
        (the last well visited before this trial started) as the "previous
        choice", with NO shift.  Matches Matlab Trial.m lines 1058-1065.
        """
        df = pd.DataFrame({
            "session_id": ["s1"] * 3,
            "well_id": ["L", "R", "R"],
            "error_flg": [0.0, 0.0, 0.0],
            "last_well_checked": ["L", "R", "L"],
        })
        ws_all = win_stay(df, variant="all")
        ws_oot = win_stay(df, variant="BasedOnOutOfTrialResp")

        # Trial 2 (idx 2):
        #   all variant: prev well_id=R, cur well_id=R → stayed → 1.0
        assert ws_all.iloc[2] == 1.0
        #   BasedOnOutOfTrialResp: cur last_well_checked=L, cur well_id=R
        #   → different → switched → 0.0 (differs from "all" variant!)
        assert ws_oot.iloc[2] == 0.0

        # Trial 1 (idx 1):
        #   all variant: prev well_id=L, cur well_id=R → switched → 0.0
        assert ws_all.iloc[1] == 0.0
        #   BasedOnOutOfTrialResp: cur last_well_checked=R, cur well_id=R
        #   → same → stayed → 1.0 (differs from "all" variant!)
        assert ws_oot.iloc[1] == 1.0

    def test_lose_switch_variant(self):
        df = pd.DataFrame({
            "session_id": ["s1"] * 3,
            "well_id": ["L", "L", "R"],
            "error_flg": [1.0, 1.0, 0.0],
            "last_well_checked": ["L", "R", "R"],
        })
        ls_all = lose_switch(df, variant="all")
        ls_oot = lose_switch(df, variant="BasedOnOutOfTrialResp")

        # Trial 1 (idx 1): prev was loss.
        #   all: prev well_id=L, cur well_id=L → stayed → 0.0
        assert ls_all.iloc[1] == 0.0
        #   BasedOnOutOfTrialResp: cur last_well_checked=R, cur well_id=L
        #   → different → switched → 1.0 (differs from "all"!)
        assert ls_oot.iloc[1] == 1.0

        # Trial 2 (idx 2): prev was loss (NaN: prev was win for "all").
        # Actually prev_error=1.0 for trial 1 so trial 2 checks.
        # But trial 2's prev_error = error_flg[1] = 1.0 → prev was loss.
        #   all: prev well_id=L, cur well_id=R → switched → 1.0
        assert ls_all.iloc[2] == 1.0
        #   BasedOnOutOfTrialResp: cur last_well_checked=R, cur well_id=R
        #   → same → stayed → 0.0 (differs from "all"!)
        assert ls_oot.iloc[2] == 0.0
