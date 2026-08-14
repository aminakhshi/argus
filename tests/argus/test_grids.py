"""Unit tests for the named analysis-grid registry (Phase 8).

# SPEC: ANALYSIS_OPERATIONS_v0.35.md §"GridSpec" lines 664-680
# SPEC: DATA_ARCHITECTURE_v0.35.md §"analysis_grids.parquet" lines 1091-1104
# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md lines 534, 536 (grid / register_grid)
# SPEC: IMPLEMENTATION_CONTRACT_v0.35.md §"Grid and projection tests" lines 345-347
#       (deterministic sampled time axes + hashes; fixed length)
# ADR-035: native 100 Hz grids; axis pins to the extract_epochs convention.

These tests exercise the registry + GridSpec math directly; the
``snippets(..., grid=...)`` integration lives in test_dataset_snippets.py.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from argus.dataset import Dataset
from argus.grids import (
    DEFAULT_GRIDS,
    GridSpec,
    _sampled_axis_hash,
    _sampled_time_axis,
    make_sampled_grid,
    register_default_grids,
)


@pytest.fixture
def empty_ds(tmp_path: Path) -> Dataset:
    """A dataset root with only a (empty) tables dir — enough to register grids."""
    (tmp_path / "tables").mkdir(parents=True)
    return Dataset(tmp_path)


# ---------------------------------------------------------------------------
# Axis construction — extract_epochs convention (ADR-035)
# ---------------------------------------------------------------------------


class TestSampledTimeAxis:
    def test_matches_extract_epochs_convention(self):
        # SPEC/parity: photometry_analysis.epochs.extract_epochs (epochs.py
        # lines 87-92) → arange(-n_pre, n_post)/fs, exclusive end. For
        # [-5, 10] @ 100 Hz that is 1500 samples, NOT 1501 (ADR-035).
        axis = _sampled_time_axis((-5.0, 10.0), 100.0)
        assert len(axis) == 1500
        assert axis[0] == pytest.approx(-5.0)
        assert axis[-1] == pytest.approx(9.99)

    def test_independently_matches_extract_epochs(self):
        """Build the axis the way extract_epochs does and compare byte-for-byte."""
        fs = 100.0
        n_pre = int(round(abs(-5.0) * fs))
        n_post = int(round(10.0 * fs))
        expected = np.arange(-n_pre, n_post) / fs
        np.testing.assert_array_equal(_sampled_time_axis((-5.0, 10.0), fs), expected)

    def test_window_must_straddle_anchor(self):
        with pytest.raises(ValueError, match="straddle the anchor"):
            _sampled_time_axis((1.0, 2.0), 100.0)

    def test_hash_is_deterministic(self):
        a = _sampled_axis_hash(_sampled_time_axis((-5.0, 10.0), 100.0))
        b = _sampled_axis_hash(_sampled_time_axis((-5.0, 10.0), 100.0))
        assert a == b
        # A different rate yields a different identity.
        c = _sampled_axis_hash(_sampled_time_axis((-5.0, 10.0), 50.0))
        assert a != c


class TestMakeSampledGrid:
    def test_derives_consistent_fields(self):
        g = make_sampled_grid(
            "g1", anchor_role="reward", window=(-2.0, 3.0), sample_rate_hz=100.0
        )
        assert isinstance(g, GridSpec)
        assert g.grid_type == "sampled_time_axis"
        assert g.window == (-2.0, 3.0)
        assert g.sample_rate_hz == 100.0
        assert g.bin_width_s is None
        assert g.n_samples == len(g.time_axis_s) == 500
        np.testing.assert_array_equal(
            g.time_axis_s, _sampled_time_axis((-2.0, 3.0), 100.0)
        )


# ---------------------------------------------------------------------------
# Default grids (ADR-035: native 100 Hz, [-5, 10])
# ---------------------------------------------------------------------------


class TestDefaultGrids:
    def test_three_native_rate_grids(self):
        ids = {g.grid_id for g in DEFAULT_GRIDS}
        assert ids == {
            "tone_photometry_100hz_v1",
            "reward_photometry_100hz_v1",
            "cue_photometry_100hz_v1",
        }
        for g in DEFAULT_GRIDS:
            # 100 Hz, not 50 Hz (ADR-035); 1500 samples = B3 parity length.
            assert g.sample_rate_hz == 100.0
            assert g.window == (-5.0, 10.0)
            assert g.n_samples == 1500


# ---------------------------------------------------------------------------
# register_grid / grid round-trip + integrity
# ---------------------------------------------------------------------------


class TestRegisterAndRead:
    def test_register_default_grids_roundtrip(self, empty_ds: Dataset):
        ids = register_default_grids(empty_ds)
        assert set(ids) == {
            "tone_photometry_100hz_v1",
            "reward_photometry_100hz_v1",
            "cue_photometry_100hz_v1",
        }
        g = empty_ds.grid("tone_photometry_100hz_v1")
        assert g.grid_type == "sampled_time_axis"
        assert g.anchor_role == "tone"
        assert g.window == (-5.0, 10.0)
        assert g.sample_rate_hz == 100.0
        assert g.n_samples == 1500
        np.testing.assert_array_equal(
            g.time_axis_s, _sampled_time_axis((-5.0, 10.0), 100.0)
        )

    def test_register_custom_grid(self, empty_ds: Dataset):
        handle = empty_ds.begin_run("t", {})
        spec = make_sampled_grid(
            "custom_v1", anchor_role="self", window=(-1.0, 1.0), sample_rate_hz=100.0
        )
        returned = empty_ds.register_grid(spec, run_id=handle.run_id)
        handle.finish(notes="test")
        assert returned == "custom_v1"
        g = empty_ds.grid("custom_v1")
        assert g.n_samples == 200  # extract_epochs convention for (-1, 1) @ 100

    def test_reregister_is_idempotent_in_value(self, empty_ds: Dataset):
        register_default_grids(empty_ds)
        first = empty_ds.grid("tone_photometry_100hz_v1")
        register_default_grids(empty_ds)  # second pass — dedup on grid_id
        second = empty_ds.grid("tone_photometry_100hz_v1")
        # Still exactly 3 rows; hash unchanged.
        import pandas as pd

        df = pd.read_parquet(empty_ds.tables_dir / "analysis_grids.parquet")
        assert len(df) == 3
        np.testing.assert_array_equal(first.time_axis_s, second.time_axis_s)

    def test_persisted_row_has_deterministic_hash(self, empty_ds: Dataset):
        register_default_grids(empty_ds)
        import pandas as pd

        df = pd.read_parquet(empty_ds.tables_dir / "analysis_grids.parquet")
        row = df[df["grid_id"] == "tone_photometry_100hz_v1"].iloc[0]
        expected = _sampled_axis_hash(_sampled_time_axis((-5.0, 10.0), 100.0))
        assert row["time_axis_hash"] == expected
        assert bool(row["approved"]) is True
        assert int(row["n_samples"]) == 1500


# ---------------------------------------------------------------------------
# Error paths
# ---------------------------------------------------------------------------


class TestErrors:
    def test_grid_not_found(self, empty_ds: Dataset):
        register_default_grids(empty_ds)
        with pytest.raises(ValueError, match="No registered grid"):
            empty_ds.grid("does_not_exist")

    def test_grid_missing_table(self, empty_ds: Dataset):
        with pytest.raises(ValueError, match="does not\nexist|does not exist"):
            empty_ds.grid("tone_photometry_100hz_v1")

    def test_register_requires_run_id(self, empty_ds: Dataset):
        spec = make_sampled_grid(
            "x_v1", anchor_role=None, window=(-1.0, 1.0), sample_rate_hz=100.0
        )
        with pytest.raises(ValueError, match="non-empty run_id"):
            empty_ds.register_grid(spec, run_id="")

    def test_register_rejects_inconsistent_n_samples(self, empty_ds: Dataset):
        # Hand-built spec whose n_samples lies about its axis.
        bad = GridSpec(
            grid_id="bad_v1",
            grid_type="sampled_time_axis",
            anchor_role=None,
            window=(-1.0, 1.0),
            sample_rate_hz=100.0,
            bin_width_s=None,
            n_samples=999,  # wrong; should be 200
            time_axis_s=None,
            edges_s=None,
        )
        handle = empty_ds.begin_run("t", {})
        with pytest.raises(ValueError, match="disagrees with the axis"):
            empty_ds.register_grid(bad, run_id=handle.run_id)
        handle.finish()

    def test_register_rejects_non_sampled_type(self, empty_ds: Dataset):
        bingrid = GridSpec(
            grid_id="spk_v1",
            grid_type="bin_edges",
            anchor_role="reward",
            window=(-1.0, 1.0),
            sample_rate_hz=None,
            bin_width_s=0.05,
            n_samples=None,
            time_axis_s=None,
            edges_s=None,
        )
        handle = empty_ds.begin_run("t", {})
        with pytest.raises(NotImplementedError, match="sampled_time_axis"):
            empty_ds.register_grid(bingrid, run_id=handle.run_id)
        handle.finish()


# ---------------------------------------------------------------------------
# Registry safety — registering grids must not clobber the feature registry
# ---------------------------------------------------------------------------


class TestRegisterDefaultGridsPreservesFeatureRegistry:
    """register_default_grids opens and finishes an AnalysisRun. finish()
    persists the in-memory feature registry — which is *empty* in a process
    that only registers grids. The persist must not truncate an on-disk
    feature_registry, or the behavioral trials view goes stale
    (feature:win_stay -> <missing>). Regression for the cold-start
    photometry-then-behavioral bug.
    """

    def test_registering_grids_does_not_truncate_feature_registry(
        self, empty_ds: Dataset
    ):
        import pandas as pd

        from argus.features import (
            WIN_STAY_REGISTRY_RECORD,
            clear_registry,
            persist_registry,
            register_feature,
        )

        # A prior behavioral build persisted win_stay into this data root.
        register_feature(WIN_STAY_REGISTRY_RECORD)
        persist_registry(empty_ds.tables_dir)
        reg_path = empty_ds.tables_dir / "feature_registry.parquet"
        assert set(pd.read_parquet(reg_path)["feature_name"]) == {"win_stay"}

        # Now a photometry process registers grids with an empty registry.
        clear_registry()
        register_default_grids(empty_ds)

        assert set(pd.read_parquet(reg_path)["feature_name"]) == {"win_stay"}, (
            "register_default_grids erased the on-disk feature registry."
        )
