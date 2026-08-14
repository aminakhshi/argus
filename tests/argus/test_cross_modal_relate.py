"""S7 / gap G5 — relate-based cross-modal (photometry event -> behavioral trial).

Verifies ``Dataset.event_trial_features`` attaches a trial's behavioral feature
to each photometry event **via typed IDs through ``entity_relations``**, and
that the result equals the legacy ``(session_id, trial_number_in_session)`` join
on the pilot — proving correctness while using relations, not the forbidden
``trial_number`` merge (hard rule #3).

Read-only against the built ``data`` root; skipped when canonical tables are
absent.

# SPEC: hard rule #3; docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md §5 line 83 (enrich_events -> relate).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from argus.dataset import Dataset
from argus.errors import GrainMismatchError

_ROOT = Path(__file__).resolve().parents[2] / "data"
_PHOTO_SESSION = "P7763_S001"


def _skip_if_no_tables():
    for t in ("entity_relations", "intervals", "events"):
        if not (_ROOT / "tables" / f"{t}.parquet").is_file():
            pytest.skip(f"{t} table not built")
    if not (_ROOT / "views" / "trials.parquet").is_file():
        pytest.skip("trials view not built")


def _cue_events(ds):
    ev = ds.table("events")
    cue = ev[(ev["event_type"] == "cue") & (ev["session_id"] == _PHOTO_SESSION)]
    return cue, ds.selection_from_ids("event", cue["event_id"].to_numpy())


def test_event_trial_features_matches_trial_number_join():
    _skip_if_no_tables()
    ds = Dataset(_ROOT)
    cue, sel = _cue_events(ds)
    if len(sel) == 0:
        pytest.skip("no photometry cue events for the pilot session")

    # ARGUS relate-based path (typed IDs).
    argus_out = ds.event_trial_features(sel, ["win_stay"])
    assert list(argus_out.columns) == ["event_id", "trial_id", "win_stay"]
    assert len(argus_out) == len(cue)  # every cue event resolved to exactly one trial
    assert argus_out["trial_id"].notna().all()

    # Legacy trial_number join (the pattern ARGUS forbids), for the parity check.
    tv = ds.view("trials", assert_fresh=False)
    legacy = cue.merge(
        tv[["session_id", "trial_number_in_session", "win_stay"]],
        on=["session_id", "trial_number_in_session"],
        how="left",
    )[["event_id", "win_stay"]]

    merged = argus_out.merge(legacy, on="event_id", suffixes=("_argus", "_legacy"))
    assert len(merged) == len(cue)
    # win_stay is boolean/nullable; compare with NaN-equality tolerance.
    g = merged["win_stay_argus"].astype("object")
    leg = merged["win_stay_legacy"].astype("object")
    assert (g.fillna("∅") == leg.fillna("∅")).all(), (
        "relate-based event->trial win_stay disagrees with the trial_number join"
    )


def test_unknown_feature_raises():
    _skip_if_no_tables()
    ds = Dataset(_ROOT)
    _, sel = _cue_events(ds)
    if len(sel) == 0:
        pytest.skip("no photometry cue events")
    with pytest.raises(KeyError):
        ds.event_trial_features(sel, ["not_a_feature"])


def test_non_event_selection_raises():
    _skip_if_no_tables()
    ds = Dataset(_ROOT)
    trials = ds.trials()
    with pytest.raises(GrainMismatchError):
        ds.event_trial_features(trials, ["win_stay"])
