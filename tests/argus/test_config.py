"""Tests for data-root resolution (``argus.config``).

# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35 line 952 — ``Dataset(root)``. Env/
#       default resolution is additive operational config (ADR-042); an
#       explicit root always wins, so the spec opener is unchanged.
"""

from __future__ import annotations

from pathlib import Path

from argus import Dataset, resolve_data_root
from argus.config import ARGUS_DATA_ROOT_ENV


class TestResolveDataRoot:
    def test_explicit_wins_over_env(self, monkeypatch, tmp_path):
        monkeypatch.setenv(ARGUS_DATA_ROOT_ENV, str(tmp_path / "envroot"))
        assert resolve_data_root("/x/y") == Path("/x/y")

    def test_env_used_when_no_explicit(self, monkeypatch, tmp_path):
        monkeypatch.setenv(ARGUS_DATA_ROOT_ENV, str(tmp_path / "store"))
        assert resolve_data_root() == tmp_path / "store"

    def test_default_is_project_root_data(self, monkeypatch, tmp_path):
        monkeypatch.delenv(ARGUS_DATA_ROOT_ENV, raising=False)
        monkeypatch.chdir(tmp_path)  # isolate from any real project .env
        assert resolve_data_root(project_root="/proj") == Path("/proj/data")

    def test_default_cwd_data_when_no_project_root(self, monkeypatch, tmp_path):
        monkeypatch.delenv(ARGUS_DATA_ROOT_ENV, raising=False)
        monkeypatch.chdir(tmp_path)  # isolate from any real project .env
        assert resolve_data_root() == Path.cwd() / "data"

    def test_explicit_expanduser(self, monkeypatch):
        monkeypatch.delenv(ARGUS_DATA_ROOT_ENV, raising=False)
        resolved = resolve_data_root("~/argus-store")
        assert "~" not in str(resolved)
        assert resolved == Path("~/argus-store").expanduser()

    def test_env_expanduser(self, monkeypatch):
        monkeypatch.setenv(ARGUS_DATA_ROOT_ENV, "~/argus-store")
        assert resolve_data_root() == Path("~/argus-store").expanduser()


class TestDotenv:
    """A project ``.env`` (anchored at the nearest pyproject.toml) sets the root."""

    @staticmethod
    def _make_project(tmp_path: Path, dotenv: str) -> Path:
        (tmp_path / "pyproject.toml").write_text("[project]\nname = 'x'\n")
        (tmp_path / ".env").write_text(dotenv)
        return tmp_path

    def test_dotenv_used_when_no_os_env(self, monkeypatch, tmp_path):
        self._make_project(tmp_path, "ARGUS_DATA_ROOT=/store/argus\n")
        monkeypatch.delenv(ARGUS_DATA_ROOT_ENV, raising=False)
        monkeypatch.chdir(tmp_path)
        assert resolve_data_root() == Path("/store/argus")

    def test_os_env_overrides_dotenv(self, monkeypatch, tmp_path):
        self._make_project(tmp_path, "ARGUS_DATA_ROOT=/from/dotenv\n")
        monkeypatch.setenv(ARGUS_DATA_ROOT_ENV, "/from/env")
        monkeypatch.chdir(tmp_path)
        assert resolve_data_root() == Path("/from/env")

    def test_explicit_overrides_dotenv(self, monkeypatch, tmp_path):
        self._make_project(tmp_path, "ARGUS_DATA_ROOT=/from/dotenv\n")
        monkeypatch.delenv(ARGUS_DATA_ROOT_ENV, raising=False)
        monkeypatch.chdir(tmp_path)
        assert resolve_data_root("/explicit") == Path("/explicit")

    def test_dotenv_comments_and_quotes_handled(self, monkeypatch, tmp_path):
        self._make_project(tmp_path, '# a comment\nARGUS_DATA_ROOT="/quoted/path"\n')
        monkeypatch.delenv(ARGUS_DATA_ROOT_ENV, raising=False)
        monkeypatch.chdir(tmp_path)
        assert resolve_data_root() == Path("/quoted/path")

    def test_empty_dotenv_value_falls_through_to_default(self, monkeypatch, tmp_path):
        self._make_project(tmp_path, "ARGUS_DATA_ROOT=\n")
        monkeypatch.delenv(ARGUS_DATA_ROOT_ENV, raising=False)
        monkeypatch.chdir(tmp_path)
        assert resolve_data_root() == Path.cwd() / "data"


class TestDatasetUsesResolver:
    def test_dataset_no_arg_opens_env_root(self, monkeypatch, tmp_path):
        (tmp_path / "tables").mkdir()  # a plausible dataset root
        monkeypatch.setenv(ARGUS_DATA_ROOT_ENV, str(tmp_path))
        ds = Dataset()  # no explicit root — resolves via env
        assert ds.root == tmp_path.resolve()

    def test_dataset_explicit_root_ignores_env(self, monkeypatch, tmp_path):
        # explicit wins: a bogus env must not be consulted
        monkeypatch.setenv(ARGUS_DATA_ROOT_ENV, "/no/such/dir/anywhere")
        ds = Dataset(tmp_path)
        assert ds.root == tmp_path.resolve()
