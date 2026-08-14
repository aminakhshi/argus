"""Generate the golden dataset CSV files and expected-values JSON.

Run this script once (from any directory) to (re-)create:
  tests/golden/data/P1001_2099_01_01_10_00_00.csv   (treatment, animal 1)
  tests/golden/data/P1001_2099_01_02_10_00_00.csv   (control,   animal 1)
  tests/golden/data/P1002_2099_01_01_11_00_00.csv   (treatment, animal 2)
  tests/golden/data/P1002_2099_01_02_11_00_00.csv   (control,   animal 2)
  tests/golden/golden_expected.json

The trial sequences are deterministic: same sequence for both animals within
each condition (but different sequences across conditions).  Expected values
are computed by running the standard pipeline so they act as frozen reference
values for future regression tests.

Design goals
------------
* Treatment:  win-stay ≈ 0.60,  lose-switch = 0.50 (trial-level)
* Control:    win-stay = 0.40,  lose-switch = 0.50 (trial-level)
* 20 trials per session after E-trial removal, 2 animals × 2 sessions = 80 trials
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

# ---------------------------------------------------------------------------
# Make the package importable when run directly
# ---------------------------------------------------------------------------
_REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent
if str(_REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "src"))

import mp_analysis.catalog as mp_catalog
import mp_analysis.io as mp_io
import mp_analysis.metrics as mp_metrics

# ---------------------------------------------------------------------------
# Trial sequences
# ---------------------------------------------------------------------------
# Each sequence is 21 entries: 1 E-trial + 20 regular trials.
# Format: list of (well_id, error_flg, rewarded_well) tuples.
# E trial: rewarded_well='E', always correct (error_flg=0).
# Regular trials: rewarded_well = well_id if win, else the other well.

def _seq(well_ids: list[str], error_flags: list[int]) -> list[tuple]:
    """Build full trial tuples from well_id list and error_flag list."""
    rows = [("L", 0, "E")]  # E trial (always first, always L, always rewarded)
    for w, e in zip(well_ids, error_flags):
        rew = w if e == 0 else ("R" if w == "L" else "L")
        rows.append((w, e, rew))
    return rows


# Treatment: designed for trial-level WS = 9/15 = 0.600, LS = 2/4 = 0.500
#
# Sequence (0-indexed positions 0-19, 1-indexed after add_wsls shift=1):
#   Positions with losses (error=1): 4, 9, 12, 15, 19
#   win_stay defined at 15 positions; 9 ones → WS = 9/15 = 0.600
#   lose_switch defined at 4 positions (5,10,13,16); values 1,1,0,0 → LS = 0.500
TREATMENT_WELLS  = list("LLLLRLLLLRLLRRRLLLLR")  # 20 chars
TREATMENT_ERRORS = [0,0,0,0,1,0,0,0,0,1,0,0,1,0,0,1,0,0,0,1]
TREATMENT_SEQ    = _seq(TREATMENT_WELLS, TREATMENT_ERRORS)

# Control: designed for trial-level WS = 6/15 = 0.400, LS = 2/4 = 0.500
#
# Sequence (0-indexed positions 0-19):
#   Positions with losses (error=1): 4, 8, 12, 16
#   win_stay defined at 15 positions; 6 ones → WS = 6/15 = 0.400
#   lose_switch defined at 4 positions (5,9,13,17); values 0,0,1,1 → LS = 0.500
CONTROL_WELLS  = list("LRLLRRRLRRLRRLRRLRRR")  # 20 chars
CONTROL_ERRORS = [0,0,0,0,1,0,0,0,1,0,0,0,1,0,0,0,1,0,0,0]
CONTROL_SEQ    = _seq(CONTROL_WELLS, CONTROL_ERRORS)

# ---------------------------------------------------------------------------
# CSV helpers
# ---------------------------------------------------------------------------

def _timestamps(trial_idx: int) -> dict:
    """Generate realistic timestamps (ms) for trial at 1-indexed position.

    ITI (computed after E removal) ≈ 8300 ms for wins, 8500 ms for losses.
    This places ITI comfortably within the typical [1000, 50000] ms range used
    by the analysis, allowing ITI regression tests to work.
    """
    base = trial_idx * 10_000           # trial_start_ts = i * 10 s
    odor_on  = base + 3_000             # animal pokes odor port 3 s after start
    tone_on  = odor_on + 500            # go signal 500 ms later
    odor_off = tone_on + 200            # animal leaves odor port
    well_on  = odor_off + 300           # enters well
    hl_on    = well_on + 500            # house light on (trial end marker)
    return {
        "trial_start_ts": base,
        "odor_port_on_ts": odor_on,
        "tone_on_ts": tone_on,
        "odor_port_off_ts": odor_off,
        "well_on_ts": well_on,
        "house_light_on_ts": hl_on,
    }


def _build_csv_df(sequence: list[tuple]) -> pd.DataFrame:
    """Build a DataFrame matching the raw CSV format (with leading-space quirk).

    The last row is intentionally left all-NaN/blank to match the real CSV
    'always empty last row' quirk that load_session drops.
    """
    rows = []
    for i, (well, error, rew_well) in enumerate(sequence, start=1):
        ts = _timestamps(i)
        # Determine reward timestamps
        l_rew = ts["well_on_ts"] + 200 if (well == "L" and error == 0) else ""
        r_rew = ts["well_on_ts"] + 200 if (well == "R" and error == 0) else ""
        # E trial gets L reward regardless
        if rew_well == "E":
            l_rew = ts["well_on_ts"] + 200
            r_rew = ""
        rows.append({
            " rewarded_well":        f" {rew_well}",
            " well_id":              f" {well}",
            " error_flg":            f" {error}",
            " trial_start_ts":       ts["trial_start_ts"],
            " odor_port_on_ts":      ts["odor_port_on_ts"],
            " tone_on_ts":           ts["tone_on_ts"],
            " odor_port_off_ts":     ts["odor_port_off_ts"],
            " well_on_ts":           ts["well_on_ts"],
            " house_light_on_ts":    ts["house_light_on_ts"],
            " L_reward_ts":          l_rew,
            " R_reward_ts":          r_rew,
            " L_well_all_off_ts":    "",
            " R_well_all_off_ts":    "",
        })
    # Add empty last row (the CSV quirk)
    rows.append({col: "" for col in rows[0]})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Write CSV files
# ---------------------------------------------------------------------------

def write_csv(filepath: Path, sequence: list[tuple]) -> None:
    df = _build_csv_df(sequence)
    filepath.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(filepath, index=False)


# ---------------------------------------------------------------------------
# Main: generate files and compute expected values
# ---------------------------------------------------------------------------

def main() -> None:
    golden_dir = Path(__file__).parent
    data_dir   = golden_dir / "data"
    catalog_path = golden_dir / "golden_catalog.yaml"

    # -- Write CSVs ---------------------------------------------------------
    sessions = [
        ("P1001", "2099_01_01", "10_00_00", TREATMENT_SEQ),
        ("P1001", "2099_01_02", "10_00_00", CONTROL_SEQ),
        ("P1002", "2099_01_01", "11_00_00", TREATMENT_SEQ),
        ("P1002", "2099_01_02", "11_00_00", CONTROL_SEQ),
    ]
    for animal, date_str, time_str, seq in sessions:
        fname = f"{animal}_{date_str}_{time_str}.csv"
        write_csv(data_dir / fname, seq)
        print(f"  Wrote {fname}")

    # -- Load through pipeline ---------------------------------------------
    catalog = mp_catalog.load_catalog(catalog_path)
    df = mp_io.load_experiment(data_dir, catalog)
    df = mp_metrics.add_wsls(df, variant="all")
    df = mp_metrics.add_session_metrics(df, entropy_window=4, wsls_variant="all")

    # -- Compute expected values -------------------------------------------
    expected: dict = {
        "n_animals":      int(df["animal_id"].nunique()),
        "n_sessions":     int(df["session_id"].nunique()),
        "n_trials_total": int(len(df)),
        "conditions":     sorted(df["condition"].dropna().unique().tolist()),
        "per_condition":  {},
        "_note": (
            "Values are computed by the mp_analysis pipeline from the deterministic "
            "trial sequences defined in make_golden.py.  They serve as frozen reference "
            "values for regression tests.  Re-run make_golden.py only when intentionally "
            "changing the golden sequences or pipeline logic."
        ),
    }

    for cond in expected["conditions"]:
        cdf = df[df["condition"] == cond]
        expected["per_condition"][cond] = {
            "n_sessions":               int(cdf["session_id"].nunique()),
            "n_trials":                 int(len(cdf)),
            # Trial-level WSLS means (NaN rows excluded by nanmean)
            "win_stay_mean":            round(float(cdf["win_stay"].mean(skipna=True)), 6),
            "lose_switch_mean":         round(float(cdf["lose_switch"].mean(skipna=True)), 6),
            # Session-level metric means (one value per session)
            "session_performance_mean": round(
                float(cdf.groupby("session_id")["session_performance"].first().mean()), 6
            ),
            "session_prob_win_stay_mean": round(
                float(cdf.groupby("session_id")["session_prob_win_stay"].first().mean()), 6
            ),
            "session_prob_lose_switch_mean": round(
                float(cdf.groupby("session_id")["session_prob_lose_switch"].first().mean()), 6
            ),
            "session_prob_r_mean": round(
                float(cdf.groupby("session_id")["session_prob_r"].first().mean()), 6
            ),
            "session_num_trials_mean":  round(
                float(cdf.groupby("session_id")["session_num_trials"].first().mean()), 6
            ),
        }

    out_path = golden_dir / "golden_expected.json"
    with open(out_path, "w") as fh:
        json.dump(expected, fh, indent=2)
    print(f"\nWrote {out_path}")

    # -- Print summary ------------------------------------------------------
    print("\n=== Golden dataset summary ===")
    print(f"  Animals:  {expected['n_animals']}")
    print(f"  Sessions: {expected['n_sessions']}")
    print(f"  Trials:   {expected['n_trials_total']}")
    for cond, vals in expected["per_condition"].items():
        print(f"\n  Condition '{cond}':")
        for k, v in vals.items():
            print(f"    {k}: {v}")


if __name__ == "__main__":
    main()
