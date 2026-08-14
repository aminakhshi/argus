"""Validate the mp_analysis pipeline against the golden dataset.

Loads the pre-generated golden CSV files, runs the standard analysis pipeline,
and compares every metric against the values stored in golden_expected.json.

Exit 0 if all checks pass; exit 1 with a detailed diff if any fail.

Usage (from the project root)::

    python tests/golden/validate_golden.py

Or run as a pytest module::

    pytest tests/golden/validate_golden.py -v
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

# ---------------------------------------------------------------------------
# Ensure package is importable when run directly
# ---------------------------------------------------------------------------
_REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent
if str(_REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "src"))

import mp_analysis.catalog as mp_catalog
import mp_analysis.io as mp_io
import mp_analysis.metrics as mp_metrics

GOLDEN_DIR   = Path(__file__).parent
DATA_DIR     = GOLDEN_DIR / "data"
CATALOG_PATH = GOLDEN_DIR / "golden_catalog.yaml"
EXPECTED_PATH = GOLDEN_DIR / "golden_expected.json"

TOLERANCE = 1e-4  # absolute tolerance for floating-point comparisons


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _load_pipeline():
    """Run the full load → WSLS → session-metrics pipeline."""
    catalog = mp_catalog.load_catalog(CATALOG_PATH)
    df = mp_io.load_experiment(DATA_DIR, catalog)
    df = mp_metrics.add_wsls(df, variant="all")
    df = mp_metrics.add_session_metrics(df, entropy_window=4, wsls_variant="all")
    return df


def _check(name: str, actual, expected, failures: list[str]) -> None:
    """Compare *actual* to *expected* within TOLERANCE; record failures."""
    if isinstance(expected, float):
        ok = abs(actual - expected) <= TOLERANCE
    elif isinstance(expected, int):
        ok = actual == expected
    elif isinstance(expected, list):
        ok = sorted(actual) == sorted(expected)
    else:
        ok = actual == expected

    if not ok:
        failures.append(f"  {name}: expected {expected!r}, got {actual!r}")


# ---------------------------------------------------------------------------
# Validation logic (also importable as pytest functions)
# ---------------------------------------------------------------------------

def validate(df=None, expected: dict | None = None) -> list[str]:
    """Run all golden-dataset checks.

    Parameters
    ----------
    df : pd.DataFrame, optional
        Pre-loaded pipeline DataFrame.  Loaded from golden files if None.
    expected : dict, optional
        Pre-loaded expected values dict.  Loaded from JSON if None.

    Returns
    -------
    list[str]
        Failure messages.  Empty list means all checks passed.
    """
    if df is None:
        df = _load_pipeline()
    if expected is None:
        with open(EXPECTED_PATH) as fh:
            expected = json.load(fh)

    failures: list[str] = []

    # -- Top-level checks ---------------------------------------------------
    _check("n_animals",      df["animal_id"].nunique(),  expected["n_animals"],      failures)
    _check("n_sessions",     df["session_id"].nunique(), expected["n_sessions"],     failures)
    _check("n_trials_total", len(df),                    expected["n_trials_total"], failures)
    _check("conditions",     sorted(df["condition"].dropna().unique().tolist()),
           expected["conditions"], failures)

    # -- Per-condition checks -----------------------------------------------
    for cond, exp_cond in expected["per_condition"].items():
        cdf = df[df["condition"] == cond]
        if cdf.empty:
            failures.append(f"  condition '{cond}': no rows found in DataFrame")
            continue

        prefix = f"condition '{cond}'"

        _check(f"{prefix} n_sessions",
               cdf["session_id"].nunique(), exp_cond["n_sessions"], failures)
        _check(f"{prefix} n_trials",
               len(cdf), exp_cond["n_trials"], failures)

        # Trial-level WSLS means
        _check(f"{prefix} win_stay_mean",
               float(cdf["win_stay"].mean(skipna=True)),
               exp_cond["win_stay_mean"], failures)
        _check(f"{prefix} lose_switch_mean",
               float(cdf["lose_switch"].mean(skipna=True)),
               exp_cond["lose_switch_mean"], failures)

        # Session-level metric means (first value per session, then average)
        for metric in ("session_performance", "session_prob_win_stay",
                       "session_prob_lose_switch", "session_prob_r",
                       "session_num_trials"):
            key = f"{metric}_mean"
            if key not in exp_cond:
                continue
            actual = float(cdf.groupby("session_id")[metric].first().mean())
            _check(f"{prefix} {key}", actual, exp_cond[key], failures)

    return failures


# ---------------------------------------------------------------------------
# pytest entry point
# ---------------------------------------------------------------------------

def test_golden_dataset():
    """pytest-compatible golden-dataset regression test."""
    failures = validate()
    assert not failures, "Golden dataset validation FAILED:\n" + "\n".join(failures)


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def main() -> int:
    print("Running golden dataset validation …")
    try:
        failures = validate()
    except Exception as exc:
        print(f"\nERROR: Pipeline raised an exception:\n  {exc}")
        return 1

    if failures:
        print(f"\nFAILED — {len(failures)} check(s) did not match:")
        for msg in failures:
            print(msg)
        return 1

    print("Golden dataset validation PASSED ✓")
    return 0


if __name__ == "__main__":
    sys.exit(main())
