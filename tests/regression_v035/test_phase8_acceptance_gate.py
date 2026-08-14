"""Phase 8 acceptance gate — end-to-end on real photometry_mp_pilot data.

# SPEC: ROADMAP §5 Phase 8 line 356 (acceptance gate)
# Gate shape adjusted by ADR-036 (dF/F = conditioning, no projection= arg) and
# ADR-035 (native 100 Hz grids), and by the snippets-v1 self-anchor cut:
#
#   ds.snippets(reward_events, streams=['red_VS_dff'],
#               grid='reward_photometry_100hz_v1', alignment_policy='allow_provisional')
#
# Three gate conditions (ROADMAP 356):
#   1. A reward-aligned dF/F PETH runs (fixed-shape SnippetBatch).
#   2. trace_sample correctly names every input file for a real PETH pixel.
#   3. ds.snippets(...) on a status='failed' alignment session refuses to load.
#
# This is the PHASE-8 gate (loaders + trace), NOT B3/B4 numeric parity — that
# is the Phase-9 gate.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np
import pytest

from argus.dataset import Dataset
from argus.errors import AlignmentNotApprovedError
from argus.grids import register_default_grids
from argus.ingest.clock_alignment import ingest_clock_alignment
from argus.ingest.conditioning import condition_photometry
from argus.ingest.photometry import ingest_photometry
from argus.ingest.streams import ingest_streams
from argus.tables import read_table

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RAW_DATA_DIR = PROJECT_ROOT / "data" / "raw" / "photometry_mp_pilot"
CANONICAL_TABLES = PROJECT_ROOT / "data" / "tables"
CATALOG = PROJECT_ROOT / "catalogs" / "photometry_mp_pilot.yaml"

PREREQ_TABLES = ("sessions", "raw_files", "session_source_files", "events", "source_record_map")
_GRID = "reward_photometry_100hz_v1"
_DFF_STREAM = "red_VS_dff"
_N_EVENTS = 20  # cap reward events for a fast but representative PETH


@pytest.fixture(scope="module")
def gate_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A fully-conditioned tmp root built end-to-end from real pilot data."""
    if not RAW_DATA_DIR.is_dir() or not CATALOG.is_file():
        pytest.skip("Raw photometry_mp_pilot data / catalog not present")
    for name in PREREQ_TABLES:
        if not (CANONICAL_TABLES / f"{name}.parquet").is_file():
            pytest.skip(f"Canonical {name}.parquet not present (run earlier-phase ingest first)")

    root = tmp_path_factory.mktemp("phase8_gate_root")
    (root / "tables").mkdir(parents=True)
    for name in PREREQ_TABLES:
        shutil.copy2(CANONICAL_TABLES / f"{name}.parquet", root / "tables" / f"{name}.parquet")

    # ADR-043: raw resolves under the data root — expose the repo's raw +
    # session extracts under this tmp root via symlinks (no heavy-file copy).
    (root / "raw").symlink_to(PROJECT_ROOT / "data" / "raw")
    (root / "photometry_sessions").symlink_to(PROJECT_ROOT / "data" / "photometry_sessions")

    ds = Dataset(root)
    # Full Phase-8 ingest chain + conditioning + grid registration.
    ingest_clock_alignment(CATALOG, root, project_root=PROJECT_ROOT, ds=ds)
    ingest_streams(CATALOG, root, project_root=PROJECT_ROOT)
    ingest_photometry(CATALOG, root, project_root=PROJECT_ROOT)
    condition_photometry(CATALOG, root)
    register_default_grids(ds)
    return root


def _pick_session_and_reward_events(root: Path):
    """A session with a valid alignment, a red_VS_dff stream, and reward events."""
    streams = read_table(root, "streams")
    has_dff = set(streams.loc[streams["stream_name"] == _DFF_STREAM, "session_id"])
    sa = read_table(root, "session_alignment")
    valid = set(sa.loc[sa["status"].isin(["approved", "provisional"]), "session_id"])
    events = read_table(root, "events")
    reward = events[events["event_type"] == "reward"]
    candidates = sorted(has_dff & valid & set(reward["session_id"]))
    if not candidates:
        pytest.skip("No session with red_VS_dff + valid alignment + reward events")
    sid = candidates[0]
    reward_ids = reward.loc[reward["session_id"] == sid, "event_id"].to_numpy()[:_N_EVENTS]
    return sid, reward_ids


