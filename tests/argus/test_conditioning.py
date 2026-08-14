"""Tests for photometry dF/F conditioning → derived streams (Phase 8, ADR-036).

# ADR-036: dF/F is conditioning (a derived stream), not a projection.
# Parity anchor: the derived stream must equal
#   photometry_analysis.preprocessing.preprocess(signal, control, fs,
#       method='isosbestic_dff', **params)
# byte-for-byte — the exact call the validated B3 path makes.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from argus.dataset import Dataset
from argus.grids import make_sampled_grid
from argus.ingest.conditioning import condition_photometry
from argus.store._writer import _write_dense_uniform_stream
from argus.store.session_store import SessionStoreReader
from argus.tables import read_table

# Reuse the canonical table-row builders (tests/argus is a package).
from tests.argus.test_dataset_snippets import (
    _event_row,
    _raw_file_row,
    _session_alignment_row,
    _session_row,
    _ssf_row,
    _streams_row,
    _write_table,
)

_SESSION = "P7763_S001"
_ANIMAL = "P7763"
_SOURCE = "raw/test_pilot"
_CHANNELS = ["green", "red_VS", "red_DS", "control"]
_SIGNAL_CHANNELS = ["green", "red_VS", "red_DS"]


def _make_raw_signals(fs: float, n: int) -> dict[str, np.ndarray]:
    """Deterministic raw signals with a *varying* control (IRLS needs variance)."""
    rng = np.random.default_rng(0)
    t = np.arange(n) / fs
    control = (1.0 + 0.10 * np.sin(2 * np.pi * 0.3 * t)
               + 0.02 * rng.standard_normal(n)).astype(np.float64)
    return {
        "control": control,
        "green": (2.0 + 0.5 * control + 0.20 * np.sin(2 * np.pi * 0.7 * t)
                  + 0.02 * rng.standard_normal(n)).astype(np.float64),
        "red_VS": (1.5 + 0.4 * control + 0.10 * np.cos(2 * np.pi * 0.5 * t)).astype(np.float64),
        "red_DS": (1.8 + 0.3 * control + 0.15 * np.sin(2 * np.pi * 0.9 * t)).astype(np.float64),
    }


def _write_catalog(tmp_path: Path, *, method: str = "isosbestic_dff") -> Path:
    catalog = {
        "id": "test_pilot",
        "name": "Test Pilot",
        "year": 2026,
        "pi": "test",
        "data": {"source_path": _SOURCE},
        "photometry": {
            "channels": {
                "green": {"indicator": "GCaMP8m", "measures": "calcium", "region": "VS"},
                "red_VS": {"indicator": "rDA3m", "measures": "dopamine", "region": "VS"},
                "red_DS": {"indicator": "rDA3m", "measures": "dopamine", "region": "DS"},
                "control": {"type": "isosbestic", "wavelength_nm": 425},
            },
        },
        "analysis": {
            "preprocessing": {
                "method": method,
                "lowpass_cutoff_hz": 2.0,
                "isosbestic_method": "irls",
                "normalization": "dff",
            }
        },
    }
    cdir = tmp_path / "catalogs"
    cdir.mkdir(parents=True, exist_ok=True)
    path = cdir / "test_pilot.yaml"
    path.write_text(yaml.safe_dump(catalog))
    return path


def _make_fixture(tmp_path: Path, *, fs: float = 100.0, n: int = 1200):
    """Build a root with raw streams in the store + a conditioning catalog."""
    root = tmp_path / "data"
    root.mkdir(parents=True, exist_ok=True)

    doric_rel = f"{_SOURCE}/{_SESSION}/{_SESSION}_Photometry.doric"
    (root / doric_rel).parent.mkdir(parents=True, exist_ok=True)
    (root / doric_rel).write_bytes(b"")
    doric_id = f"RF_doric_{_SESSION}"

    _write_table(root, "raw_files", pd.DataFrame([_raw_file_row(
        raw_file_id=doric_id, original_path=doric_rel,
        file_kind="photometry_raw", modality="photometry", content_hash="0" * 64,
    )]))
    _write_table(root, "session_source_files", pd.DataFrame([_ssf_row(
        session_id=_SESSION, raw_file_id=doric_id, role="photometry")]))
    _write_table(root, "sessions", pd.DataFrame([_session_row(session_id=_SESSION)]))
    _write_table(root, "session_alignment",
                 pd.DataFrame([_session_alignment_row(session_id=_SESSION)]))
    _write_table(root, "streams", pd.DataFrame(
        [_streams_row(session_id=_SESSION, stream_name=ch, fs=fs) for ch in _CHANNELS]
    ).astype({"n_channels": "Int64", "sample_rate_hz": "float64"}))
    _write_table(root, "events", pd.DataFrame([
        _event_row(event_id="EV000001", session_id=_SESSION, time_s=5.0)
    ]))

    sig = _make_raw_signals(fs, n)
    h5_path = root / "session_store" / _ANIMAL / f"{_SESSION}.h5"
    for ch in _CHANNELS:
        _write_dense_uniform_stream(
            h5_path, stream_id=f"{_SESSION}__S_{ch}", data=sig[ch],
            sample_rate_hz=fs, t0_session_time_s=0.0, channel_labels=(ch,),
            units="V",
            session_attrs={"session_id": _SESSION, "animal_id": _ANIMAL},
            alignment_attrs={"alignment_id": f"{_SESSION}__ALN_v1", "status": "provisional"},
        )

    catalog = _write_catalog(tmp_path, method="isosbestic_dff")
    return root, catalog, sig, fs


class TestParityWithValidatedMath:
    """The derived dF/F stream IS the photometry_analysis math output."""

    def test_dff_matches_preprocess_byte_for_byte(self, tmp_path):
        from photometry_analysis.preprocessing import preprocess

        root, catalog, sig, fs = _make_fixture(tmp_path)
        condition_photometry(catalog, root)

        h5 = root / "session_store" / _ANIMAL / f"{_SESSION}.h5"
        with SessionStoreReader(h5) as r:
            got = r.read_stream(f"{_SESSION}__S_green_dff").data

        expected = preprocess(
            sig["green"], control=sig["control"], fs=fs,
            method="isosbestic_dff", lowpass_cutoff_hz=2.0, isosbestic_method="irls",
        )
        np.testing.assert_array_almost_equal(got, expected, decimal=10)


class TestDerivedStreams:
    def test_writes_three_dff_streams_skips_control(self, tmp_path):
        root, catalog, _, _ = _make_fixture(tmp_path)
        new = condition_photometry(catalog, root)

        assert set(new["stream_name"]) == {"green_dff", "red_VS_dff", "red_DS_dff"}
        assert "control_dff" not in set(new["stream_name"])

        h5 = root / "session_store" / _ANIMAL / f"{_SESSION}.h5"
        with SessionStoreReader(h5) as r:
            present = set(r.list_streams())
        for ch in _SIGNAL_CHANNELS:
            assert f"{_SESSION}__S_{ch}_dff" in present
            assert f"{_SESSION}__S_{ch}" in present  # raw still present
        assert f"{_SESSION}__S_control_dff" not in present

    def test_derived_row_metadata(self, tmp_path):
        root, catalog, _, fs = _make_fixture(tmp_path)
        condition_photometry(catalog, root)

        streams = read_table(root, "streams")
        row = streams[streams["stream_name"] == "green_dff"].iloc[0]
        assert row["modality"] == "photometry"
        assert row["sampling_kind"] == "dense_uniform"
        assert row["units"] == "dF/F"
        assert int(row["n_channels"]) == 1
        assert float(row["sample_rate_hz"]) == fs
        assert row["alignment_id"] == f"{_SESSION}__ALN_v1"  # carried from raw
        assert "isosbestic_dff" in row["notes"] and "run=" in row["notes"]

    def test_opens_analysis_run(self, tmp_path):
        root, catalog, _, _ = _make_fixture(tmp_path)
        condition_photometry(catalog, root)

        runs = read_table(root, "analysis_runs")
        assert (runs["run_name"] == "condition_photometry_dff_v1").any()

    def test_rerun_replaces_without_duplicates(self, tmp_path):
        root, catalog, _, _ = _make_fixture(tmp_path)
        condition_photometry(catalog, root)
        condition_photometry(catalog, root)  # must not raise "already exists"

        streams = read_table(root, "streams")
        dff = streams[streams["stream_name"].str.endswith("_dff")]
        assert len(dff) == 3  # deduped on stream_id, not doubled
        h5 = root / "session_store" / _ANIMAL / f"{_SESSION}.h5"
        with SessionStoreReader(h5) as r:
            assert r.has_stream(f"{_SESSION}__S_green_dff")


class TestSnippetsIntegration:
    """The payoff: a dF/F PETH via the existing grid path, no projection."""

    def test_snippets_on_dff_stream(self, tmp_path):
        root, catalog, _, _ = _make_fixture(tmp_path)
        condition_photometry(catalog, root)

        ds = Dataset(root)
        handle = ds.begin_run("t", {})
        ds.register_grid(
            make_sampled_grid("pm_pm1s_100hz_v1", anchor_role="self",
                              window=(-1.0, 1.0), sample_rate_hz=100.0),
            run_id=handle.run_id,
        )
        handle.finish()

        batch = ds.snippets(
            ds.events(), streams=["green_dff"], grid="pm_pm1s_100hz_v1",
            alignment_policy="allow_provisional",
        )
        assert batch.data.shape == (1, 1, 200)
        assert batch.stream_ids == ["green_dff"]
        assert batch.grid_id == "pm_pm1s_100hz_v1"

        # Snippet values equal the conditioned stream sliced at the anchor.
        h5 = root / "session_store" / _ANIMAL / f"{_SESSION}.h5"
        with SessionStoreReader(h5) as r:
            dff = r.read_stream(f"{_SESSION}__S_green_dff").data
        anchor_t = float(ds.events().table(["time_s"])["time_s"].iloc[0])
        start = int(round((anchor_t - 1.0) * 100.0))
        np.testing.assert_array_almost_equal(
            batch.data[0, 0, :], dff[start:start + 200], decimal=10
        )


class TestEdgeCases:
    def test_behavioral_only_catalog_returns_empty(self, tmp_path):
        root, catalog, _, _ = _make_fixture(tmp_path)
        # Strip the photometry section.
        c = yaml.safe_load(catalog.read_text())
        c.pop("photometry")
        catalog.write_text(yaml.safe_dump(c))
        out = condition_photometry(catalog, root)
        assert out.empty

    def test_unsupported_method_raises(self, tmp_path):
        root, catalog, _, _ = _make_fixture(tmp_path)
        c = yaml.safe_load(catalog.read_text())
        c["analysis"]["preprocessing"]["method"] = "moving_avg_zscore"
        catalog.write_text(yaml.safe_dump(c))
        with pytest.raises(NotImplementedError, match="isosbestic_dff"):
            condition_photometry(catalog, root)


def test_condition_photometry_no_control_channel_warns(tmp_path: Path):
    """PH8-06 regression: the no-isosbestic-control branch referenced an
    undefined ``yaml_path`` (a latent NameError that masked the real
    warning); it must instead warn and return empty streams.

    # SPEC: ADR-036 (dF/F conditioning); regression for audit item PH8-06.
    """
    catalog_yaml = tmp_path / "nocontrol.yaml"
    catalog_yaml.write_text(
        "photometry:\n"
        "  channels:\n"
        "    green: {indicator: GCaMP8m, measures: calcium}\n"
        "analysis:\n"
        "  preprocessing: {method: isosbestic_dff}\n"
    )
    with pytest.warns(UserWarning, match="isosbestic control"):
        out = condition_photometry(catalog_yaml, root=tmp_path)
    assert out.empty
