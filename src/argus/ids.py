"""Typed entity-ID helpers — format, parse, and validate canonical IDs.

ID formats are the canonical join keys in v0.35 (replacing row-position joins
on ``trial_number``). The canonical formats are listed in
``docs/dev/ARGUS_Design_v0.35_MD/DATA_ARCHITECTURE_v0.35.md`` §"Identifiers":

==============  ===========================  ===============================
Kind            Example                      Pattern
==============  ===========================  ===============================
animal_id       ``P3316``                    ``<prefix><digits>``
session_id      ``P3316_S014``               ``<animal_id>_S<digits>``
interval_id     ``P3316_S014__I000238``      ``<session_id>__I<digits>``
event_id        ``P3316_S014__E001942``      ``<session_id>__E<digits>``
trial_id        ``P3316_S014__T0342``        ``<session_id>__T<digits>``
run_id          ``RUN_2026_04_24_0017``      ``RUN_<YYYY>_<MM>_<DD>_<NNNN>``
==============  ===========================  ===============================

Each kind exposes ``format_<kind>`` (build), ``parse_<kind>`` (decompose),
and ``is_<kind>`` (predicate). Phase 1 uses these only for round-trip
testing; later phases will call them from ingest, relations, and run
bookkeeping.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Tuple

__all__ = [
    "format_animal_id",
    "parse_animal_id",
    "is_animal_id",
    "format_session_id",
    "parse_session_id",
    "parse_session_id_with_suffix",
    "is_session_id",
    "format_interval_id",
    "parse_interval_id",
    "is_interval_id",
    "format_event_id",
    "parse_event_id",
    "is_event_id",
    "format_trial_id",
    "parse_trial_id",
    "is_trial_id",
    "format_run_id",
    "parse_run_id",
    "is_run_id",
]


# Permissive: any uppercase-letter-led prefix followed by digits.
# Matches lab convention ``P3316`` and leaves room for ``M001`` (mouse),
# ``H42`` (human), etc., without re-versioning the regex.
_ANIMAL_RE = re.compile(r"^[A-Z][A-Za-z0-9]*\d+$")
_SESSION_RE = re.compile(r"^([A-Z][A-Za-z0-9]*\d+)_S(\d+)([a-z])?$")
_INTERVAL_RE = re.compile(r"^([A-Z][A-Za-z0-9]*\d+_S\d+[a-z]?)__I(\d+)$")
_EVENT_RE = re.compile(r"^([A-Z][A-Za-z0-9]*\d+_S\d+[a-z]?)__E(\d+)$")
_TRIAL_RE = re.compile(r"^([A-Z][A-Za-z0-9]*\d+_S\d+[a-z]?)__T(\d+)$")
_RUN_RE = re.compile(r"^RUN_(\d{4})_(\d{2})_(\d{2})_(\d+)$")


# ---------------------------------------------------------------------------
# animal_id
# ---------------------------------------------------------------------------


def format_animal_id(num: int, prefix: str = "P") -> str:
    """Build an ``animal_id`` from a numeric tag and a single-letter prefix."""
    if not isinstance(num, int) or num < 0:
        raise ValueError(f"animal num must be a non-negative int, got {num!r}")
    if not re.fullmatch(r"[A-Z][A-Za-z0-9]*", prefix):
        raise ValueError(f"animal prefix must start with an uppercase letter, got {prefix!r}")
    return f"{prefix}{num}"


def parse_animal_id(animal_id: str) -> Tuple[str, int]:
    """Split an ``animal_id`` into ``(prefix, num)``."""
    if not _ANIMAL_RE.fullmatch(animal_id):
        raise ValueError(f"Not a valid animal_id: {animal_id!r}")
    m = re.fullmatch(r"([A-Z][A-Za-z]*)(\d+)", animal_id)
    if m is None:
        raise ValueError(f"Could not split animal_id: {animal_id!r}")
    return m.group(1), int(m.group(2))


def is_animal_id(s: str) -> bool:
    return isinstance(s, str) and _ANIMAL_RE.fullmatch(s) is not None


# ---------------------------------------------------------------------------
# session_id
# ---------------------------------------------------------------------------


def format_session_id(
    animal_id: str, n: int, *, width: int = 3, suffix: str | None = None
) -> str:
    """Build a ``session_id`` like ``P3316_S014`` (zero-padded session number).

    When two or more acquisitions share a calendar date and the catalog policy
    keeps them separate (per ADR-025 / ADR-026), an optional lowercase letter
    *suffix* (``a``, ``b``, ``c``, …) disambiguates them — e.g. ``P3319_S003a``
    and ``P3319_S003b``. Single-acquisition days carry no suffix.
    """
    if not is_animal_id(animal_id):
        raise ValueError(f"Not a valid animal_id: {animal_id!r}")
    if not isinstance(n, int) or n < 0:
        raise ValueError(f"session number must be a non-negative int, got {n!r}")
    if suffix is not None and not re.fullmatch(r"[a-z]", suffix):
        raise ValueError(f"session_id suffix must be a single lowercase letter, got {suffix!r}")
    base = f"{animal_id}_S{n:0{width}d}"
    return base if suffix is None else f"{base}{suffix}"


def parse_session_id(session_id: str) -> Tuple[str, int]:
    """Split a ``session_id`` into ``(animal_id, n)``.

    The optional lowercase suffix used for same-day-double collisions (ADR-025)
    is discarded; callers needing it should use :func:`parse_session_id_with_suffix`.
    """
    m = _SESSION_RE.fullmatch(session_id)
    if m is None:
        raise ValueError(f"Not a valid session_id: {session_id!r}")
    return m.group(1), int(m.group(2))


def parse_session_id_with_suffix(session_id: str) -> Tuple[str, int, str | None]:
    """Split a ``session_id`` into ``(animal_id, n, suffix_or_None)``.

    Returns the lowercase collision suffix when present (per ADR-025), otherwise
    ``None`` for the bare canonical form.
    """
    m = _SESSION_RE.fullmatch(session_id)
    if m is None:
        raise ValueError(f"Not a valid session_id: {session_id!r}")
    return m.group(1), int(m.group(2)), m.group(3)


def is_session_id(s: str) -> bool:
    return isinstance(s, str) and _SESSION_RE.fullmatch(s) is not None


# ---------------------------------------------------------------------------
# interval_id / event_id / trial_id (share `<session_id>__<letter><digits>`)
# ---------------------------------------------------------------------------


def _format_session_child(session_id: str, n: int, letter: str, width: int) -> str:
    if not is_session_id(session_id):
        raise ValueError(f"Not a valid session_id: {session_id!r}")
    if not isinstance(n, int) or n < 0:
        raise ValueError(f"child number must be a non-negative int, got {n!r}")
    return f"{session_id}__{letter}{n:0{width}d}"


def format_interval_id(session_id: str, n: int, *, width: int = 6) -> str:
    return _format_session_child(session_id, n, "I", width)


def parse_interval_id(interval_id: str) -> Tuple[str, int]:
    m = _INTERVAL_RE.fullmatch(interval_id)
    if m is None:
        raise ValueError(f"Not a valid interval_id: {interval_id!r}")
    return m.group(1), int(m.group(2))


def is_interval_id(s: str) -> bool:
    return isinstance(s, str) and _INTERVAL_RE.fullmatch(s) is not None


def format_event_id(session_id: str, n: int, *, width: int = 6) -> str:
    return _format_session_child(session_id, n, "E", width)


def parse_event_id(event_id: str) -> Tuple[str, int]:
    m = _EVENT_RE.fullmatch(event_id)
    if m is None:
        raise ValueError(f"Not a valid event_id: {event_id!r}")
    return m.group(1), int(m.group(2))


def is_event_id(s: str) -> bool:
    return isinstance(s, str) and _EVENT_RE.fullmatch(s) is not None


def format_trial_id(session_id: str, n: int, *, width: int = 4) -> str:
    return _format_session_child(session_id, n, "T", width)


def parse_trial_id(trial_id: str) -> Tuple[str, int]:
    m = _TRIAL_RE.fullmatch(trial_id)
    if m is None:
        raise ValueError(f"Not a valid trial_id: {trial_id!r}")
    return m.group(1), int(m.group(2))


def is_trial_id(s: str) -> bool:
    return isinstance(s, str) and _TRIAL_RE.fullmatch(s) is not None


# ---------------------------------------------------------------------------
# run_id
# ---------------------------------------------------------------------------


def format_run_id(d: date, n: int, *, width: int = 4) -> str:
    """Build a ``run_id`` like ``RUN_2026_04_24_0017``."""
    if not isinstance(d, date):
        raise ValueError(f"run_id date must be a datetime.date, got {type(d).__name__}")
    if not isinstance(n, int) or n < 0:
        raise ValueError(f"run number must be a non-negative int, got {n!r}")
    return f"RUN_{d.year:04d}_{d.month:02d}_{d.day:02d}_{n:0{width}d}"


def parse_run_id(run_id: str) -> Tuple[date, int]:
    m = _RUN_RE.fullmatch(run_id)
    if m is None:
        raise ValueError(f"Not a valid run_id: {run_id!r}")
    y, mo, d, n = m.groups()
    return date(int(y), int(mo), int(d)), int(n)


def is_run_id(s: str) -> bool:
    return isinstance(s, str) and _RUN_RE.fullmatch(s) is not None
