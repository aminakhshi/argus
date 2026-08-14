"""Aggregate-side flag-policy reporting (ROADMAP §5 Phase 6 line 295).

# SPEC: ROADMAP §5 Phase 6 line 295 — "Selection.aggregate(...) consults
#       the active flag_policy and reports dropped entity counts."
# SPEC: ROADMAP §5 Phase 6 line 301 (Required test #3, aggregate-side
#       satisfaction) — "Flag policy records dropped entity counts."
# SPEC: DATA_ARCHITECTURE_v0.35.md §"entity_flags.parquet" lines 567-582
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from argus import Dataset, Selection
from argus.aggregate import aggregate
from argus.errors import FlagPolicyError, ArgusError


def _build_dataset_with_flagged_intervals(tmp_path: Path) -> Dataset:
    """Build a tmp_path Dataset with 5 intervals + 2 active flags.

    intervals.parquet: I1..I5, all animal P3316. An extra 'metric'
    column carries the value aggregate will average. IntervalsSchema's
    Config.strict=False allows the extra column.

    entity_flags.parquet: I3 carries an active 'exclude' flag; I5
    carries an active 'low_quality' flag. Under default_view_v1,
    'exclude' drops and 'low_quality' warns (does not drop).
    """
    tables = tmp_path / "tables"
    tables.mkdir()

    pd.DataFrame(
        {
            "animal_id": ["P3316"],
            "group_id": ["test/exp"],
            "species": ["rat"],
            "sex": ["male"],
            "date_of_birth": ["2023-06-01"],
            "age_at_start_days": [180.0],
            "weight_at_start_g": [320.0],
            "genotype": [None],
            "surgery_date": [None],
            "notes": [None],
        }
    ).to_parquet(tables / "animals.parquet", index=False)

    # Minimal IntervalsSchema-conformant rows + a 'metric' extra column
    # + an 'animal_id' extra column (the canonical schema has session_id
    # but not animal_id; Config.strict=False allows extras for testing).
    pd.DataFrame(
        {
            "interval_id": [f"I{i}" for i in (1, 2, 3, 4, 5)],
            "interval_type": ["trial"] * 5,
            "label": [None] * 5,
            "session_id": ["S1"] * 5,
            "animal_id": ["P3316"] * 5,
            "start_time_s": [0.0, 1.0, 2.0, 3.0, 4.0],
            "end_time_s": [0.9, 1.9, 2.9, 3.9, 4.9],
            "source": ["test"] * 5,
            "source_ref": [None] * 5,
            "annotation_status": ["approved"] * 5,
            "notes": [None] * 5,
            "metric": [1.0, 2.0, 3.0, 4.0, 5.0],
        }
    ).to_parquet(tables / "intervals.parquet", index=False)

    pd.DataFrame(
        [
            {
                "flag_id": "F1",
                "entity_kind": "interval",
                "entity_id": "I3",
                "flag_type": "exclude",
                "flag_subtype": None,
                "severity": "error",
                "active": True,
                "reason": "outlier",
                "flagged_by": "test",
                "source_run_id": None,
                "created_at": "2026-05-19T00:00:00Z",
                "resolved_at": None,
            },
            {
                "flag_id": "F2",
                "entity_kind": "interval",
                "entity_id": "I5",
                "flag_type": "low_quality",
                "flag_subtype": None,
                "severity": "warning",
                "active": True,
                "reason": "noisy",
                "flagged_by": "test",
                "source_run_id": None,
                "created_at": "2026-05-19T00:00:00Z",
                "resolved_at": None,
            },
        ]
    ).to_parquet(tables / "entity_flags.parquet", index=False)

    return Dataset(tmp_path)


def _interval_selection(ds: Dataset, ids: list[str]) -> Selection:
    return Selection(
        kind="interval",
        ids=np.array(ids),
        label="test",
        _dataset=ds,
    )


def test_aggregate_drops_exclude_flagged_entities_and_reports_counts(tmp_path: Path):
    """SPEC ROADMAP:295 + Required test #3 — aggregate consults policy."""
    ds = _build_dataset_with_flagged_intervals(tmp_path)
    sel = _interval_selection(ds, ["I1", "I2", "I3", "I4", "I5"])

    result = aggregate(sel, "metric", by="animal_id")

    # I3 dropped by exclude (DROP action); I5 not dropped (low_quality=WARN).
    assert not result.dropped.empty
    assert set(result.dropped["flag_type"]) == {"exclude"}
    assert int(result.dropped["n_dropped"].iloc[0]) == 1

    # Mean over {I1,I2,I4,I5} = (1+2+4+5)/4 = 3.0
    expected_mean = float(np.mean([1.0, 2.0, 4.0, 5.0]))
    assert float(result.data["mean"].iloc[0]) == pytest.approx(expected_mean)


def test_aggregate_dropped_empty_when_no_flagged_entities_in_selection(tmp_path: Path):
    """I3 not in selection → no drops."""
    ds = _build_dataset_with_flagged_intervals(tmp_path)
    sel = _interval_selection(ds, ["I1", "I2", "I4"])
    result = aggregate(sel, "metric", by="animal_id")
    assert result.dropped.empty or int(result.dropped["n_dropped"].sum()) == 0
    assert float(result.data["mean"].iloc[0]) == pytest.approx(np.mean([1.0, 2.0, 4.0]))


def test_aggregate_with_flag_policy_none_skips_filtering(tmp_path: Path):
    """flag_policy=None → no flag-side filtering, no dropped reporting."""
    ds = _build_dataset_with_flagged_intervals(tmp_path)
    sel = _interval_selection(ds, ["I1", "I2", "I3", "I4", "I5"])
    result = aggregate(sel, "metric", by="animal_id", flag_policy=None)
    # All 5 entities present in the mean.
    assert float(result.data["mean"].iloc[0]) == pytest.approx(3.0)
    assert result.dropped.empty


def test_aggregate_provenance_carries_flag_policy(tmp_path: Path):
    """provenance must record the flag_policy used, per ANALYSIS_OPERATIONS:283-301."""
    ds = _build_dataset_with_flagged_intervals(tmp_path)
    sel = _interval_selection(ds, ["I1", "I2"])
    result = aggregate(sel, "metric", by="animal_id", flag_policy="default_view_v1")
    assert result.provenance["flag_policy"] == "default_view_v1"


def test_aggregate_rejects_unknown_flag_policy(tmp_path: Path):
    """Phase 6 close-out audit F3: aggregate previously substituted
    default_view_v1 silently for any unknown name, which made the
    provenance row dishonest. Unknown policies now raise.
    """
    ds = _build_dataset_with_flagged_intervals(tmp_path)
    sel = _interval_selection(ds, ["I1", "I2"])
    # SPEC: IMPLEMENTATION_CONTRACT_v0.35.md:145 — invalid flag policy raises
    # the typed FlagPolicyError (a ArgusError subclass), not bare ValueError.
    with pytest.raises(FlagPolicyError, match="unknown policy") as exc_info:
        aggregate(sel, "metric", by="animal_id", flag_policy="strict_qc_v1")
    assert isinstance(exc_info.value, ArgusError)
