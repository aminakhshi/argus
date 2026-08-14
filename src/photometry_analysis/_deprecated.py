"""DeprecationWarning decorator for photometry_analysis names that ARGUS now duplicates.

Mirror of ``mp_analysis/_deprecated.py`` (ADR-040 §4: "deprecation parity — add
``photometry_analysis._deprecated``"). A small set of user-facing
``photometry_analysis`` loaders are duplicated by canonical ARGUS surfaces and
should redirect future callers:

  - ``io.load_session``     -> ``argus`` ``SessionStoreReader`` / ``Dataset.snippets``
  - ``io.load_experiment``  -> ARGUS ``build_dataset(...)`` + ``Dataset.snippets``

These stay **callable**: they are frozen B3/B4 cross-validation anchors (the
``tests/regression_v035`` parity suite reads through them), so deletion is not
scheduled. The decorator only redirects *new* analysis code to the ARGUS path.

Removal-timeline wording follows the consolidation decision recorded under
ADR-040 (``docs/dev/ARGUS_v0.35_DECISIONS.md``): the legacy
``mp_analysis`` warnings say "removed post-Phase-9", which is now
self-contradictory (we are past Phase 9 and these are FREEZE-locked by the
parity contract). The photometry warnings instead state the parity-anchor
status honestly.

Usage::

    from photometry_analysis._deprecated import deprecated

    @deprecated(
        name="photometry_analysis.io.load_session",
        replacement="argus SessionStoreReader / Dataset.snippets(...)",
    )
    def load_session(path):
        ...

Warnings fire once per call site per process (Python's default ``warnings.warn``
behaviour); ``stacklevel=2`` points the warning at the caller.
"""

from __future__ import annotations

import functools
import warnings
from typing import Callable, TypeVar

F = TypeVar("F", bound=Callable)


_DEFAULT_NOTE = (
    "Retained as a frozen B3/B4 parity anchor; not scheduled for removal "
    "while those baselines exist."
)


def deprecated(
    *, name: str, replacement: str, note: str | None = None
) -> Callable[[F], F]:
    """Wrap a function so it emits a ``DeprecationWarning`` on each call.

    Parameters
    ----------
    name
        The public user-facing name being deprecated, e.g.
        ``"photometry_analysis.io.load_session"``. Used verbatim in the text.
    replacement
        The ARGUS (or other canonical) replacement to recommend.
    note
        Optional closing sentence explaining *why* the function is retained.
        Defaults to the frozen-B3/B4-parity-anchor wording used by the legacy
        loaders; pass a custom note for functions retained for a different
        reason (e.g. ARGUS-replaced ``trial_number``-join helpers kept only for
        back-compat with direct ``photometry_analysis`` use).

    Returns
    -------
    decorator
        Wraps the target with a ``DeprecationWarning`` emitter, preserving
        ``__name__`` / ``__doc__`` / signature via ``functools.wraps``.
    """
    msg = (
        f"{name} is deprecated since ARGUS v0.35 Phase 9.5. "
        f"Use {replacement} instead. "
        f"See docs/guides/HOW_TO_ANALYZE_PHOTOMETRY_VIA_ARGUS.md. "
        f"{note if note is not None else _DEFAULT_NOTE}"
    )

    def decorator(func: F) -> F:
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            warnings.warn(msg, DeprecationWarning, stacklevel=2)
            return func(*args, **kwargs)

        return wrapper  # type: ignore[return-value]

    return decorator
