"""Resolving the ARGUS data root.

The dataset root — the directory holding ``tables/``, ``views/``, ``raw/``,
``session_store/`` and the manifests — is resolved with this precedence:

1. **an explicit argument** — a caller that names a root means it (tests,
   ad-hoc roots, the regression suite);
2. **the ``ARGUS_DATA_ROOT`` environment variable** — a transient shell override;
3. **a project ``.env`` file** (``ARGUS_DATA_ROOT=…``) — the *fixed, in-project*
   place to set the data root once per machine. ``.env`` is gitignored
   (machine-specific); the committed ``.env.example`` is the template;
4. **``<project_root or cwd>/data``** — the in-repo default.

Setting the root in the project ``.env`` (or via the env var) is the
cloud-compat knob: point the whole system at a synced store folder or a
mounted bucket (``ARGUS_DATA_ROOT=/mnt/argus-store``) without touching any code.

This decouples *where the data lives* from *where the repo lives*, which is
what makes the eventual move to a lab data store / cloud bucket a one-line
config change rather than a code change.

Spec note: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` defines the opener as
``Dataset(root)`` / ``open_dataset(root)`` with an *explicit* root and is
silent on environment/config resolution. This module is **additive**
operational config — explicit ``Dataset(root)`` behaves exactly as specified;
env/default resolution only applies when no root is given. (ADR-042.)
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional, Union

ARGUS_DATA_ROOT_ENV = "ARGUS_DATA_ROOT"

__all__ = ["resolve_data_root", "ARGUS_DATA_ROOT_ENV"]


def _find_project_dotenv() -> Optional[Path]:
    """Return the project's ``.env`` path, or ``None``.

    The project root is the nearest ancestor of the cwd that contains a
    ``pyproject.toml`` (so the ``.env`` is anchored to the *project*, not to
    wherever a command happens to run). Returns ``None`` if no project root is
    found or it has no ``.env``.
    """
    cwd = Path.cwd().resolve()
    for d in (cwd, *cwd.parents):
        if (d / "pyproject.toml").is_file():
            env = d / ".env"
            return env if env.is_file() else None
    return None


def _dotenv_value(key: str) -> Optional[str]:
    """Read ``key`` from the project ``.env`` (a minimal ``KEY=VALUE`` parser)."""
    path = _find_project_dotenv()
    if path is None:
        return None
    try:
        for raw in path.read_text().splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            if k.strip() == key:
                return v.strip().strip('"').strip("'") or None
    except OSError:
        return None
    return None


def resolve_data_root(
    explicit: Optional[Union[str, Path]] = None,
    *,
    project_root: Optional[Union[str, Path]] = None,
) -> Path:
    """Return the dataset root, applying the precedence above.

    Parameters
    ----------
    explicit
        An explicitly chosen root. When given, it wins outright (only
        ``~`` is expanded; existence is not checked here — :class:`Dataset`
        validates that).
    project_root
        Base for the in-repo default (``<project_root>/data``). Defaults to
        the current working directory when not given. Ignored when *explicit*
        or ``ARGUS_DATA_ROOT`` is set.

    Returns
    -------
    pathlib.Path
        The resolved root (``~`` expanded; not necessarily existing).
    """
    if explicit is not None:
        return Path(explicit).expanduser()
    env = os.environ.get(ARGUS_DATA_ROOT_ENV)
    if env:
        return Path(env).expanduser()
    dotenv = _dotenv_value(ARGUS_DATA_ROOT_ENV)
    if dotenv:
        return Path(dotenv).expanduser()
    base = Path(project_root) if project_root is not None else Path.cwd()
    return (base / "data").expanduser()
