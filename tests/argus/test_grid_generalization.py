"""Photometry grid generalization (2026-06-18 handover audit).

``register_default_grids`` is parameterized by sample rate + window so non-100 Hz
/ non-[-5,10] photometry experiments work. The default MUST still produce the
legacy 100 Hz ids + axes (B3/B4 parity), and a non-default rate/window MUST get a
DISTINCT id so a catalog-derived grid can never clobber the defaults in the shared
``analysis_grids.parquet``. Pure unit tests (no data root needed).
"""

from __future__ import annotations

import numpy as np

from argus.grids import DEFAULT_GRIDS, _DEFAULT_WINDOW, _build_grids, make_grid_id


def test_default_grid_ids_unchanged():
    assert [g.grid_id for g in DEFAULT_GRIDS] == [
        "tone_photometry_100hz_v1",
        "reward_photometry_100hz_v1",
        "cue_photometry_100hz_v1",
    ]


def test_make_grid_id_default_window_is_legacy():
    assert make_grid_id("tone", 100.0) == "tone_photometry_100hz_v1"
    assert make_grid_id("tone", 100.0, _DEFAULT_WINDOW) == "tone_photometry_100hz_v1"


def test_nondefault_rate_id_is_distinct():
    assert make_grid_id("tone", 120.0) == "tone_photometry_120hz_v1"
    assert make_grid_id("tone", 120.0) != make_grid_id("tone", 100.0)


def test_nondefault_window_id_cannot_clobber_default():
    gid = make_grid_id("tone", 100.0, (-2.0, 5.0))
    assert gid == "tone_photometry_100hz_w-2_5_v1"
    assert gid != "tone_photometry_100hz_v1"


def test_fractional_rate_id_is_filename_safe():
    assert make_grid_id("tone", 120.5) == "tone_photometry_120p5hz_v1"


def test_built_grid_axis_matches_rate_and_window():
    # [-2, 5] @ 120 Hz: n_pre = round(2*120) = 240, n_post = round(5*120) = 600.
    g = _build_grids((-2.0, 5.0), 120.0)[0]
    assert g.grid_id == "tone_photometry_120hz_w-2_5_v1"
    assert g.sample_rate_hz == 120.0
    assert g.n_samples == 840
    assert abs(g.time_axis_s[0] - (-2.0)) < 1e-9
    assert np.all(np.diff(g.time_axis_s) > 0)


def test_default_grid_axis_unchanged():
    # [-5, 10] @ 100 Hz -> 1500 samples (the B3/B4 parity axis).
    g = DEFAULT_GRIDS[0]
    assert g.n_samples == 1500
    assert g.sample_rate_hz == 100.0
    assert abs(g.time_axis_s[0] - (-5.0)) < 1e-9