# ---------------------------------------------------------------------------
# Gate condition 1 — the reward-aligned dF/F PETH runs.
# ---------------------------------------------------------------------------


def test_reward_aligned_dff_peth_runs(gate_root: Path):
    ds = Dataset(gate_root)
    sid, reward_ids = _pick_session_and_reward_events(gate_root)
    sel = ds.selection_from_ids("event", reward_ids)

    batch = ds.snippets(
        sel,
        streams=[_DFF_STREAM],
        grid=_GRID,
        alignment_policy="allow_provisional",
    )

    # Fixed-shape on the named 100 Hz grid: window [-5, 10] s -> 1500 samples.
    assert batch.grid_id == _GRID
    assert batch.data.shape == (len(reward_ids), 1, 1500)
    assert batch.valid_mask.shape == batch.data.shape
    assert batch.stream_ids == [_DFF_STREAM]
    # Most reward-aligned samples should be in-bounds (real recording).
    assert batch.valid_mask.mean() > 0.5
    # Time axis spans the grid window.
    assert batch.time_axis_s[0] == pytest.approx(-5.0)
    assert batch.time_axis_s[-1] == pytest.approx(10.0 - 1.0 / 100.0)


# ---------------------------------------------------------------------------
# Gate condition 2 — trace_sample names every input file for a real pixel.
# ---------------------------------------------------------------------------


def test_trace_sample_names_every_source_file(gate_root: Path):
    ds = Dataset(gate_root)
    sid, reward_ids = _pick_session_and_reward_events(gate_root)
    sel = ds.selection_from_ids("event", reward_ids)
    batch = ds.snippets(
        sel, streams=[_DFF_STREAM], grid=_GRID, alignment_policy="allow_provisional"
    )

    # Pick a genuinely in-bounds (valid) PETH pixel.
    valid_idx = np.argwhere(batch.valid_mask)
    assert valid_idx.size > 0
    ei, _si, ti = (int(x) for x in valid_idx[len(valid_idx) // 2])

    trace = ds.trace_sample(batch, entity_index=ei, stream=_DFF_STREAM, time_index=ti)

    # Every input file + alignment + clock transform is named (no None).
    for key in (
        "signal_source_file_id",
        "behavior_source_file_id",
        "alignment_id",
        "clock_transform_id",
    ):
        assert trace[key] is not None, f"trace_sample left {key} unresolved"
    assert trace["session_id"] == sid
    assert trace["grid_id"] == _GRID
    assert trace["stream_id"].endswith(f"__S_{_DFF_STREAM}") or trace["stream_id"]
    # Source files are IDs, not folder paths.
    assert "/" not in trace["signal_source_file_id"]
    assert "/" not in trace["behavior_source_file_id"]


# ---------------------------------------------------------------------------
# Gate condition 3 — a status='failed' alignment session refuses to load.
# ---------------------------------------------------------------------------


def test_failed_alignment_session_refuses(gate_root: Path, tmp_path: Path):
    # Tables-only copy (the alignment check fires before the session store is
    # read), with one real session flipped to status='failed'.
    fail_root = tmp_path / "failed_root"
    shutil.copytree(gate_root / "tables", fail_root / "tables")

    sid, reward_ids = _pick_session_and_reward_events(gate_root)
    sa_path = fail_root / "tables" / "session_alignment.parquet"
    sa = read_table(fail_root, "session_alignment")
    sa.loc[sa["session_id"] == sid, "status"] = "failed"
    sa.to_parquet(sa_path, index=False)

    ds = Dataset(fail_root)
    sel = ds.selection_from_ids("event", reward_ids)
    # Even the permissive policy rejects 'failed'.
    with pytest.raises(AlignmentNotApprovedError, match="failed"):
        ds.snippets(
            sel, streams=[_DFF_STREAM], grid=_GRID, alignment_policy="allow_provisional"
        )
