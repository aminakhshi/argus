"""Tests for photometry_analysis.integration."""

import numpy as np
import pandas as pd
import pytest

from photometry_analysis.integration import (
    enrich_events,
    merge_epoch_behavior,
)
from photometry_analysis.io.session import PhotometrySession


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _make_session(n_trials=10):
    """Create a minimal PhotometrySession."""
    fs = 100.0
    n_samples = 2000
    time_s = np.arange(n_samples) / fs

    signals = pd.DataFrame({
        "time_s": time_s,
        "green": np.random.default_rng(42).normal(0, 1, n_samples),
        "control": np.ones(n_samples),
    })

    events = pd.DataFrame({
        "trial_number": np.arange(1, n_trials + 1),
        "tone_on_s": np.linspace(2, 18, n_trials),
        "outcome": np.array([0.0, 1.0] * 5)[:n_trials],
        "choice": np.array(["L", "R"] * 5)[:n_trials],
        "animal_id": "P9999",
        "session_id": "P9999_2026-01-01",
    })

    return PhotometrySession(
        signals=signals,
        raw=signals.copy(),
        events=events,
        metadata={"animal_id": "P9999", "session_date": "2026-01-01",
                   "session_id": "P9999_2026-01-01", "fs": fs},
        preprocessing={"method": "identity"},
    )


def _make_behavioral_df(n_trials=10):
    """Create a behavioral DataFrame with WSLS and session metrics."""
    return pd.DataFrame({
        "trial_number": np.arange(1, n_trials + 1),
        "error_flg": np.array([0, 1] * 5)[:n_trials],
        "win_stay": np.array([np.nan, 1.0, 0.0, np.nan, 1.0,
                              np.nan, 0.0, 1.0, np.nan, 0.0])[:n_trials],
        "lose_switch": np.array([np.nan, np.nan, np.nan, 1.0, np.nan,
                                 np.nan, np.nan, np.nan, 0.0, np.nan])[:n_trials],
        "session_entropy": np.full(n_trials, 3.5),
        "session_performance": np.full(n_trials, 0.52),
        "iti": np.array([np.nan, 5000, 3000, 7000, 2000,
                         4000, 6000, 3500, 8000, 2500],
                        dtype=float)[:n_trials],
    })


@pytest.fixture
def session():
    return _make_session()


@pytest.fixture
def behavioral_df():
    return _make_behavioral_df()


# ---------------------------------------------------------------------------
# Tests: enrich_events
# ---------------------------------------------------------------------------

class TestEnrichEvents:
    """Tests for enrich_events."""

    def test_adds_behavioral_columns(self, session, behavioral_df):
        enriched = enrich_events(session, behavioral_df)
        assert "win_stay" in enriched.events.columns
        assert "lose_switch" in enriched.events.columns
        assert "session_entropy" in enriched.events.columns
        assert "iti" in enriched.events.columns

    def test_preserves_existing_columns(self, session, behavioral_df):
        enriched = enrich_events(session, behavioral_df)
        assert "tone_on_s" in enriched.events.columns
        assert "outcome" in enriched.events.columns
        assert "animal_id" in enriched.events.columns

    def test_preserves_row_count(self, session, behavioral_df):
        enriched = enrich_events(session, behavioral_df)
        assert len(enriched.events) == len(session.events)

    def test_values_aligned_correctly(self, session, behavioral_df):
        enriched = enrich_events(session, behavioral_df)
        # Trial 2 has win_stay=1.0 in behavioral_df
        row = enriched.events[enriched.events["trial_number"] == 2]
        assert row["win_stay"].iloc[0] == 1.0

    def test_does_not_duplicate_existing(self, session, behavioral_df):
        enriched = enrich_events(session, behavioral_df)
        # outcome exists in both — should not create outcome_beh
        outcome_cols = [c for c in enriched.events.columns if "outcome" in c]
        assert len(outcome_cols) == 1

    def test_signals_shared_not_copied(self, session, behavioral_df):
        enriched = enrich_events(session, behavioral_df)
        # signals should be the same object (shared reference)
        assert enriched.signals is session.signals

    def test_returns_new_session(self, session, behavioral_df):
        enriched = enrich_events(session, behavioral_df)
        assert enriched is not session
        # Original events unchanged
        assert "win_stay" not in session.events.columns

    def test_handles_partial_match(self, session):
        """Behavioral df with fewer trials — unmatched get NaN."""
        beh = _make_behavioral_df(n_trials=5)  # only 5 trials
        enriched = enrich_events(session, beh)
        # Trials 6-10 should have NaN for win_stay
        assert enriched.events["win_stay"].isna().sum() >= 5

    def test_missing_merge_col_in_events_raises(self, behavioral_df):
        """Raise if merge_on column not in session events."""
        session = _make_session()
        with pytest.raises(ValueError, match="not found in session events"):
            enrich_events(session, behavioral_df, merge_on="nonexistent_col")

    def test_missing_merge_col_in_behavioral_raises(self, session):
        """Raise if merge_on column not in behavioral DataFrame."""
        beh = pd.DataFrame({"some_col": [1, 2, 3]})
        with pytest.raises(ValueError, match="not found in behavioral"):
            enrich_events(session, beh, merge_on="trial_number")


