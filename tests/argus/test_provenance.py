"""Tests for :mod:`argus.provenance`.

# SPEC: ROADMAP §5 Phase 6 line 303 — "AnalysisRun captures git commit +
#       dirty flag + package versions" (Required test #5)
# SPEC: DATA_ARCHITECTURE_v0.35.md §"analysis_runs.parquet" line 619 —
#       input_hash = "Hash of source IDs + feature versions + flag policy +
#       schema versions"
"""

from __future__ import annotations

from argus.provenance import (
    capture_environment,
    compute_input_hash,
    hash_input_ids,
    hash_parameters,
)


# ---------------------------------------------------------------------------
# capture_environment — Required test #5
# ---------------------------------------------------------------------------


def test_capture_environment_returns_four_required_fields():
    env = capture_environment()
    assert set(env.keys()) == {
        "git_commit",
        "git_dirty",
        "argus_version",
        "python_version",
    }


def test_capture_environment_git_commit_is_a_string():
    """git_commit is a string (hex hash if in a git repo, '' otherwise).

    ARGUS is always run inside its own git repo in normal workflows, so
    we expect a non-empty string in CI, but the function must not crash
    if git is unavailable.
    """
    env = capture_environment()
    assert isinstance(env["git_commit"], str)


def test_capture_environment_git_dirty_is_boolean():
    env = capture_environment()
    assert isinstance(env["git_dirty"], bool)


def test_capture_environment_python_version_is_dotted_triplet():
    env = capture_environment()
    parts = env["python_version"].split(".")
    assert len(parts) == 3 and all(p.isdigit() for p in parts)


def test_capture_environment_argus_version_is_a_nonempty_string():
    env = capture_environment()
    assert isinstance(env["argus_version"], str) and env["argus_version"]


# ---------------------------------------------------------------------------
# hash_input_ids
# ---------------------------------------------------------------------------


def test_hash_input_ids_is_deterministic_under_order_shuffling():
    h1 = hash_input_ids("interval", ["A", "B", "C"])
    h2 = hash_input_ids("interval", ["C", "B", "A"])
    h3 = hash_input_ids("interval", ["B", "A", "C"])
    assert h1 == h2 == h3


def test_hash_input_ids_changes_with_entity_kind():
    h_interval = hash_input_ids("interval", ["A", "B"])
    h_event = hash_input_ids("event", ["A", "B"])
    assert h_interval != h_event


def test_hash_input_ids_changes_with_ids():
    h1 = hash_input_ids("interval", ["A", "B"])
    h2 = hash_input_ids("interval", ["A", "B", "C"])
    assert h1 != h2


def test_hash_input_ids_has_sha256_prefix():
    h = hash_input_ids("interval", ["A"])
    assert h.startswith("sha256:") and len(h) == len("sha256:") + 64


# ---------------------------------------------------------------------------
# hash_parameters
# ---------------------------------------------------------------------------


def test_hash_parameters_is_deterministic_under_dict_order():
    h1 = hash_parameters({"alpha": 1, "beta": 2, "gamma": 3})
    h2 = hash_parameters({"gamma": 3, "alpha": 1, "beta": 2})
    assert h1 == h2


def test_hash_parameters_changes_with_value():
    h1 = hash_parameters({"alpha": 1})
    h2 = hash_parameters({"alpha": 2})
    assert h1 != h2


def test_hash_parameters_handles_non_jsonable_values_via_str():
    """default=str ensures dataclasses / tuples don't crash hashing."""
    h = hash_parameters({"selection": ("trials", "clonidine")})
    assert h.startswith("sha256:")


# ---------------------------------------------------------------------------
# compute_input_hash
# ---------------------------------------------------------------------------


def test_compute_input_hash_is_deterministic():
    common = dict(
        source_ids={"interval": ["I1", "I2"], "session": ["S1"]},
        feature_versions={"win_stay": "v1"},
        flag_policy_id="default_view_v1",
        schema_versions={"entity_features": "v0.35", "intervals": "v0.35"},
    )
    h1 = compute_input_hash(**common)
    h2 = compute_input_hash(**common)
    assert h1 == h2


def test_compute_input_hash_is_order_stable_across_source_ids():
    h1 = compute_input_hash(
        source_ids={"interval": ["I1", "I2"]},
        feature_versions={"win_stay": "v1"},
        flag_policy_id="default_view_v1",
        schema_versions={"entity_features": "v0.35"},
    )
    h2 = compute_input_hash(
        source_ids={"interval": ["I2", "I1"]},  # reversed
        feature_versions={"win_stay": "v1"},
        flag_policy_id="default_view_v1",
        schema_versions={"entity_features": "v0.35"},
    )
    assert h1 == h2


def test_compute_input_hash_changes_with_flag_policy():
    base = dict(
        source_ids={"interval": ["I1"]},
        feature_versions={"win_stay": "v1"},
        schema_versions={"entity_features": "v0.35"},
    )
    h_default = compute_input_hash(flag_policy_id="default_view_v1", **base)
    h_other = compute_input_hash(flag_policy_id="exploratory_v1", **base)
    assert h_default != h_other


def test_compute_input_hash_changes_with_feature_version():
    base = dict(
        source_ids={"interval": ["I1"]},
        flag_policy_id="default_view_v1",
        schema_versions={"entity_features": "v0.35"},
    )
    h_v1 = compute_input_hash(feature_versions={"win_stay": "v1"}, **base)
    h_v2 = compute_input_hash(feature_versions={"win_stay": "v2"}, **base)
    assert h_v1 != h_v2
