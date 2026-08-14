"""Raw resolves under the **data root**, decoupled from the repo.

# SPEC: DATA_ARCHITECTURE_v0.35 §"File layout" lines 836-883 — raw at
#       <data_root>/raw/{experiment_id}; data lives under the data root.
# ADR-043: raw + original_path resolve under the data root (ARGUS_DATA_ROOT);
#          project_root is recipe (catalogs/task_schemas) + git only.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from argus.ingest import build_dataset
from argus.ingest._paths import data_relative, data_subpath

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CLON = PROJECT_ROOT / "catalogs" / "clonidine_pilot.yaml"


class TestDataPathHelpers:
    def test_data_relative_strips_leading_data(self):
        assert data_relative("data/raw/exp") == "raw/exp"

    def test_data_relative_idempotent_on_relative(self):
        assert data_relative("raw/exp") == "raw/exp"

    def test_data_subpath_resolves_under_root(self):
        assert data_subpath("/store/data", "data/raw/exp") == Path("/store/data/raw/exp")
        assert data_subpath("/store/data", "raw/exp") == Path("/store/data/raw/exp")


@pytest.mark.skipif(
    not (CLON.is_file() and (PROJECT_ROOT / "data" / "raw" / "clonidine_pilot").is_dir()),
    reason="clonidine raw inputs not present",
)
class TestRawUnderDataRoot:
    def test_raw_read_from_data_root_not_project_root(self, tmp_path):
        """Catalogs come from project_root; raw is read from the data root.

        project_root here has **no** ``data/raw`` — so a successful behavioral
        build proves raw was resolved under the (separate) data root.
        """
        # A project root that carries only the recipe (catalogs + task schemas).
        proj = tmp_path / "proj"
        (proj / "catalogs").mkdir(parents=True)
        (proj / "catalogs" / "clonidine_pilot.yaml").symlink_to(CLON)
        (proj / "catalogs" / "task_schemas").symlink_to(
            PROJECT_ROOT / "catalogs" / "task_schemas"
        )

        # A data root somewhere else, with raw symlinked in.
        data = tmp_path / "store" / "data"
        data.mkdir(parents=True)
        (data / "raw").symlink_to(PROJECT_ROOT / "data" / "raw")

        build_dataset(
            data,
            catalogs=[proj / "catalogs" / "clonidine_pilot.yaml"],
            project_root=proj,
            clean=True,
        )

        # project_root has no data/ at all → raw came from the data root.
        assert not (proj / "data").exists()
        trials = pd.read_parquet(data / "views" / "trials.parquet")
        assert len(trials) > 0
        # original_path is stored data-root-relative (no leading "data/").
        rf = pd.read_parquet(data / "tables" / "raw_files.parquet")
        assert rf["original_path"].str.startswith("raw/").all()