# ---------------------------------------------------------------------------
# Tests: merge_epoch_behavior
# ---------------------------------------------------------------------------

class TestMergeEpochBehavior:
    """Tests for merge_epoch_behavior."""

    def test_merges_on_trial_number(self, behavioral_df):
        epoch_summary = pd.DataFrame({
            "trial_number": np.arange(1, 11),
            "peak_amplitude": np.random.rand(10),
            "auc": np.random.rand(10),
            "animal_id": "P9999",
        })
        merged = merge_epoch_behavior(epoch_summary, behavioral_df)
        assert "peak_amplitude" in merged.columns
        assert "win_stay" in merged.columns
        assert "iti" in merged.columns
        assert len(merged) == 10

    def test_epoch_columns_not_suffixed(self, behavioral_df):
        epoch_summary = pd.DataFrame({
            "trial_number": np.arange(1, 11),
            "peak_amplitude": np.random.rand(10),
        })
        merged = merge_epoch_behavior(epoch_summary, behavioral_df)
        assert "peak_amplitude" in merged.columns

    def test_shared_columns_suffixed(self):
        """Columns in both dfs (other than merge key) get suffixed."""
        epoch_df = pd.DataFrame({
            "trial_number": [1, 2, 3],
            "outcome": [0.0, 1.0, 0.0],  # exists in both
            "peak_amplitude": [0.5, 0.3, 0.8],
        })
        beh_df = pd.DataFrame({
            "trial_number": [1, 2, 3],
            "outcome": [0.0, 1.0, 0.0],  # duplicate
            "win_stay": [np.nan, 1.0, 0.0],
        })
        merged = merge_epoch_behavior(epoch_df, beh_df)
        # epoch version kept as-is, behavioral suffixed
        assert "outcome" in merged.columns
        assert "outcome_beh" in merged.columns

    def test_left_join_preserves_all_epochs(self, behavioral_df):
        """All epoch rows kept even if no behavioral match."""
        epoch_summary = pd.DataFrame({
            "trial_number": [1, 2, 999],  # 999 not in behavioral
            "peak_amplitude": [0.5, 0.3, 0.8],
        })
        merged = merge_epoch_behavior(epoch_summary, behavioral_df)
        assert len(merged) == 3
        assert pd.isna(merged.loc[merged["trial_number"] == 999, "win_stay"].iloc[0])

    def test_missing_merge_col_in_epoch_raises(self, behavioral_df):
        """Raise if merge column not in epoch summary."""
        epoch_df = pd.DataFrame({"peak_amplitude": [0.5, 0.3]})
        with pytest.raises(ValueError, match="not found in epoch summary"):
            merge_epoch_behavior(epoch_df, behavioral_df)

    def test_missing_merge_col_in_behavioral_raises(self):
        """Raise if merge column not in behavioral DataFrame."""
        epoch_df = pd.DataFrame({
            "trial_number": [1, 2],
            "peak_amplitude": [0.5, 0.3],
        })
        beh_df = pd.DataFrame({"some_col": [1, 2]})
        with pytest.raises(ValueError, match="not found in behavioral"):
            merge_epoch_behavior(epoch_df, beh_df)
