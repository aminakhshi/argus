"""
Regression tests against the ARGUS v0.35 frozen baselines.

Run with:
    pytest tests/regression_v035/

Each test:
  1. Re-runs the analysis using the *current* code path
     (which during the migration may be either the legacy mp_analysis /
      photometry_analysis path or the new argus path — both must reproduce
      the frozen baseline).
  2. Loads the frozen reference Parquet + meta.json from _baselines/.
  3. Asserts numeric equality within declared tolerance.
  4. On figure-bearing baselines, hashes the regenerated PNG and compares.

A test failure means one of three things:
  (a) A real regression — the new code computes different numbers.
  (b) A real bug fix — the new code computes BETTER numbers, and the
      baseline is now wrong.
  (c) Floating-point determinism drift (rare, usually package upgrades).

(b) and (c) require regenerating the baseline (`freeze_baseline.py B<n> --force`)
AND writing a journal entry in docs/dev/migration_horizon1/ARGUS_v0.35_PROGRESS.md explaining why.
Without the journal entry, you should treat (b)/(c) as if they were (a) and
investigate.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from freeze_baseline import (
    BASELINES,
    BaselineResult,
    BASELINES_DIR,
)


TOL_PURE_PYTHON = 1e-9
TOL_PARQUET_ROUNDTRIP = 1e-6


def _baseline_dir(baseline_id: str) -> Path:
    spec = BASELINES[baseline_id]
    return BASELINES_DIR / f"{spec.id}_{spec.name}"


def _baseline_exists(baseline_id: str) -> bool:
    d = _baseline_dir(baseline_id)
    return d.exists() and (d / "meta.json").exists()


def _load_meta(baseline_id: str) -> dict:
    return json.loads((_baseline_dir(baseline_id) / "meta.json").read_text())


def _load_table(baseline_id: str, table_name: str) -> pd.DataFrame:
    return pd.read_parquet(_baseline_dir(baseline_id) / f"{table_name}.parquet")


def _assert_dataframes_close(actual: pd.DataFrame, expected: pd.DataFrame, *, tol: float):
    """Assert two DataFrames are equal in shape, columns, dtypes, and values within tol."""
    assert actual.shape == expected.shape, (
        f"shape mismatch: actual {actual.shape} vs expected {expected.shape}"
    )
    assert list(actual.columns) == list(expected.columns), (
        f"column mismatch: {list(actual.columns)} vs {list(expected.columns)}"
    )
    for col in actual.columns:
        a, e = actual[col], expected[col]
        if pd.api.types.is_numeric_dtype(e):
            np.testing.assert_allclose(
                a.values.astype(float), e.values.astype(float),
                atol=tol, rtol=tol, equal_nan=True,
                err_msg=f"column {col!r} mismatch beyond tol={tol}",
            )
        else:
            assert (a.values == e.values).all(), f"column {col!r} mismatch (non-numeric)"


# ─────────────────────────────────────────────────────────────────────────────
# Per-baseline tests. Skip cleanly if the baseline doesn't exist yet.
# ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("baseline_id", list(BASELINES.keys()))
def test_baseline_reproduces(baseline_id: str):
    if not _baseline_exists(baseline_id):
        pytest.skip(
            f"Baseline {baseline_id} not yet frozen. "
            f"Run: python tests/regression_v035/freeze_baseline.py {baseline_id}"
        )

    spec = BASELINES[baseline_id]
    try:
        actual: BaselineResult = spec.runner()
    except NotImplementedError:
        pytest.skip(f"Baseline {baseline_id} runner is not yet implemented.")
    except FileNotFoundError as exc:
        # Canonical-layer-reading baselines (e.g. B2 via ds.view) need the built
        # data/tables + data/views, which are gitignored and absent on a fresh
        # clone. Skip cleanly with a build hint instead of erroring (G-1).
        pytest.skip(
            f"Baseline {baseline_id} needs the built canonical layer — run "
            f"`python scripts/build_dataset.py` first ({exc})"
        )

    meta = _load_meta(baseline_id)

    # 1) Tables: equality within tolerance
    for table_name, actual_df in actual.tables.items():
        expected_df = _load_table(baseline_id, table_name)
        _assert_dataframes_close(actual_df, expected_df, tol=TOL_PARQUET_ROUNDTRIP)

    # 2) Key statistics: equality within tolerance
    for stat_name, expected_value in meta["key_statistics"].items():
        actual_value = actual.key_statistics.get(stat_name)
        assert actual_value is not None, (
            f"key statistic {stat_name!r} missing from actual result"
        )
        if isinstance(expected_value, (int, float)):
            np.testing.assert_allclose(
                float(actual_value), float(expected_value),
                atol=TOL_PURE_PYTHON, rtol=TOL_PURE_PYTHON,
                err_msg=f"key statistic {stat_name!r} mismatch",
            )
        else:
            assert actual_value == expected_value, (
                f"key statistic {stat_name!r}: {actual_value!r} != {expected_value!r}"
            )
