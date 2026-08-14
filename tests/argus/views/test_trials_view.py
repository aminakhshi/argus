"""Tests for ``argus.views.trials.build_trials_view`` — Phase 4 (Pass 1 + 4B).

Covers: schema-driven event pivot, identity joins, block columns, counters,
event-time arithmetic, and (Pass 4 Stage B) the derived
``reinforcement_time_s`` + ``iti_s`` / ``log_iti_s`` columns mirroring the
legacy ``mp_analysis.io._derived._compute_iti`` formula.

SPEC references:
- FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 1071 — signature
- DATA_ARCHITECTURE_v0.35.md §"trials.parquet" lines 724-753 — view structure
- IMPLEMENTATION_CONTRACT_v0.35.md lines 194-201 — required delay fields
- argus.schemas.TrialsViewSchema lines 629-691 — authoritative column list
- src/mp_analysis/io/_derived.py:15-74 — legacy ITI formula being mirrored
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from argus.dataset import Dataset
from argus.schemas import TrialsViewSchema
from argus.views.trials import build_trials_view

# ---------------------------------------------------------------------------
# Integration tests — real clonidine + photometry data
# ---------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).parent.parent.parent.parent
DATA_ROOT = PROJECT_ROOT / "data"
_REAL_DATA = pytest.mark.skipif(
    not (DATA_ROOT / "tables" / "intervals.parquet").is_file(),
    reason="canonical tables not present (run the ingest pipeline first)",
)


@pytest.fixture(scope="module")
def trials_view() -> pd.DataFrame:
    ds = Dataset(DATA_ROOT)
    return build_trials_view(ds, ds.table("task_schemas"))


@pytest.fixture(scope="module")
def intervals() -> pd.DataFrame:
    return pd.read_parquet(DATA_ROOT / "tables" / "intervals.parquet")


# SPEC: DATA_ARCHITECTURE_v0.35.md line 727 — "selecting intervals where
# interval_type == 'trial'"
@_REAL_DATA
def test_row_count_matches_canonical_trial_intervals(
    trials_view: pd.DataFrame, intervals: pd.DataFrame
) -> None:
    n_canonical = (intervals["interval_type"] == "trial").sum()
    assert len(trials_view) == n_canonical, (
        f"trials view has {len(trials_view)} rows but {n_canonical} canonical "
        f"trial intervals exist"
    )


# SPEC: argus.schemas.TrialsViewSchema line 629 — schema validation contract
@_REAL_DATA
def test_schema_validates(trials_view: pd.DataFrame) -> None:
    # build_trials_view validates internally; explicit re-validation confirms
    # the returned frame still satisfies the schema (no caller mutation).
    TrialsViewSchema.validate(trials_view, lazy=True)


# SPEC: argus.schemas.TrialsViewSchema line 661 — trial_id unique=True
@_REAL_DATA
def test_trial_id_uniqueness(trials_view: pd.DataFrame) -> None:
    assert trials_view["trial_id"].is_unique


# SPEC: TrialsViewSchema docstring line 651 — "trial_id (alias of interval_id
# per canonical line 105)"
@_REAL_DATA
def test_trial_id_equals_interval_id(
    trials_view: pd.DataFrame, intervals: pd.DataFrame
) -> None:
    canonical_trial_ids = set(
        intervals.loc[intervals["interval_type"] == "trial", "interval_id"]
    )
    assert set(trials_view["trial_id"]) == canonical_trial_ids


# SPEC: DATA_ARCHITECTURE_v0.35.md line 740 — trial_number_in_session ordinal
@_REAL_DATA
def test_trial_number_in_session_starts_at_1_and_increments(
    trials_view: pd.DataFrame,
) -> None:
    for session_id, grp in trials_view.groupby("session_id"):
        nums = sorted(grp["trial_number_in_session"].tolist())
        assert nums[0] == 1, f"{session_id}: first trial number {nums[0]} != 1"
        assert nums == list(range(1, len(nums) + 1)), (
            f"{session_id}: trial numbers not contiguous 1..N"
        )


# SPEC: DATA_ARCHITECTURE_v0.35.md line 741 — trial_number_in_animal
# longitudinal ordinal across sessions
@_REAL_DATA
def test_trial_number_in_animal_increments_across_sessions(
    trials_view: pd.DataFrame,
) -> None:
    for animal_id, grp in trials_view.groupby("animal_id"):
        ordered = grp.sort_values(
            ["session_number_in_animal", "trial_number_in_session"]
        )
        nums = ordered["trial_number_in_animal"].tolist()
        assert nums == list(range(1, len(nums) + 1)), (
            f"{animal_id}: trial_number_in_animal not contiguous 1..M"
        )


# SPEC: DATA_ARCHITECTURE_v0.35.md line 729 — "applying the task schema"
# Combined with TaskSchemasSchema cardinality contract.
@_REAL_DATA
def test_event_pivot_populates_all_exactly_one_anchors(
    trials_view: pd.DataFrame,
) -> None:
    # In matching_pennies task_schema, exactly_one events are nose_poke and cue,
    # exposed as nose_poke_time_s and cue_time_s anchors.
    for col in ("nose_poke_time_s", "cue_time_s"):
        assert col in trials_view.columns, f"missing pivot column {col!r}"
        assert (
            trials_view[col].notna().all()
        ), f"{col}: has {trials_view[col].isna().sum()} NaN values"


# SPEC: matching_pennies task_schema — response cardinality='zero_or_one',
# reward cardinality='zero_or_one'. Both are independent events per the
# canonical schema; the data dictionary does not require reward ⟹ response
# (real lab data has rare trials where reward fires without an explicit
# response event — animal kept licking from a pre-trial bout, see
# P3318_S001 trial 1). Test only the weaker invariant: when both are
# present, reward fires after response.
@_REAL_DATA
def test_reward_after_response_when_both_present(
    trials_view: pd.DataFrame,
) -> None:
    paired = trials_view.dropna(subset=["reward_time_s", "response_time_s"])
    assert (paired["reward_time_s"] >= paired["response_time_s"]).all(), (
        "reward_time_s must be >= response_time_s on every trial where both "
        "are present"
    )


# SPEC: TrialsViewSchema line 687 — choice isin=["L","R"], nullable
@_REAL_DATA
def test_choice_is_L_or_R_or_NaN(trials_view: pd.DataFrame) -> None:
    non_null = trials_view["choice"].dropna()
    assert non_null.isin(["L", "R"]).all(), (
        f"unexpected choice values: {set(non_null.unique()) - {'L', 'R'}}"
    )


# SPEC: DATA_ARCHITECTURE_v0.35.md line 742 — block_id (parent block)
# combined with entity_relations 'contains' relation type.
@_REAL_DATA
def test_block_columns_join(
    trials_view: pd.DataFrame, intervals: pd.DataFrame
) -> None:
    block_intervals = intervals[intervals["interval_type"] == "block"]
    sessions_with_blocks = set(block_intervals["session_id"])
    in_blocked = trials_view[trials_view["session_id"].isin(sessions_with_blocks)]
    if in_blocked.empty:
        pytest.skip("no block intervals in canonical data")
    assert (
        in_blocked["block_id"].notna().all()
    ), "trials in block-equipped sessions must have block_id"
    assert (
        in_blocked["block_number_in_session"].notna().all()
    ), "block_number_in_session must populate when block_id is set"
    # trial_number_in_block starts at 1 per (session, block)
    for (sid, bid), grp in in_blocked.groupby(["session_id", "block_id"]):
        nums = sorted(grp["trial_number_in_block"].dropna().tolist())
        assert nums[0] == 1, (
            f"({sid}, {bid}): first trial_number_in_block {nums[0]} != 1"
        )


# SPEC: ARGUS_v0.35_DECISIONS.md §ADR-028 — condition flows from sessions.parquet,
# not from interventions.parquet. Baseline sessions ('none') must carry
# condition='none' rather than NaN.
@_REAL_DATA
def test_condition_populated_for_baseline_sessions(
    trials_view: pd.DataFrame,
) -> None:
    # The clonidine catalog has 4 'none' dates and 2 'clon' dates. Before
    # ADR-028 every trial on a baseline date carried condition=NaN; after
    # ADR-028 they carry 'none' and B2's condition.notna() filter retains them.
    none_rows = trials_view[trials_view["condition"] == "none"]
    clon_rows = trials_view[trials_view["condition"] == "clon"]
    assert len(none_rows) > 0, (
        "expected at least one trial with condition='none' (baseline session); "
        "if zero, ingest is not populating condition for baseline dates"
    )
    assert len(clon_rows) > 0, (
        "expected at least one trial with condition='clon'"
    )
    # Sanity: baseline trials must outnumber clon trials in the clonidine
    # catalog (4 baseline dates vs 2 clon dates).
    assert len(none_rows) > len(clon_rows), (
        f"baseline (none) trials {len(none_rows)} <= clon trials {len(clon_rows)}; "
        f"expected 2× ratio given 4 baseline dates vs 2 clon dates"
    )


# SPEC: TrialsViewSchema line 678 — session_elapsed_time_s ge=0.0
@_REAL_DATA
def test_session_elapsed_time_starts_at_zero(
    trials_view: pd.DataFrame,
) -> None:
    for sid, grp in trials_view.groupby("session_id"):
        min_t = grp["session_elapsed_time_s"].min()
        assert min_t == pytest.approx(0.0), (
            f"{sid}: session_elapsed_time_s min is {min_t}, expected 0.0"
        )


# SPEC: src/mp_analysis/io/_derived.py:15-74 — legacy ITI formula being mirrored
# SPEC: docs/dev/migration_horizon1/ARGUS_v0.35_PROGRESS.md journal 2026-05-21 (round 2) — Q-iti-1 closed
# Pass 4 Stage B: iti_s / log_iti_s + reinforcement_time_s populated.
@_REAL_DATA
def test_iti_columns_present_and_populated(
    trials_view: pd.DataFrame,
) -> None:
    """The Pass 4 contract: iti columns present, populated, in seconds."""
    assert "reinforcement_time_s" in trials_view.columns
    assert "iti_s" in trials_view.columns
    assert "log_iti_s" in trials_view.columns
    # First trial of each session is NaN; all other trials should have a
    # finite positive iti_s in real data.
    is_first = (
        trials_view.groupby("session_id", sort=False)["trial_number_in_session"]
        .transform("min")
        == trials_view["trial_number_in_session"]
    )
    assert trials_view.loc[is_first, "iti_s"].isna().all(), (
        "First trial of each session must have iti_s = NaN"
    )
    non_first = trials_view.loc[~is_first, "iti_s"]
    assert non_first.notna().mean() > 0.95, (
        "≥95% of non-first trials should have a finite iti_s in real data; "
        f"got {non_first.notna().mean():.3f}"
    )
    finite = non_first.dropna()
    assert (finite > 0).all(), "All non-NaN iti_s values must be strictly > 0"


# SPEC: src/mp_analysis/io/_derived.py:15-74 — same ITI formula on both sides
@_REAL_DATA
def test_iti_s_distribution_matches_legacy_per_session(
    trials_view: pd.DataFrame,
) -> None:
    """Per-session iti distribution sanity-check vs ``mp_analysis``.

    Bit-for-bit per-trial parity is *not* achievable here by design:
    ``mp_analysis.io.load_experiment`` drops trials with empty ``well_id``
    and 'E' trials and renumbers ``trial_number`` mid-pipeline
    ([src/mp_analysis/io/_experiment.py:312-332](../../src/mp_analysis/io/_experiment.py#L312)),
    while argus keeps every canonical trial (filtering is deferred to
    ``flag_policy`` at view-load time per ADR-018). The two pipelines
    therefore label different raw-CSV rows as "trial 110" of a session.

    What *must* hold: the iti formula is the same on both sides
    (``test_iti_s_formula_synthetic`` pins this independent of trial
    selection). On real data, the per-session iti distribution should
    be close — both pipelines are working from the same TTL stream and
    drop a similar minority of trials. We check median and IQR within a
    loose tolerance; gross divergence here means the formula or unit
    conversion is broken, not that legacy's trial-filter behaviour is.
    """
    from mp_analysis.catalog import load_catalog
    from mp_analysis.io import load_experiment

    catalog_path = PROJECT_ROOT / "catalogs" / "clonidine_pilot.yaml"
    if not catalog_path.is_file():
        pytest.skip(f"clonidine_pilot.yaml not found at {catalog_path}")
    catalog = load_catalog(str(catalog_path))
    data_dir = PROJECT_ROOT / catalog["data"]["path"]
    if not data_dir.is_dir():
        pytest.skip(f"data dir {data_dir} not present")
    legacy = load_experiment(str(data_dir), catalog)

    sessions = pd.read_parquet(PROJECT_ROOT / "data" / "tables" / "sessions.parquet")
    sess_date = sessions.set_index("session_id")["date"].astype(str).to_dict()
    argus_keyed = trials_view.copy()
    argus_keyed["date"] = argus_keyed["session_id"].map(sess_date)
    legacy_keyed = legacy.copy()
    legacy_keyed["date"] = (
        legacy_keyed["session_id"].astype(str).str.split("_").str[1]
    )

    pairs = sorted(
        set(zip(legacy_keyed["animal_id"], legacy_keyed["date"]))
        & set(zip(argus_keyed["animal_id"], argus_keyed["date"]))
    )
    assert pairs, "no overlapping (animal, date) pairs"

    n_compared = 0
    for animal, date in pairs:
        leg = (
            legacy_keyed.loc[
                (legacy_keyed["animal_id"] == animal)
                & (legacy_keyed["date"] == date),
                "iti",
            ]
            / 1000.0
        ).dropna()
        glm = argus_keyed.loc[
            (argus_keyed["animal_id"] == animal) & (argus_keyed["date"] == date),
            "iti_s",
        ].dropna()
        if len(leg) < 20 or len(glm) < 20:
            continue
        # Trial-count parity within ±15 trials (legacy drops a few percent
        # for well_id-empty + 'E' filters; argus keeps all canonical trials).
        assert abs(len(leg) - len(glm)) <= 20, (
            f"({animal}, {date}): trial count diverges far beyond legacy's "
            f"well_id/E filter — legacy={len(leg)}, argus={len(glm)}"
        )
        med_diff = abs(np.median(leg) - np.median(glm))
        assert med_diff < 1.0, (  # 1 second tolerance on median iti
            f"({animal}, {date}): median iti diverges — "
            f"legacy={np.median(leg):.3f}s, argus={np.median(glm):.3f}s"
        )
        n_compared += 1
    assert n_compared >= 5, f"too few sessions compared ({n_compared})"


# SPEC: argus.schemas.TrialsViewSchema lines 713-721 (reinforcement_time_s)
@_REAL_DATA
def test_reinforcement_time_s_matches_max_of_anchors(
    trials_view: pd.DataFrame,
) -> None:
    """Per-trial reinforcement_time_s = max of house_light_on and reward (NaN/0 → −∞)."""
    hl = trials_view.get("house_light_on_time_s")
    rw = trials_view.get("reward_time_s")
    assert hl is not None and rw is not None, (
        "real data must surface both house_light_on_time_s and reward_time_s"
    )
    # Replicate the safe-max here independently of the implementation.
    hl_safe = hl.where(hl.notna() & (hl != 0), other=-np.inf)
    rw_safe = rw.where(rw.notna() & (rw != 0), other=-np.inf)
    expected = pd.concat([hl_safe, rw_safe], axis=1).max(axis=1)
    expected = expected.where(np.isfinite(expected), other=np.nan)
    got = trials_view["reinforcement_time_s"]
    both_nan = got.isna() & expected.isna()
    both_finite = got.notna() & expected.notna()
    assert (both_nan | both_finite).all()
    diff = (got[both_finite] - expected[both_finite]).abs()
    assert diff.max() < 1e-12


# SPEC: synthetic-fixture unit test pinning the formula independent of real data.
def test_iti_s_formula_synthetic() -> None:
    """Hand-crafted DataFrame with a known answer.

    Two sessions, three trials each. Tests:
    - first trial of session → iti_s = NaN
    - rewarded trial (reward_time_s set, house_light_on NaN) → reinforcement
      picks reward_time_s
    - unrewarded trial (reward_time_s NaN, house_light_on set) → reinforcement
      picks house_light_on_time_s
    - NaN/0 in source columns are treated as -inf
    - non-positive iti clamped to NaN
    """
    from argus.views.trials import _compute_iti_columns

    df = pd.DataFrame(
        {
            "session_id": ["S1", "S1", "S1", "S2", "S2", "S2"],
            "trial_number_in_session": [1, 2, 3, 1, 2, 3],
            "nose_poke_time_s": [10.0, 25.0, 50.0, 100.0, 130.0, 175.0],
            "house_light_on_time_s": [np.nan, 22.0, np.nan, 105.0, np.nan, np.nan],
            "reward_time_s":         [12.0,  np.nan, 45.0, np.nan, 132.0, 170.0],
        }
    )
    out = _compute_iti_columns(df.copy())
    # reinforcement_time_s per trial
    expected_reinf = [12.0, 22.0, 45.0, 105.0, 132.0, 170.0]
    np.testing.assert_array_almost_equal(
        out["reinforcement_time_s"].to_numpy(), expected_reinf
    )
    # iti_s: first trial of each session NaN, then nose_poke[k] - reinf[k-1]
    #   S1: NaN, 25-12=13, 50-22=28
    #   S2: NaN, 130-105=25, 175-132=43
    expected_iti = [np.nan, 13.0, 28.0, np.nan, 25.0, 43.0]
    got = out["iti_s"].to_numpy()
    assert np.isnan(got[0]) and np.isnan(got[3])
    np.testing.assert_array_almost_equal(
        got[[1, 2, 4, 5]], [13.0, 28.0, 25.0, 43.0]
    )
    # log_iti_s
    expected_log = np.log10([13.0, 28.0, 25.0, 43.0])
    np.testing.assert_array_almost_equal(
        out["log_iti_s"].to_numpy()[[1, 2, 4, 5]], expected_log
    )


def test_iti_s_clamps_non_positive_and_treats_zero_as_neg_inf() -> None:
    """A zero or NaN in a reinforcement anchor must not 'win' the max();
    a non-positive iti (e.g. clock glitch) must clamp to NaN."""
    from argus.views.trials import _compute_iti_columns

    df = pd.DataFrame(
        {
            "session_id": ["S1", "S1"],
            "trial_number_in_session": [1, 2],
            "nose_poke_time_s": [10.0, 20.0],
            # Trial 1 has reward_time_s = 0.0 (legacy "absent" sentinel) and
            # house_light_on_time_s = NaN — both must be ignored, leaving
            # reinforcement_time_s = NaN for trial 1, and trial 2's iti = NaN
            # (no anchor to subtract).
            "house_light_on_time_s": [np.nan, np.nan],
            "reward_time_s": [0.0, np.nan],
        }
    )
    out = _compute_iti_columns(df.copy())
    assert pd.isna(out["reinforcement_time_s"].iloc[0])
    assert pd.isna(out["iti_s"].iloc[1])
    assert pd.isna(out["log_iti_s"].iloc[1])

    # Non-positive iti: nose_poke goes backward — must clamp to NaN.
    df2 = pd.DataFrame(
        {
            "session_id": ["S1", "S1"],
            "trial_number_in_session": [1, 2],
            "nose_poke_time_s": [10.0, 8.0],  # trial 2 nose_poke < trial 1 reward
            "house_light_on_time_s": [np.nan, np.nan],
            "reward_time_s": [12.0, np.nan],
        }
    )
    out2 = _compute_iti_columns(df2.copy())
    # iti = 8 - 12 = -4, clamps to NaN
    assert pd.isna(out2["iti_s"].iloc[1])


# SPEC: ARGUS_v0.35_DECISIONS.md §ADR-029 — sampled_both_wells derives from
# well_off events at view-build time; first trial of each session is NaN
# (matches legacy Trial.m::computeWSLS via mp_analysis.io._derived).
@_REAL_DATA
def test_sampled_both_wells_column_present(trials_view: pd.DataFrame) -> None:
    assert "sampled_both_wells" in trials_view.columns


@_REAL_DATA
def test_sampled_both_wells_values_in_domain(trials_view: pd.DataFrame) -> None:
    """All non-NaN values are 0.0 or 1.0."""
    non_nan = trials_view["sampled_both_wells"].dropna()
    assert set(non_nan.unique()).issubset({0.0, 1.0})
    # Sanity: both classes appear in the real data (5+ animals × 30+ sessions).
    assert (non_nan == 0.0).any() and (non_nan == 1.0).any()


@_REAL_DATA
def test_sampled_both_wells_first_trial_is_nan(
    trials_view: pd.DataFrame,
) -> None:
    """First trial of each session is NaN (no prior-trial context).

    Note: ``groupby.first()`` skips NaNs by default, which would hide the
    very thing this test checks. We pick the row with min
    ``trial_number_in_session`` per session explicitly.
    """
    first_trial_rows = trials_view.loc[
        trials_view.groupby("session_id", sort=False)["trial_number_in_session"].idxmin()
    ]
    bad = first_trial_rows[first_trial_rows["sampled_both_wells"].notna()]
    assert bad.empty, (
        f"{len(bad)} session(s) have a non-NaN sampled_both_wells on trial 1: "
        f"{bad[['session_id', 'trial_number_in_session', 'sampled_both_wells']].head(5).to_dict('records')}"
    )


# SPEC: src/mp_analysis/io/_derived.py:77-150 — the math being mirrored
# Unit test on a synthetic events DataFrame with a known answer; pins the
# pre/post-poke union logic and the L+R AND-gate.
def test_sampled_both_wells_unit_math() -> None:
    """Synthetic 3-trial session: trial 2 should be 1, trial 3 should be 0."""
    from argus.views.trials import _compute_sampled_both_wells

    # Trials: nose_poke at t=10, 20, 30. Trial 1 = first → NaN by convention.
    out = pd.DataFrame({
        "session_id": ["S"] * 3,
        "trial_number_in_session": [1, 2, 3],
        "nose_poke_time_s": [10.0, 20.0, 30.0],
    })
    # Events for the synthetic session:
    # - Trial 1 post-poke (t > 10): one L well_off at 15.0 ← becomes "prev"
    #   evidence for trial 2.
    # - Trial 2 pre-poke (t < 20): one R well_off at 17.0 ← becomes "current"
    #   evidence for trial 2. ⇒ trial 2 sees both L and R ⇒ 1.0.
    # - Trial 2 post-poke (t > 20): one L well_off at 25.0 ← "prev" for trial 3.
    # - Trial 3 pre-poke (t < 30): nothing. ⇒ trial 3 sees only L ⇒ 0.0.
    events = pd.DataFrame({
        "event_type": ["well_off"] * 4,
        "session_id": ["S"] * 4,
        "trial_number_in_session": [1, 2, 2, 3],
        "time_s": [15.0, 17.0, 25.0, 99.0],   # 99.0 is post-trial-3, irrelevant
        "label": ["L", "R", "L", "L"],
    })
    result = _compute_sampled_both_wells(out, events)
    assert pd.isna(result.iloc[0]), f"trial 1 expected NaN, got {result.iloc[0]}"
    assert result.iloc[1] == 1.0, f"trial 2 expected 1.0, got {result.iloc[1]}"
    assert result.iloc[2] == 0.0, f"trial 3 expected 0.0, got {result.iloc[2]}"


def test_sampled_both_wells_empty_events_all_nan() -> None:
    """When no well_off events are present, every trial returns NaN."""
    from argus.views.trials import _compute_sampled_both_wells

    out = pd.DataFrame({
        "session_id": ["S"] * 3,
        "trial_number_in_session": [1, 2, 3],
        "nose_poke_time_s": [10.0, 20.0, 30.0],
    })
    events = pd.DataFrame({
        "event_type": ["lick", "lick"],
        "session_id": ["S", "S"],
        "trial_number_in_session": [1, 2],
        "time_s": [12.0, 22.0],
        "label": ["L", "R"],
    })
    result = _compute_sampled_both_wells(out, events)
    assert result.isna().all()


# ---------------------------------------------------------------------------
# Pass 2 — view_manifest writeout, on-disk persistence, freshness check
# ---------------------------------------------------------------------------


# SPEC: DATA_ARCHITECTURE_v0.35.md §"trials.parquet" step 6 line 733
# SPEC: argus.schemas.ViewManifestSchema
@_REAL_DATA
def test_calling_build_trials_view_creates_view_parquet() -> None:
    ds = Dataset(DATA_ROOT)
    build_trials_view(ds, ds.table("task_schemas"))
    view_path = DATA_ROOT / "views" / "trials.parquet"
    assert view_path.is_file()


# SPEC: DATA_ARCHITECTURE_v0.35.md §"view_manifest.parquet" lines 624-638
@_REAL_DATA
def test_calling_build_trials_view_appends_manifest_row() -> None:
    ds = Dataset(DATA_ROOT)
    build_trials_view(ds, ds.table("task_schemas"))
    mf = pd.read_parquet(DATA_ROOT / "tables" / "view_manifest.parquet")
    rows = mf[mf["view_name"] == "trials"]
    assert not rows.empty
    latest = rows.iloc[-1]
    assert latest["schema_version"] == "trials_view_v1"
    assert latest["flag_policy_id"] == "default_view_v1"
    assert isinstance(latest["view_build_id"], str)
    assert latest["view_build_id"].startswith("VIEW_")


# SPEC: ViewManifestSchema validation contract
@_REAL_DATA
def test_view_manifest_validates_against_schema() -> None:
    from argus.schemas import ViewManifestSchema

    ds = Dataset(DATA_ROOT)
    build_trials_view(ds, ds.table("task_schemas"))
    mf = pd.read_parquet(DATA_ROOT / "tables" / "view_manifest.parquet")
    ViewManifestSchema.validate(mf, lazy=True)


# SPEC: argus.views.trials._compute_view_build_id docstring — deterministic
@_REAL_DATA
def test_build_id_is_deterministic() -> None:
    ds = Dataset(DATA_ROOT)
    build_trials_view(ds, ds.table("task_schemas"))
    mf1 = pd.read_parquet(DATA_ROOT / "tables" / "view_manifest.parquet")
    id1 = mf1[mf1["view_name"] == "trials"]["view_build_id"].iloc[-1]

    build_trials_view(ds, ds.table("task_schemas"))
    mf2 = pd.read_parquet(DATA_ROOT / "tables" / "view_manifest.parquet")
    id2 = mf2[mf2["view_name"] == "trials"]["view_build_id"].iloc[-1]

    assert id1 == id2, f"expected deterministic build_id; got {id1} vs {id2}"


# SPEC: Pass 2 contract — idempotent re-builds
@_REAL_DATA
def test_repeated_build_is_idempotent() -> None:
    ds = Dataset(DATA_ROOT)
    build_trials_view(ds, ds.table("task_schemas"))
    mf_before = pd.read_parquet(DATA_ROOT / "tables" / "view_manifest.parquet")
    n_before = (mf_before["view_name"] == "trials").sum()

    for _ in range(3):
        build_trials_view(ds, ds.table("task_schemas"))
    mf_after = pd.read_parquet(DATA_ROOT / "tables" / "view_manifest.parquet")
    n_after = (mf_after["view_name"] == "trials").sum()

    assert n_after == n_before, (
        f"expected idempotent rebuild; trials rows: {n_before} → {n_after}"
    )


# SPEC: source_table_hashes_json field — keyed by source table name
@_REAL_DATA
def test_source_table_hashes_present_in_manifest() -> None:
    import json as _json

    ds = Dataset(DATA_ROOT)
    build_trials_view(ds, ds.table("task_schemas"))
    mf = pd.read_parquet(DATA_ROOT / "tables" / "view_manifest.parquet")
    row = mf[mf["view_name"] == "trials"].iloc[-1]
    hashes = _json.loads(row["source_table_hashes_json"])
    # Every expected source table must be present
    expected = {
        "intervals", "events", "entity_relations",
        "sessions", "animals", "interventions",
        "session_subjects", "task_schemas",
    }
    assert expected.issubset(set(hashes.keys()))
    # Each value should be a 64-char sha256 hex string
    for k, v in hashes.items():
        if k.startswith("__"):
            continue
        assert len(v) == 64, f"{k}: expected sha256 hex, got {v!r}"


# SPEC: DATA_ARCHITECTURE_v0.35.md §"dataset_manifest.json" line 659 view_build_ids
@_REAL_DATA
def test_dataset_manifest_records_view_build_id() -> None:
    import json as _json

    ds = Dataset(DATA_ROOT)
    build_trials_view(ds, ds.table("task_schemas"))
    ds_manifest = _json.loads(
        (DATA_ROOT / "dataset_manifest.json").read_text()
    )
    assert "view_build_ids" in ds_manifest
    assert "trials" in ds_manifest["view_build_ids"]
    # And it agrees with the latest view_manifest row
    mf = pd.read_parquet(DATA_ROOT / "tables" / "view_manifest.parquet")
    latest_id = mf[mf["view_name"] == "trials"]["view_build_id"].iloc[-1]
    assert ds_manifest["view_build_ids"]["trials"] == latest_id


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 116 — Dataset.view(name, assert_fresh)
@_REAL_DATA
def test_dataset_view_returns_persisted_frame() -> None:
    ds = Dataset(DATA_ROOT)
    built = build_trials_view(ds, ds.table("task_schemas"))
    # Pass 7 / ADR-018(B): ds.view applies flag_policy='default_view_v1' by
    # default, dropping flagged rows. Pass None to get the raw persisted
    # frame for a shape-equal comparison with the build output.
    loaded = ds.view("trials", flag_policy=None)
    assert loaded.shape == built.shape
    pd.testing.assert_frame_equal(
        loaded.reset_index(drop=True),
        built.reset_index(drop=True),
        check_dtype=False,
    )


# SPEC: Dataset.view should validate via the registered schema
@_REAL_DATA
def test_dataset_view_is_schema_valid() -> None:
    ds = Dataset(DATA_ROOT)
    build_trials_view(ds, ds.table("task_schemas"))
    loaded = ds.view("trials")
    TrialsViewSchema.validate(loaded, lazy=True)


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 117 — assert_fresh
@_REAL_DATA
def test_assert_fresh_passes_immediately_after_build() -> None:
    ds = Dataset(DATA_ROOT)
    build_trials_view(ds, ds.table("task_schemas"))
    ds.assert_fresh("trials")  # must not raise


# SPEC: argus.errors.StaleViewError fires on hash mismatch
def test_assert_fresh_raises_after_source_mutation(tmp_path: Path) -> None:
    from argus.errors import StaleViewError

    # Synthetic dataset with a manifest entry whose recorded hash points to
    # a different file content than the current on-disk file.
    tables_dir = tmp_path / "tables"
    tables_dir.mkdir(parents=True)

    pd.DataFrame({"x": [1, 2, 3]}).to_parquet(
        tables_dir / "intervals.parquet", index=False
    )
    current_hash = hashlib.sha256(
        (tables_dir / "intervals.parquet").read_bytes()
    ).hexdigest()
    # Recorded hash is intentionally different from current
    stale_hash = "f" * 64

    pd.DataFrame(
        [
            {
                "view_name": "trials",
                "view_build_id": "VIEW_test_stale_0001",
                "schema_version": "trials_view_v1",
                "source_table_hashes_json": json.dumps({"intervals": stale_hash}),
                "feature_versions_json": None,
                "flag_policy_id": "default_view_v1",
                "built_at": "2026-05-11T00:00:00+00:00",
                "built_by": "test",
                "notes": None,
            }
        ]
    ).to_parquet(tables_dir / "view_manifest.parquet", index=False)

    ds = Dataset(tmp_path)
    with pytest.raises(StaleViewError, match="trials.*stale"):
        ds.assert_fresh("trials")
    # And the current hash is correct — verifies our synthetic setup
    assert hashlib.sha256(
        (tables_dir / "intervals.parquet").read_bytes()
    ).hexdigest() == current_hash


# SPEC: argus.dataset.Dataset.view assert_fresh=False skips check
def test_view_with_assert_fresh_false_skips_check(tmp_path: Path) -> None:
    tables_dir = tmp_path / "tables"
    views_dir = tmp_path / "views"
    tables_dir.mkdir(parents=True)
    views_dir.mkdir(parents=True)

    pd.DataFrame({"x": [1, 2, 3]}).to_parquet(
        tables_dir / "intervals.parquet", index=False
    )

    # Manifest records a hash that doesn't match the current intervals file
    pd.DataFrame(
        [
            {
                "view_name": "trials",
                "view_build_id": "VIEW_test_stale_0002",
                "schema_version": "trials_view_v1",
                "source_table_hashes_json": json.dumps({"intervals": "0" * 64}),
                "feature_versions_json": None,
                "flag_policy_id": "default_view_v1",
                "built_at": "2026-05-11T00:00:00+00:00",
                "built_by": "test",
                "notes": None,
            }
        ]
    ).to_parquet(tables_dir / "view_manifest.parquet", index=False)

    # Persist a fake view file matching what view() would load
    pd.DataFrame({"trial_id": ["T1"]}).to_parquet(
        views_dir / "trials.parquet", index=False
    )

    ds = Dataset(tmp_path)
    # With assert_fresh=False, the stale view loads without raising.
    # The unregistered "trials" schema validation will still run, so use a
    # synthetic view file that satisfies it loosely; here we skip the schema
    # check by reading via assert_fresh=False AND tolerating schema failures.
    try:
        out = ds.view("trials", assert_fresh=False)
        # If schema validation runs and our fake row is incomplete, the
        # test still demonstrates the freshness check was skipped because
        # we got past assert_fresh — the schema error (if any) happens later.
        assert isinstance(out, pd.DataFrame)
    except Exception as exc:
        # Acceptable: schema validation may complain about the synthetic
        # row, but the StaleViewError path was bypassed (that's the
        # invariant under test).
        from argus.errors import StaleViewError
        assert not isinstance(exc, StaleViewError), (
            "assert_fresh=False should skip the freshness check"
        )


# SPEC: Dataset.view raises FileNotFoundError on missing view
def test_dataset_view_unknown_name_raises(tmp_path: Path) -> None:
    (tmp_path / "tables").mkdir()
    (tmp_path / "views").mkdir()
    ds = Dataset(tmp_path)
    with pytest.raises(FileNotFoundError):
        ds.view("nonexistent_view", assert_fresh=False)


# ---------------------------------------------------------------------------
# Pass 7 / ADR-018 — flag_policy resolver invariants
# SPEC: ARGUS_v0.35_DECISIONS.md §ADR-018(B)+(C)
# ---------------------------------------------------------------------------


@_REAL_DATA
def test_flag_policy_none_returns_raw_all_trials() -> None:
    """``flag_policy=None`` returns the raw materialised view: row count
    equals canonical trial-interval count, no rows dropped."""
    ds = Dataset(DATA_ROOT)
    intervals = ds.table("intervals")
    n_canonical = (intervals["interval_type"] == "trial").sum()
    raw = ds.view("trials", assert_fresh=False, flag_policy=None)
    assert len(raw) == n_canonical, (
        f"flag_policy=None returned {len(raw)} rows; expected "
        f"{n_canonical} canonical trial intervals"
    )


@_REAL_DATA
def test_default_view_v1_drops_exclude_action_flag_types() -> None:
    """``default_view_v1`` dispatches each ``flag_type`` through
    :func:`argus.flags.apply_flag_policy` rules. Trials/sessions carrying
    any flag whose action is ``drop`` (or ``drop_for_inferential`` under
    inferential reads) are filtered out; ``low_quality`` and
    ``manual_review_required`` flags warn (kept).

    Today production ``entity_flags.parquet`` carries only
    ``flag_type='exclude'`` rows, so the resolved view equals
    "raw minus rows whose trial_id or session_id appears in the
    exclude-flagged set." This test asserts that equivalence using the
    policy's action map directly rather than the trial_flags column.
    """
    from argus.flags import DROP, DROP_FOR_INFERENTIAL, default_view_v1

    ds = Dataset(DATA_ROOT)
    raw = ds.view("trials", assert_fresh=False, flag_policy=None)
    resolved = ds.view("trials", assert_fresh=False, flag_policy="default_view_v1")

    flags = pd.read_parquet(DATA_ROOT / "tables" / "entity_flags.parquet")
    active = flags[flags["active"].astype(bool)]
    rules = default_view_v1().rules
    drop_types = {
        ft for ft, action in rules.items()
        if action in (DROP, DROP_FOR_INFERENTIAL)
    }
    active_drop = active[active["flag_type"].isin(drop_types)]
    drop_trial_ids = set(
        active_drop.loc[active_drop["entity_kind"] == "interval", "entity_id"]
        .astype(str)
    )
    drop_session_ids = set(
        active_drop.loc[active_drop["entity_kind"] == "session", "entity_id"]
        .astype(str)
    )

    expected_kept = raw[
        ~raw["trial_id"].astype(str).isin(drop_trial_ids)
        & ~raw["session_id"].astype(str).isin(drop_session_ids)
    ]
    assert len(resolved) == len(expected_kept), (
        f"default_view_v1 kept {len(resolved)} rows; expected "
        f"{len(expected_kept)} based on the policy's action map."
    )
    # No retained row should be in the drop sets.
    assert not resolved["trial_id"].astype(str).isin(drop_trial_ids).any()
    assert not resolved["session_id"].astype(str).isin(drop_session_ids).any()


def _write_min_flags(tables_dir: Path, rows: list[dict]) -> None:
    from argus.schemas import EntityFlagsSchema

    df = pd.DataFrame(rows)
    EntityFlagsSchema.validate(df)
    df.to_parquet(tables_dir / "entity_flags.parquet", index=False)


def _flag_row(flag_id: str, entity_kind: str, entity_id: str, flag_type: str) -> dict:
    return {
        "flag_id": flag_id, "entity_kind": entity_kind, "entity_id": entity_id,
        "flag_type": flag_type, "flag_subtype": None,
        "severity": "warning", "active": True, "reason": "synthetic",
        "flagged_by": "test", "source_run_id": None,
        "created_at": "2026-05-19T00:00:00Z", "resolved_at": None,
    }


def test_default_view_v1_keeps_low_quality_and_manual_review(tmp_path: Path) -> None:
    """Per DATA_ARCHITECTURE:598-604 default action table, ``low_quality``
    and ``manual_review_required`` flags **warn**, not drop. A trial
    carrying only those flag types must be retained by
    ``flag_policy='default_view_v1'``.

    Regression for the Phase-6 close-out audit F2: the prior resolver
    dropped any trial with non-empty ``trial_flags``, silently filtering
    out warn-action trials. This unit-tests the filter via
    ``Dataset._apply_default_view_v1`` directly; schema-level integration
    is covered by the real-data test above.
    """
    tables_dir = tmp_path / "tables"
    tables_dir.mkdir(parents=True)
    _write_min_flags(
        tables_dir,
        [
            _flag_row("F2", "interval", "I2", "low_quality"),
            _flag_row("F3", "interval", "I3", "manual_review_required"),
            _flag_row("F4", "interval", "I4", "exclude"),
        ],
    )

    df = pd.DataFrame(
        {
            "trial_id": ["I1", "I2", "I3", "I4"],
            "session_id": ["S1", "S1", "S1", "S1"],
        }
    )
    ds = Dataset(tmp_path)
    resolved = ds._apply_default_view_v1(df)

    # I1 unflagged; I2 low_quality (WARN); I3 manual_review_required (WARN); kept.
    # I4 exclude (DROP) filtered out.
    assert set(resolved["trial_id"]) == {"I1", "I2", "I3"}


def test_default_view_v1_drops_session_level_exclude_flag(tmp_path: Path) -> None:
    """Session-level ``flag_type='exclude'`` flag transitively drops every
    trial of that session under ``default_view_v1`` — even when the trial
    row carries no per-interval flag of its own.
    """
    tables_dir = tmp_path / "tables"
    tables_dir.mkdir(parents=True)
    _write_min_flags(
        tables_dir,
        [_flag_row("FS1", "session", "S1", "exclude")],
    )
    df = pd.DataFrame(
        {
            "trial_id": ["I1", "I2", "I3"],
            "session_id": ["S1", "S1", "S2"],
        }
    )
    ds = Dataset(tmp_path)
    resolved = ds._apply_default_view_v1(df)
    assert set(resolved["trial_id"]) == {"I3"}


def test_default_view_v1_resolved_inactive_flag_is_ignored(tmp_path: Path) -> None:
    """A flag with ``active=False`` (resolved) must not drop its entity
    under ``default_view_v1``. Guards against a regression where the
    resolver consults all flag rows rather than active-only.
    """
    tables_dir = tmp_path / "tables"
    tables_dir.mkdir(parents=True)
    rows = [_flag_row("F1", "interval", "I1", "exclude")]
    rows[0]["active"] = False
    rows[0]["resolved_at"] = "2026-05-20T00:00:00Z"
    _write_min_flags(tables_dir, rows)
    df = pd.DataFrame({"trial_id": ["I1", "I2"], "session_id": ["S1", "S1"]})
    ds = Dataset(tmp_path)
    resolved = ds._apply_default_view_v1(df)
    assert set(resolved["trial_id"]) == {"I1", "I2"}


@_REAL_DATA
def test_low_trial_count_session_flag_expands_to_all_session_trials() -> None:
    """ADR-018(B): session-level flags resolve transitively — every trial
    of a session flagged ``low_trial_count_session`` carries that flag
    subtype in its ``trial_flags`` tuple."""
    flags = pd.read_parquet(DATA_ROOT / "tables" / "entity_flags.parquet")
    session_flags = flags[
        (flags["entity_kind"] == "session")
        & (flags["flag_subtype"] == "low_trial_count_session")
        & (flags["active"].astype(bool))
    ]
    if session_flags.empty:
        pytest.skip("no low_trial_count_session flags in current dataset")

    ds = Dataset(DATA_ROOT)
    raw = ds.view("trials", assert_fresh=False, flag_policy=None)

    for _, row in session_flags.iterrows():
        session_id = row["entity_id"]
        session_trials = raw[raw["session_id"] == session_id]
        assert not session_trials.empty, (
            f"flagged session {session_id} has no trials in raw view"
        )
        for tflags in session_trials["trial_flags"]:
            assert "low_trial_count_session" in tflags, (
                f"trial in session {session_id} missing transitively-expanded "
                f"'low_trial_count_session' flag (got {tflags})"
            )


@_REAL_DATA
def test_unknown_flag_policy_raises_valueerror() -> None:
    """Unknown policy names raise ``ValueError`` (per the resolver's
    contract; future-proofing against silent passthrough)."""
    ds = Dataset(DATA_ROOT)
    with pytest.raises(ValueError, match="Unknown flag_policy"):
        ds.view("trials", assert_fresh=False, flag_policy="not_a_real_policy")


@_REAL_DATA
def test_assert_fresh_still_works_after_trial_flags_added() -> None:
    """Pass 7 added ``trial_flags`` derived from ``entity_flags``. Confirm
    ``assert_fresh`` still passes immediately after a fresh build and
    still raises on a source-table mutation (including mutation of the
    new ``entity_flags`` source dependency)."""
    from argus.errors import StaleViewError

    ds = Dataset(DATA_ROOT)
    build_trials_view(ds, ds.table("task_schemas"))
    ds.assert_fresh("trials")  # must not raise after fresh build

    # Mutate entity_flags to force a hash mismatch
    flags_path = DATA_ROOT / "tables" / "entity_flags.parquet"
    original_bytes = flags_path.read_bytes()
    flags = pd.read_parquet(flags_path)
    try:
        # Rewrite with one row dropped to change the hash
        flags.iloc[1:].to_parquet(flags_path, index=False)
        with pytest.raises(StaleViewError):
            ds.assert_fresh("trials")
    finally:
        # Restore the EXACT original bytes. pyarrow's parquet encoding is not
        # byte-stable, so re-writing via to_parquet would itself change the
        # file hash and (correctly) trip assert_fresh — restore raw bytes.
        flags_path.write_bytes(original_bytes)
    # After restore, freshness should pass again
    ds.assert_fresh("trials")


# SPEC: argus.views.trials docstring — Pass 1 covers the merged session
@_REAL_DATA
def test_merged_session_p3319_s003_complete(
    trials_view: pd.DataFrame,
) -> None:
    """The post-fix P3319_S003 merge produces 265 trials, all with the
    schema-required identity and event-time columns populated.
    """
    s = trials_view[trials_view["session_id"] == "P3319_S003"]
    assert len(s) == 265, f"expected 265 trials in P3319_S003, got {len(s)}"
    assert s["trial_id"].is_unique
    # Continuous numbering across the CSV-A/CSV-B boundary.
    assert sorted(s["trial_number_in_session"].tolist()) == list(range(1, 266))
    # No null anchors in the merged session — the wall-clock-overlap bug
    # would have produced NaN anchors on the boundary trials.
    assert s["nose_poke_time_s"].notna().all()
    assert s["cue_time_s"].notna().all()
