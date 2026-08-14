"""Tests for argus.ingest.metadata — Phase 2 catalog ingest.

All tests use the real ``clonidine_pilot.yaml`` catalog so that the
expected row-counts and field values are derived from actual lab data,
not a synthetic fixture.  This is intentional: a mismatch between test
expectations and the real catalog is itself a useful signal.

Known counts for clonidine_pilot (post-ADR-026 merge policy applied;
P3319 / 2024-05-16 is the hardware-reset same-day double, merged into
one canonical session ``P3319_S003`` with recording_start_time = 15:40:14
and 267 trials concatenated across the two CSVs):
  groups       : 1  ("all")
  animals      : 5  (P3316, P3317, P3318, P3319, P3332)
  tasks        : 1  ("matching_pennies")
  active dates : 6  (clon ×2, none ×4)
  sessions     : 30 (5 animals × 6 dates; P3319's same-day double on
                     2024-05-16 is merged into one row per ADR-026. Includes
                     ONE placeholder row, P3316_S003 — P3316 did not record on
                     the 2024-05-16 clon date; the slot is held for ADR-025
                     cross-animal day-N alignment, has_recording=False.)
  interventions:  9 (5 animals × 2 clon dates = 10 minus the P3316_S003
                     placeholder, which asserts no drug administration; ADR-045)
  session_subj : 29 (one primary-role row per session with has_recording —
                     the placeholder is excluded so counts are exact; ADR-045)
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from argus.ingest.metadata import ingest_catalog

# ---------------------------------------------------------------------------
# Fixture — catalog path
# ---------------------------------------------------------------------------

CATALOG_PATH = Path(__file__).parent.parent.parent / "catalogs" / "clonidine_pilot.yaml"


@pytest.fixture(scope="module")
def catalog_path() -> Path:
    if not CATALOG_PATH.is_file():
        pytest.skip("clonidine_pilot.yaml not found — skipping ingest tests")
    return CATALOG_PATH


_REPO = Path(__file__).resolve().parents[2]


def _link_raw(root: Path) -> Path:
    """ADR-043: expose the repo's raw under a tmp data *root* (symlink, no copy).

    Raw resolves under the data root, so ingest tests that build into a tmp
    root need ``<root>/raw`` (and the legacy ``photometry_sessions/``).
    """
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    if not (root / "raw").exists():
        (root / "raw").symlink_to(_REPO / "data" / "raw")
    sess = _REPO / "data" / "photometry_sessions"
    if sess.is_dir() and not (root / "photometry_sessions").exists():
        (root / "photometry_sessions").symlink_to(sess)
    return root


@pytest.fixture(scope="module")
def tables(tmp_path_factory: pytest.TempPathFactory, catalog_path: Path) -> dict[str, pd.DataFrame]:
    root = _link_raw(tmp_path_factory.mktemp("ingest_root"))
    return ingest_catalog(catalog_path, root)


@pytest.fixture(scope="module")
def root_with_tables(tmp_path_factory: pytest.TempPathFactory, catalog_path: Path) -> Path:
    root = _link_raw(tmp_path_factory.mktemp("ingest_root2"))
    ingest_catalog(catalog_path, root)
    return root


# ---------------------------------------------------------------------------
# Smoke: all tables returned and files written
# ---------------------------------------------------------------------------


def test_returns_expected_table_names(tables):
    # entity_flags added per ADR-021 (catalog-excluded animals are flag rows,
    # not a boolean column on animals.parquet).
    assert set(tables.keys()) == {
        "groups", "animals", "tasks", "sessions", "interventions",
        "session_subjects", "entity_flags",
    }


def test_parquet_files_written(root_with_tables):
    for name in (
        "groups", "animals", "tasks", "sessions", "interventions",
        "session_subjects", "entity_flags",
    ):
        assert (root_with_tables / "tables" / f"{name}.parquet").is_file()


def test_dataset_manifest_written(root_with_tables):
    manifest_path = root_with_tables / "dataset_manifest.json"
    assert manifest_path.is_file()
    manifest = json.loads(manifest_path.read_text())
    assert "clonidine_pilot" in manifest["ingested_catalogs"]
    assert "table_hashes" in manifest
    assert set(manifest["table_hashes"].keys()) >= {
        "groups", "animals", "tasks", "sessions", "interventions", "session_subjects"
    }


def test_dataset_manifest_includes_phase3_tables_after_full_ingest(
    tmp_path_factory: pytest.TempPathFactory,
):
    """After Phase 3 ingest functions run, the manifest must include hashes
    for the Phase 3 canonical tables (intervals, events, entity_relations,
    source_record_map, task_schemas) — Phase 4 view-freshness depends on
    these being recorded."""
    if not CATALOG_PATH.is_file():
        pytest.skip("clonidine_pilot.yaml not found")
    project_root = Path(__file__).parent.parent.parent
    raw_clon = project_root / "data" / "raw" / "clonidine_pilot"
    if not raw_clon.is_dir():
        pytest.skip("real clonidine data not present")

    from argus.ingest.raw_files import ingest_raw_files
    from argus.ingest.task_schema import compile_task_schemas
    from argus.ingest.annotations import (
        ingest_annotations, ingest_block_intervals,
        ingest_entity_relations, ingest_events, ingest_source_record_map,
    )
    import warnings

    root = _link_raw(tmp_path_factory.mktemp("manifest_root") / "data")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        ingest_catalog(CATALOG_PATH, root, project_root=project_root)
        ingest_raw_files(CATALOG_PATH, root, project_root=project_root)
        compile_task_schemas(project_root / "catalogs" / "task_schemas", root)
        ingest_annotations(CATALOG_PATH, root, project_root=project_root)
        ingest_block_intervals(CATALOG_PATH, root, project_root=project_root)
        ingest_events(CATALOG_PATH, root, project_root=project_root)
        ingest_entity_relations(CATALOG_PATH, root, project_root=project_root)
        ingest_source_record_map(CATALOG_PATH, root, project_root=project_root)

    manifest = json.loads((root / "dataset_manifest.json").read_text())
    expected = {
        "groups", "animals", "tasks", "sessions", "interventions",
        "session_subjects", "raw_files", "ingest_runs", "session_source_files",
        "intervals", "events", "entity_relations", "source_record_map",
        "task_schemas",
    }
    assert set(manifest["table_hashes"].keys()) >= expected, (
        f"Manifest missing hashes for: "
        f"{expected - set(manifest['table_hashes'].keys())}"
    )
    # software_version reflects Phase 3 once Phase 3 tables are hashed.
    assert manifest["software_version"] == "argus-0.35-phase-3"
    # Each hash is a 64-char hex string (sha256).
    for name, h in manifest["table_hashes"].items():
        assert len(h) == 64, f"{name}: expected sha256 hex, got {h!r}"


# ---------------------------------------------------------------------------
# Row-count checks (clonidine_pilot-specific)
# ---------------------------------------------------------------------------


def test_groups_row_count(tables):
    assert len(tables["groups"]) == 1


def test_animals_row_count(tables):
    assert len(tables["animals"]) == 5


def test_tasks_row_count(tables):
    assert len(tables["tasks"]) == 1


def test_sessions_row_count(tables):
    # 5 animals × 6 active dates; P3319 / 2024-05-16's same-day double is
    # merged into one row per ADR-026.
    assert len(tables["sessions"]) == 30


def test_interventions_row_count(tables):
    # 5 animals × 2 clon dates = 10, minus the P3316_S003 placeholder (P3316
    # did not record on 2024-05-16): a placeholder asserts no drug
    # administration, so no intervention is synthesized for it (ADR-045). The
    # P3319 merged clonidine session has one intervention row (was two when
    # split under ADR-016).
    assert len(tables["interventions"]) == 9


def test_session_subjects_row_count(tables):
    # One primary-role row per session that actually recorded. 30 session rows
    # minus the P3316_S003 placeholder (has_recording=False) = 29 (ADR-045).
    assert len(tables["session_subjects"]) == 29


# ---------------------------------------------------------------------------
# Primary-key uniqueness
# ---------------------------------------------------------------------------


def test_group_id_unique(tables):
    assert tables["groups"]["group_id"].is_unique


def test_animal_id_unique(tables):
    assert tables["animals"]["animal_id"].is_unique


def test_task_id_unique(tables):
    assert tables["tasks"]["task_id"].is_unique


def test_session_id_unique(tables):
    assert tables["sessions"]["session_id"].is_unique


def test_intervention_id_unique(tables):
    assert tables["interventions"]["intervention_id"].is_unique


# ---------------------------------------------------------------------------
# Foreign-key checks
# ---------------------------------------------------------------------------


def test_animals_group_ids_in_groups(tables):
    valid = set(tables["groups"]["group_id"])
    actual = set(tables["animals"]["group_id"])
    assert actual <= valid, f"Unknown group_ids in animals: {actual - valid}"


def test_sessions_animal_ids_in_animals(tables):
    valid = set(tables["animals"]["animal_id"])
    actual = set(tables["sessions"]["primary_animal_id"].dropna())
    assert actual <= valid, f"Unknown animal_ids in sessions: {actual - valid}"


def test_sessions_task_ids_in_tasks(tables):
    valid = set(tables["tasks"]["task_id"])
    actual = set(tables["sessions"]["primary_task_id"].dropna())
    assert actual <= valid, f"Unknown task_ids in sessions: {actual - valid}"


def test_interventions_session_ids_in_sessions(tables):
    valid = set(tables["sessions"]["session_id"])
    actual = set(tables["interventions"]["session_id"].dropna())
    assert actual <= valid, f"Unknown session_ids in interventions: {actual - valid}"


def test_interventions_animal_ids_in_animals(tables):
    valid = set(tables["animals"]["animal_id"])
    actual = set(tables["interventions"]["animal_id"].dropna())
    assert actual <= valid, f"Unknown animal_ids in interventions: {actual - valid}"


def test_session_subjects_session_ids_in_sessions(tables):
    valid = set(tables["sessions"]["session_id"])
    actual = set(tables["session_subjects"]["session_id"])
    assert actual <= valid, f"Unknown session_ids in session_subjects: {actual - valid}"


def test_session_subjects_animal_ids_in_animals(tables):
    valid = set(tables["animals"]["animal_id"])
    actual = set(tables["session_subjects"]["animal_id"])
    assert actual <= valid, f"Unknown animal_ids in session_subjects: {actual - valid}"


# ---------------------------------------------------------------------------
# Content checks
# ---------------------------------------------------------------------------


def test_known_animals_present(tables):
    ids = set(tables["animals"]["animal_id"])
    assert ids == {"P3316", "P3317", "P3318", "P3319", "P3332"}


def test_excluded_dummy_animal_absent(tables):
    # P1111 is a test/dummy — not in any group, must not appear in animals
    assert "P1111" not in tables["animals"]["animal_id"].values


def test_animals_schema_has_no_is_excluded_column(tables):
    """Per ADR-021 (supersedes ADR-012): exclusion is expressed via entity_flags,
    not as a column on animals.parquet. SPEC: DATA_ARCHITECTURE_v0.35.md §22."""
    assert "is_excluded" not in tables["animals"].columns
    assert "exclusion_reason" not in tables["animals"].columns


def test_active_animals_have_no_exclusion_flag(tables):
    """clonidine_pilot has no enrolled animals in catalog exclusions, so no
    flag_type='exclude', entity_kind='animal' rows should be emitted."""
    flags = tables["entity_flags"]
    animal_excludes = flags[
        (flags["entity_kind"] == "animal") & (flags["flag_type"] == "exclude")
    ]
    assert len(animal_excludes) == 0


def test_exclusion_emits_entity_flag_for_enrolled_excluded_animal(tmp_path):
    """An animal in BOTH a group AND exclusions.animals stays in animals.parquet
    AND gets an entity_flags row (ADR-021 / SPEC: DATA_ARCHITECTURE_v0.35.md §22)."""
    catalog_text = """
id: excl_test
name: Exclusion test
year: 2025
pi: Test
species: rat
sex: male
task: matching_pennies
groups:
  all:
    animals: [P0001, P0002]
conditions:
  what_varies: Drug
  values:
    drug:
      dates: ["2025-01-10"]
    none:
      dates: ["2025-01-11"]
data:
  path: data/raw/excl_test
  format: csv
exclusions:
  animals:
    - id: P0002
      reason: habituation failure
analysis:
  min_trials_per_session: 80
  max_trial_in_session: 180
  wsls_variant: all
  entropy_window: 4
  trial_bin_size: 20
  time_bin_seconds: 300
  iti:
    lose_switch:
      bin_start_ms: 1
      bin_step_ms: 700
      bin_end_ms: 50000
      poly_order: 1
      min_trials_per_bin: 60
      regression_max_time_ms: 11000
"""
    catalog_path = tmp_path / "excl_test.yaml"
    catalog_path.write_text(catalog_text)
    root = tmp_path / "root"
    root.mkdir()

    result = ingest_catalog(catalog_path, root, project_root=tmp_path)

    # Both animals appear in animals.parquet.
    animals = result["animals"]
    assert set(animals["animal_id"]) == {"P0001", "P0002"}

    # Exactly one entity_flag row for P0002, none for P0001.
    flags = result["entity_flags"]
    assert len(flags) == 1
    row = flags.iloc[0]
    assert row["entity_kind"] == "animal"
    assert row["entity_id"] == "P0002"
    assert row["flag_type"] == "exclude"
    assert row["flag_subtype"] == "catalog_exclusion"
    assert row["reason"] == "habituation failure"
    assert row["flagged_by"] == "argus.ingest.metadata"
    assert bool(row["active"]) is True


def test_task_name(tables):
    assert tables["tasks"]["task_name"].iloc[0] == "matching_pennies"


def test_task_family(tables):
    assert tables["tasks"]["task_family"].iloc[0] == "operant"


def test_group_id_name(tables):
    assert tables["groups"]["group_id"].iloc[0] == "clonidine_pilot/all"


def test_session_id_format(tables):
    # SPEC: ADR-025 — session_id is `<animal>_S<digits>` with an optional
    # lowercase letter suffix when same-day acquisitions share a session number.
    import re
    pat = re.compile(r"^[A-Z][A-Za-z0-9]*\d+_S\d+[a-z]?$")
    assert tables["sessions"]["session_id"].apply(lambda s: bool(pat.match(s))).all()


def test_p3319_double_acquisition_merged_to_single_session(tables):
    """SPEC: ADR-025 + ADR-026 — P3319 / 2024-05-16 had two acquisitions
    (15:40 + 15:53). The clonidine catalog declares a `merge` override
    (hardware reset), so they collapse to one canonical ``P3319_S003``
    row with ``recording_start_time = "15:40:14"`` (earliest CSV) and
    ``session_number_in_animal = 3``."""
    p3319 = tables["sessions"][tables["sessions"]["primary_animal_id"] == "P3319"]
    same_day = p3319[p3319["date"] == "2024-05-16"]
    assert len(same_day) == 1, (
        f"Expected 1 merged P3319 row on 2024-05-16, got {len(same_day)}"
    )
    row = same_day.iloc[0]
    assert row["session_id"] == "P3319_S003"
    assert row["recording_start_time"] == "15:40:14"
    assert row["session_number_in_animal"] == 3
    # Subsequent dates do NOT skip a number: 2024-05-17 = 4, 05-19 = 5, 05-20 = 6.
    later = (
        p3319[p3319["date"].isin(["2024-05-17", "2024-05-19", "2024-05-20"])]
        .sort_values("date")
    )
    assert list(later["session_id"]) == ["P3319_S004", "P3319_S005", "P3319_S006"]
    assert list(later["session_number_in_animal"]) == [4, 5, 6]


def test_cross_animal_day_n_alignment(tables):
    """SPEC: ADR-025 — load-bearing invariant.

    On any calendar date, every animal that was recorded should carry the
    same ``session_number_in_animal`` for that date. After Pass F applies
    the merge override, P3319's 2024-05-16 row is single (not duplicate)
    but still session_number_in_animal = 3, matching the other animals'
    third active date.
    """
    sessions = tables["sessions"]
    on_date = sessions[sessions["date"] == "2024-05-16"]
    assert set(on_date["primary_animal_id"]) == {"P3316", "P3317", "P3318", "P3319", "P3332"}
    assert set(on_date["session_number_in_animal"]) == {3}


def test_p3319_session_numbers_date_counted(tables):
    """SPEC: ADR-025 + ADR-026 — P3319 has 6 rows (6 distinct dates;
    2024-05-16's same-day double is merged into a single row). Session
    numbers run 1..6 with no duplicates."""
    p3319 = tables["sessions"][
        tables["sessions"]["primary_animal_id"] == "P3319"
    ].sort_values(["session_number_in_animal", "session_id"])
    assert list(p3319["session_number_in_animal"]) == [1, 2, 3, 4, 5, 6]


def test_recording_start_time_present_for_merged_session(tables):
    """The recording_start_time column must be populated for clonidine
    sessions where on-disk files exist. For the merged P3319 session it
    carries CSV A's start time (15:40:14)."""
    cols = tables["sessions"].columns
    assert "recording_start_time" in cols
    p3319 = tables["sessions"][tables["sessions"]["primary_animal_id"] == "P3319"]
    same_day_times = set(
        p3319.loc[p3319["date"] == "2024-05-16", "recording_start_time"]
    )
    assert same_day_times == {"15:40:14"}


def test_sessions_cover_all_active_dates(tables):
    # Active dates: 2024-05-13, -14, -16, -17, -19, -20
    expected = {
        "2024-05-13", "2024-05-14", "2024-05-16",
        "2024-05-17", "2024-05-19", "2024-05-20",
    }
    actual = set(tables["sessions"]["date"])
    assert actual == expected


def test_interventions_only_on_clon_dates(tables):
    clon_dates = {"2024-05-16", "2024-05-19"}
    actual = set(tables["interventions"]["session_id"])
    # Each intervention session_id encodes animal + session_number; recover dates via sessions join
    merged = tables["interventions"].merge(
        tables["sessions"][["session_id", "date"]],
        on="session_id",
        how="left",
    )
    assert set(merged["date"]) == clon_dates


def test_interventions_agent_is_clon(tables):
    assert (tables["interventions"]["agent"] == "clon").all()


# ---------------------------------------------------------------------------
# ADR-028 — `condition` column on sessions.parquet
# SPEC: ARGUS_v0.35_DECISIONS.md §ADR-028
# SPEC: DATA_ARCHITECTURE_v0.35.md §"sessions.parquet" line 247-260 (silent on
#       condition; ADR-028 fills the gap)
# ---------------------------------------------------------------------------


def test_sessions_have_condition_column(tables):
    assert "condition" in tables["sessions"].columns


def test_sessions_condition_for_clon_dates(tables):
    # Catalog: 2024-05-16 and 2024-05-19 are the two `clon` dates.
    s = tables["sessions"]
    clon_rows = s[s["date"].isin(["2024-05-16", "2024-05-19"])]
    # Every clon-date row must carry condition='clon' (post-ADR-026 merge
    # collapses P3319's same-day double, but the surviving row still has
    # date=2024-05-16 and is clon).
    assert (clon_rows["condition"] == "clon").all(), (
        f"Found non-clon conditions on clon dates: "
        f"{clon_rows['condition'].value_counts().to_dict()}"
    )


def test_sessions_condition_for_baseline_dates(tables):
    # Catalog: 2024-05-13, -14, -17, -20 are the four `none` (baseline /
    # washout) dates.
    s = tables["sessions"]
    base_dates = {"2024-05-13", "2024-05-14", "2024-05-17", "2024-05-20"}
    base_rows = s[s["date"].isin(base_dates)]
    assert (base_rows["condition"] == "none").all(), (
        f"Found non-'none' conditions on baseline dates: "
        f"{base_rows['condition'].value_counts(dropna=False).to_dict()}"
    )


def test_sessions_condition_counts(tables):
    # 5 animals × 2 clon dates = 10 clon-condition rows. 5 animals × 4 none
    # dates = 20 none-condition rows. Total = 30, matching test_sessions_row_count.
    counts = tables["sessions"]["condition"].value_counts(dropna=False).to_dict()
    assert counts.get("clon") == 10
    assert counts.get("none") == 20


def test_session_subjects_all_primary_role(tables):
    assert (tables["session_subjects"]["subject_role"] == "primary").all()


def test_animals_species(tables):
    assert (tables["animals"]["species"] == "rat").all()


def test_animals_sex(tables):
    assert (tables["animals"]["sex"] == "male").all()


# ---------------------------------------------------------------------------
# Pandera schema validation — round-trip through parquet
# ---------------------------------------------------------------------------


def test_parquet_round_trip_validates(root_with_tables):
    """Tables written to disk must pass registered pandera schemas."""
    from argus.tables import read_table

    for name in ("groups", "animals", "tasks", "sessions", "interventions", "session_subjects"):
        # read_table validates against registered schema if one exists
        df = read_table(root_with_tables, name)
        assert isinstance(df, pd.DataFrame)
        assert len(df) > 0


# ---------------------------------------------------------------------------
# Multi-catalog integration — both production catalogs into one shared root
# ---------------------------------------------------------------------------

PHOT_CATALOG_PATH = Path(__file__).parent.parent.parent / "catalogs" / "photometry_mp_pilot.yaml"


@pytest.fixture(scope="module")
def shared_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Root with both production catalogs ingested."""
    if not CATALOG_PATH.is_file() or not PHOT_CATALOG_PATH.is_file():
        pytest.skip("Both production catalogs required for multi-catalog tests")
    root = _link_raw(tmp_path_factory.mktemp("shared_root"))
    ingest_catalog(CATALOG_PATH, root)
    ingest_catalog(PHOT_CATALOG_PATH, root)
    return root


@pytest.fixture(scope="module")
def shared_tables(shared_root: Path) -> dict[str, pd.DataFrame]:
    return {
        name: pd.read_parquet(shared_root / "tables" / f"{name}.parquet")
        for name in ("groups", "animals", "tasks", "sessions",
                     "interventions", "session_subjects")
    }


def test_multi_catalog_group_count(shared_tables):
    assert len(shared_tables["groups"]) == 2


def test_multi_catalog_group_ids_namespaced(shared_tables):
    ids = set(shared_tables["groups"]["group_id"])
    assert "clonidine_pilot/all" in ids
    assert "photometry_mp_pilot/all" in ids


def test_multi_catalog_animal_count(shared_tables):
    # 5 clonidine + 4 photometry (P7757, P7760, P7761, P7763)
    assert len(shared_tables["animals"]) == 9


def test_multi_catalog_animal_ids_unique(shared_tables):
    assert shared_tables["animals"]["animal_id"].is_unique


def test_multi_catalog_task_deduped(shared_tables):
    # Both catalogs use matching_pennies — one row only
    assert len(shared_tables["tasks"]) == 1
    assert shared_tables["tasks"]["task_id"].iloc[0] == "matching_pennies"


def test_multi_catalog_session_count(shared_tables):
    # 30 clonidine (P3319 same-day double merged per ADR-026) + 10 photometry = 40
    assert len(shared_tables["sessions"]) == 40


def test_multi_catalog_session_ids_unique(shared_tables):
    assert shared_tables["sessions"]["session_id"].is_unique


def test_multi_catalog_animals_fk_to_groups(shared_tables):
    valid_groups = set(shared_tables["groups"]["group_id"])
    actual_groups = set(shared_tables["animals"]["group_id"])
    assert actual_groups <= valid_groups


def test_multi_catalog_idempotent(tmp_path_factory: pytest.TempPathFactory) -> None:
    """Running both catalogs twice must not duplicate rows."""
    if not CATALOG_PATH.is_file() or not PHOT_CATALOG_PATH.is_file():
        pytest.skip("Both production catalogs required")
    root = _link_raw(tmp_path_factory.mktemp("idem_root"))
    for _ in range(2):
        ingest_catalog(CATALOG_PATH, root)
        ingest_catalog(PHOT_CATALOG_PATH, root)
    animals = pd.read_parquet(root / "tables" / "animals.parquet")
    sessions = pd.read_parquet(root / "tables" / "sessions.parquet")
    assert animals["animal_id"].is_unique
    assert sessions["session_id"].is_unique
    assert len(animals) == 9
    assert len(sessions) == 40


# ---------------------------------------------------------------------------
# ADR-026 — same-day acquisition policy wiring (Pass D)
# ---------------------------------------------------------------------------


def _write_clonidine_with_sessions_block(
    tmp_path: Path, sessions_block: dict | None
) -> Path:
    """Copy the real clonidine catalog to a tmp YAML, replacing its
    ``sessions:`` block with *sessions_block* (or removing it if None).
    Returns the tmp YAML path.

    The real catalog declares its own ``sessions:`` block (the P3319 merge
    override added in Pass F). Tests that want to exercise non-merge
    policies must explicitly opt out via this helper.
    """
    import yaml as _yaml
    with CATALOG_PATH.open() as fh:
        cat = _yaml.safe_load(fh)
    cat.pop("sessions", None)
    if sessions_block is not None:
        cat["sessions"] = sessions_block
    out = tmp_path / "clonidine_pilot_test.yaml"
    with out.open("w") as fh:
        _yaml.safe_dump(cat, fh)
    return out


@pytest.fixture
def tmp_project_root(tmp_path: Path) -> Path:
    """Symlink the real raw-data folder into a tmp project root so the
    catalog's relative `data.path` resolves correctly under
    ``project_root=<tmp>``."""
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "data").symlink_to(
        (Path(__file__).parent.parent.parent / "data").resolve()
    )
    (proj / "catalogs").mkdir()
    # ADR-043: the default-policy tests pass root=tmp_path; raw resolves under
    # the data root, so expose the repo's raw under tmp_path as well.
    _link_raw(tmp_path)
    return proj


def test_ingest_default_policy_separate_matches_pass_a_behavior(
    tmp_path: Path, tmp_project_root: Path
) -> None:
    """SPEC: ADR-026 §"Decision" item (1) — a catalog with no `sessions:`
    block defaults to `separate`, which reproduces the Pass-A output for
    the clonidine corpus."""
    if not CATALOG_PATH.is_file():
        pytest.skip("clonidine_pilot.yaml not found")
    yaml_path = _write_clonidine_with_sessions_block(
        tmp_project_root / "catalogs", sessions_block=None
    )
    tables = ingest_catalog(yaml_path, tmp_path, project_root=tmp_project_root)
    same_day = tables["sessions"][
        (tables["sessions"]["primary_animal_id"] == "P3319")
        & (tables["sessions"]["date"] == "2024-05-16")
    ].sort_values("recording_start_time")
    assert list(same_day["session_id"]) == ["P3319_S003a", "P3319_S003b"]


def test_ingest_explicit_separate_override_is_idempotent(
    tmp_path: Path, tmp_project_root: Path
) -> None:
    """SPEC: ADR-026 §"Decision" item (2) — declaring `policy: separate`
    explicitly for a (animal, date) pair produces the same sessions table
    as relying on the default."""
    if not CATALOG_PATH.is_file():
        pytest.skip("clonidine_pilot.yaml not found")
    sessions_block = {
        "same_day_default": "separate",
        "same_day_overrides": [
            {
                "animal_id": "P3319",
                "date": "2024-05-16",
                "policy": "separate",
                "reason": "Explicit; should match the default behavior",
            }
        ],
    }
    yaml_path = _write_clonidine_with_sessions_block(
        tmp_project_root / "catalogs", sessions_block
    )
    tables = ingest_catalog(yaml_path, tmp_path, project_root=tmp_project_root)
    same_day = tables["sessions"][
        (tables["sessions"]["primary_animal_id"] == "P3319")
        & (tables["sessions"]["date"] == "2024-05-16")
    ].sort_values("recording_start_time")
    assert list(same_day["session_id"]) == ["P3319_S003a", "P3319_S003b"]
    assert list(same_day["session_number_in_animal"]) == [3, 3]


def test_ingest_merge_policy_emits_single_session_row(
    tmp_path: Path, tmp_project_root: Path
) -> None:
    """SPEC: ADR-026 §"Decision" item (3) — under `policy: merge` the
    same-day pair collapses to a single ``sessions.parquet`` row with no
    suffix, ``recording_start_time = CSV A's start time`` (earliest by
    acquisition timestamp), and ``session_number_in_animal`` = the
    date-counted value from ADR-025."""
    if not CATALOG_PATH.is_file():
        pytest.skip("clonidine_pilot.yaml not found")
    sessions_block = {
        "same_day_overrides": [
            {
                "animal_id": "P3319",
                "date": "2024-05-16",
                "policy": "merge",
                "reason": "Hardware reset between trials 121 and 122",
            }
        ],
    }
    yaml_path = _write_clonidine_with_sessions_block(
        tmp_project_root / "catalogs", sessions_block
    )
    tables = ingest_catalog(yaml_path, tmp_path, project_root=tmp_project_root)
    p3319 = tables["sessions"][
        (tables["sessions"]["primary_animal_id"] == "P3319")
        & (tables["sessions"]["date"] == "2024-05-16")
    ]
    assert len(p3319) == 1, f"Expected 1 merged row, got {len(p3319)}"
    row = p3319.iloc[0]
    assert row["session_id"] == "P3319_S003"
    assert row["session_number_in_animal"] == 3
    assert row["recording_start_time"] == "15:40:14"  # earliest CSV


def test_ingest_merge_total_session_count_drops_by_one(
    tmp_path: Path, tmp_project_root: Path
) -> None:
    """SPEC: ADR-026 §"Consequences" — applying `policy: merge` to P3319's
    same-day double collapses the 31-row clonidine sessions table to 30
    rows. (B2 baseline update; ADR-026 + ADR-025.)"""
    if not CATALOG_PATH.is_file():
        pytest.skip("clonidine_pilot.yaml not found")
    sessions_block = {
        "same_day_overrides": [
            {"animal_id": "P3319", "date": "2024-05-16", "policy": "merge"},
        ],
    }
    yaml_path = _write_clonidine_with_sessions_block(
        tmp_project_root / "catalogs", sessions_block
    )
    tables = ingest_catalog(yaml_path, tmp_path, project_root=tmp_project_root)
    assert len(tables["sessions"]) == 30


def test_ingest_merge_p3319_subsequent_dates_still_number_4_to_6(
    tmp_path: Path, tmp_project_root: Path
) -> None:
    """SPEC: ADR-025 — under `policy: merge`, P3319's session_numbers run
    1..6 (one per distinct date, no skip), and the cross-animal alignment
    property is preserved: 2024-05-17 → 4, 05-19 → 5, 05-20 → 6."""
    if not CATALOG_PATH.is_file():
        pytest.skip("clonidine_pilot.yaml not found")
    sessions_block = {
        "same_day_overrides": [
            {"animal_id": "P3319", "date": "2024-05-16", "policy": "merge"},
        ],
    }
    yaml_path = _write_clonidine_with_sessions_block(
        tmp_project_root / "catalogs", sessions_block
    )
    tables = ingest_catalog(yaml_path, tmp_path, project_root=tmp_project_root)
    p3319 = tables["sessions"][
        tables["sessions"]["primary_animal_id"] == "P3319"
    ].sort_values("session_number_in_animal")
    assert list(p3319["session_number_in_animal"]) == [1, 2, 3, 4, 5, 6]
    later = p3319[p3319["date"].isin(["2024-05-17", "2024-05-19", "2024-05-20"])]
    assert list(later["session_number_in_animal"]) == [4, 5, 6]


def test_ingest_rejects_malformed_sessions_block(
    tmp_path: Path, tmp_project_root: Path
) -> None:
    """SPEC: ADR-026 — `validate_same_day_policy` runs at ingest entry,
    so malformed `sessions:` blocks fail before any tables are built."""
    from argus.errors import CatalogValidationError
    if not CATALOG_PATH.is_file():
        pytest.skip("clonidine_pilot.yaml not found")
    sessions_block = {
        "same_day_overrides": [
            {"animal_id": "P3319", "date": "2024-05-16", "policy": "split"},
        ],
    }
    yaml_path = _write_clonidine_with_sessions_block(
        tmp_project_root / "catalogs", sessions_block
    )
    with pytest.raises(CatalogValidationError, match="policy must be one of"):
        ingest_catalog(yaml_path, tmp_path, project_root=tmp_project_root)


def test_multi_catalog_manifest_lists_both(shared_root: Path) -> None:
    import json
    manifest = json.loads((shared_root / "dataset_manifest.json").read_text())
    assert "dataset_id" in manifest
    assert "clonidine_pilot" in manifest["ingested_catalogs"]
    assert "photometry_mp_pilot" in manifest["ingested_catalogs"]


# ---------------------------------------------------------------------------
# ADR-026 — full-pipeline merge integration (Pass E2/E3/E4)
# ---------------------------------------------------------------------------


def test_full_pipeline_under_merge_routes_per_csv_provenance(
    tmp_path: Path, tmp_project_root: Path
) -> None:
    """SPEC: ADR-026 §"Decision" item (3) + Pass E4 — under ``policy: merge``,
    ``source_record_map`` entries for the merged session must split between
    CSV A's ``raw_file_id`` (trials 1..N) and CSV B's ``raw_file_id``
    (trials N+1..N+M). This is the load-bearing provenance property of
    the merge case: each canonical entity traces back to the original CSV
    it was extracted from, not a single collapsed representative.
    """
    if not CATALOG_PATH.is_file():
        pytest.skip("clonidine_pilot.yaml not found")
    raw_clon = tmp_project_root / "data" / "raw" / "clonidine_pilot"
    if not raw_clon.is_dir():
        pytest.skip("real clonidine raw data not present")

    from argus.ingest.raw_files import ingest_raw_files
    from argus.ingest.annotations import (
        ingest_annotations,
        ingest_block_intervals,
        ingest_events,
        ingest_entity_relations,
        ingest_source_record_map,
    )
    import warnings as _w

    sessions_block = {
        "same_day_overrides": [
            {"animal_id": "P3319", "date": "2024-05-16", "policy": "merge"},
        ],
    }
    yaml_path = _write_clonidine_with_sessions_block(
        tmp_project_root / "catalogs", sessions_block
    )

    root = _link_raw(tmp_path / "data")  # ADR-043: raw under the data root
    with _w.catch_warnings():
        _w.simplefilter("ignore")
        ingest_catalog(yaml_path, root, project_root=tmp_project_root)
        ingest_raw_files(yaml_path, root, project_root=tmp_project_root)
        ingest_annotations(yaml_path, root, project_root=tmp_project_root)
        ingest_block_intervals(yaml_path, root, project_root=tmp_project_root)
        ingest_events(yaml_path, root, project_root=tmp_project_root)
        ingest_entity_relations(yaml_path, root, project_root=tmp_project_root)
        ingest_source_record_map(yaml_path, root, project_root=tmp_project_root)

    intervals = pd.read_parquet(root / "tables" / "intervals.parquet")
    srm = pd.read_parquet(root / "tables" / "source_record_map.parquet")

    s003 = intervals[
        (intervals["session_id"] == "P3319_S003")
        & (intervals["interval_type"] == "trial")
    ].sort_values("trial_number_in_session")
    assert not s003.empty, "Pass E2 should have produced merged intervals"

    s003_srm = srm[srm["canonical_id"].isin(s003["interval_id"])]
    raw_file_ids_used = set(s003_srm["raw_file_id"])
    assert len(raw_file_ids_used) == 2, (
        f"Merged session must reference exactly 2 raw_file_ids (CSV A + CSV B); "
        f"got {raw_file_ids_used}"
    )

    # Early trials → CSV A's raw_file_id; late trials → CSV B's.
    s003_trials_with_srm = s003.merge(
        s003_srm[["canonical_id", "raw_file_id"]],
        left_on="interval_id", right_on="canonical_id",
    ).sort_values("trial_number_in_session")
    rfids = s003_trials_with_srm["raw_file_id"].tolist()
    # The transition from CSV A to CSV B happens once and only once.
    transitions = sum(1 for i in range(1, len(rfids)) if rfids[i] != rfids[i - 1])
    assert transitions == 1, (
        f"Expected exactly one CSV A→CSV B transition in the merged trial "
        f"sequence, got {transitions}"
    )


# ---------------------------------------------------------------------------
# Photometry session discovery from raw (DEFERRED #31/#32 — discovery seam)
# ---------------------------------------------------------------------------

_PHOT_CATALOG_PATH = (
    Path(__file__).parent.parent.parent / "catalogs" / "photometry_mp_pilot.yaml"
)


def _link_raw_only(root: Path) -> Path:
    """Expose ONLY the repo's raw under a tmp root — no legacy photometry_sessions.

    Proves photometry session discovery reads the raw ``.doric`` layer, not the
    legacy extract dir, so a new user needs only raw + catalog + build_dataset.
    """
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    if not (root / "raw").exists():
        (root / "raw").symlink_to(_REPO / "data" / "raw")
    return root


class TestPhotometryDiscoveryFromRaw:
    # SPEC: DATA_ARCHITECTURE_v0.35.md §"File layout" — raw at
    #       ``raw/{experiment_id}`` is canonical; ``photometry_sessions`` is a
    #       derived/disposable extract (principle #9). DEFERRED #31/#32:
    #       discovery decoupled from the legacy extracts.
    def test_discovers_sessions_from_raw_without_legacy_extracts(self, tmp_path):
        import yaml as _yaml

        from argus.ingest.metadata import _discover_sessions_from_files

        if not _PHOT_CATALOG_PATH.is_file():
            pytest.skip("photometry_mp_pilot.yaml not found")
        catalog = _yaml.safe_load(_PHOT_CATALOG_PATH.read_text())
        root = _link_raw_only(tmp_path)
        # Guard: the legacy extract dir is intentionally absent — discovery
        # must succeed from raw alone.
        assert not (root / "photometry_sessions").exists()

        df = _discover_sessions_from_files(catalog, "matching_pennies", root)

        got = df.set_index("session_id")
        assert set(got.index) == {
            "P7757_S001", "P7757_S002", "P7760_S001",
            "P7761_S001", "P7761_S002", "P7761_S003",
            "P7763_S001", "P7763_S002", "P7763_S003", "P7763_S004",
        }
        # Per-animal session numbers follow date order (ADR-025): earlier date =
        # S001. P7763: 03-20=S001, 03-21=S002, 03-27=S003, 03-28=S004.
        assert got.loc["P7763_S001", "date"] == "2026-03-20"
        assert got.loc["P7763_S002", "date"] == "2026-03-21"
        assert got.loc["P7757_S001", "date"] == "2026-03-18"
        assert got.loc["P7757_S002", "date"] == "2026-03-21"
        assert got.loc["P7760_S001", "date"] == "2026-03-29"
        # Condition IS now labelled from the catalog's date→condition map (B1 fix,
        # 2026-06-23): the medium/long hallway split is no longer NULL. Discovery
        # stays file-based (real folders only) — no phantom animal×date rows — so
        # the session ids/dates above are unchanged; only `condition` is now filled.
        assert got.loc["P7757_S001", "condition"] == "medium"   # 2026-03-18
        assert got.loc["P7757_S002", "condition"] == "long"     # 2026-03-21
        assert got.loc["P7763_S001", "condition"] == "medium"   # 2026-03-20
        assert got.loc["P7763_S003", "condition"] == "long"     # 2026-03-27
        assert set(got["condition"].dropna().unique()) == {"medium", "long"}
        # recording_start_time stays unset by file-based discovery (no parsing).
        assert got["recording_start_time"].isna().all()
        assert (got["primary_task_id"] == "matching_pennies").all()


# ---------------------------------------------------------------------------
# ADR-045 — placeholder (no-recording) sessions assert no experimental fact
# A placeholder holds a session_number slot for ADR-025 cross-animal day-N
# alignment, but must NOT spawn an intervention or a session_subjects row.
# Real corpus case: P3316 did not record on the 2024-05-16 clon date.
# ---------------------------------------------------------------------------

_PLACEHOLDER_SID = "P3316_S003"


def test_placeholder_session_is_flagged(tables):
    s = tables["sessions"].set_index("session_id")
    assert _PLACEHOLDER_SID in s.index, "expected the P3316/2024-05-16 placeholder row"
    assert bool(s.loc[_PLACEHOLDER_SID, "has_recording"]) is False
    # It is the ONLY placeholder in this corpus.
    assert (~tables["sessions"]["has_recording"].astype(bool)).sum() == 1


def test_real_sessions_flagged_has_recording_true(tables):
    s = tables["sessions"]
    real = s[s["session_id"] != _PLACEHOLDER_SID]
    assert real["has_recording"].astype(bool).all()


def test_placeholder_absent_from_session_subjects(tables):
    assert _PLACEHOLDER_SID not in set(tables["session_subjects"]["session_id"])


def test_placeholder_has_no_intervention(tables):
    # The core fix: no fabricated clonidine administration for a session that
    # never happened.
    assert _PLACEHOLDER_SID not in set(tables["interventions"]["session_id"])


def test_placeholder_retains_condition_date_label(tables):
    # `condition` is a date-label (ADR-028) and is retained on the placeholder;
    # `has_recording` (ADR-045), not `condition`, carries "did a session
    # happen". This split is deliberate — keep ADR-028's date grid intact while
    # interventions/session_subjects key off has_recording.
    s = tables["sessions"].set_index("session_id")
    assert s.loc[_PLACEHOLDER_SID, "condition"] == "clon"


# ---------------------------------------------------------------------------
# Photometry: an UNBALANCED folder-per-session design must NOT fabricate phantom
# sessions. The date-based path (above) emits an (animal × active-date) placeholder
# grid for the balanced within-subject clonidine pattern; a photometry experiment
# where different animals were recorded on different dates would get phantom
# sessions for every animal/date combo with no folder. _build_sessions therefore
# routes photometry catalogs to FILE-based discovery (real folders only) while
# still labelling `condition` from the catalog's date→condition map.
# ---------------------------------------------------------------------------

PHOT_CATALOG_PATH = (
    Path(__file__).parent.parent.parent / "catalogs" / "photometry_mp_pilot.yaml"
)


@pytest.fixture(scope="module")
def phot_tables(tmp_path_factory: pytest.TempPathFactory) -> dict[str, pd.DataFrame]:
    if not PHOT_CATALOG_PATH.is_file():
        pytest.skip("photometry_mp_pilot.yaml not found")
    root = _link_raw(tmp_path_factory.mktemp("phot_ingest_root"))
    return ingest_catalog(PHOT_CATALOG_PATH, root)


def test_photometry_no_phantom_sessions(phot_tables):
    # Every photometry session must correspond to a real on-disk acquisition;
    # no animal × date placeholder rows leak in from the date-based path.
    sess = phot_tables["sessions"]
    assert bool(sess["has_recording"].all()), (
        "phantom placeholder session(s) with has_recording=False — the date-based "
        "cross-product path leaked into the photometry folder-per-session build"
    )
    # The pilot ships exactly 10 real session folders (behavioral CSVs committed
    # for all; .doric local only). Pin the count so a regression to the
    # cross-product path (which would yield 4 animals × 7 dates = 28) fails loud.
    assert len(sess) == 10


def test_photometry_condition_assigned_from_dates(phot_tables):
    # The medium/long hallway split is populated from the catalog `dates:` even
    # though discovery is file-based (the file path honors date→condition).
    sess = phot_tables["sessions"]
    assert sess["condition"].notna().all(), "photometry session(s) with no condition"
    assert set(sess["condition"].unique()) == {"medium", "long"}
