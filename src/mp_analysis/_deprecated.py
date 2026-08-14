"""DeprecationWarning decorator for mp_analysis public names that ARGUS now duplicates.

Per ADR-033 (ARGUS v0.35 Phase 7.5.C; recorded in
``docs/dev/ARGUS_v0.35_DECISIONS.md``): a small set of user-facing
``mp_analysis`` wrappers (``io.load_experiment``, ``quality.data_quality_report``)
are duplicated by canonical ARGUS functions and should redirect future callers.
They keep working through Phase 9 (the regression baselines depend on some of
them); deletion is deferred until ``freeze_baseline.py`` can re-root onto
ARGUS-only paths.

Note: ``metrics.compute_trial_bin_means`` was initially flagged DEPRECATE in
Phase 7.5.C round 3 and re-tiered to KEEP-math-leaf in round 5 after the
2026-05-26 audit against ``docs/ARGUS_BOUNDARY.md``. It is a math leaf that
``mp_analysis.viz.plot_trial_binned`` and ``plot_metric_grid`` (KEEP-by-design
per ADR-034) call into; ``argus.aggregate`` does not call it. Deprecating a
math leaf that KEEP-tier domain figures depend on violates the boundary.

Usage::

    from mp_analysis._deprecated import deprecated

    @deprecated(
        name="mp_analysis.io.load_experiment",
        replacement="argus.Dataset('data').view('trials', flag_policy='default_view_v1')",
    )
    def load_experiment(data_dir, catalog, ...):
        ...

The warning text follows a uniform pattern so users can grep for "ARGUS v0.35
Phase 7.5" to find every deprecation introduced by this phase. Warnings fire
once per call site per process via Python's default ``warnings.warn`` behavior;
``stacklevel=2`` points the warning at the caller, not the wrapper.
"""

from __future__ import annotations

import functools
import warnings
from typing import Callable, TypeVar

F = TypeVar("F", bound=Callable)


def deprecated(*, name: str, replacement: str) -> Callable[[F], F]:
    """Wrap a function so it emits a ``DeprecationWarning`` on each call.

    Parameters
    ----------
    name
        The public user-facing name being deprecated, e.g.
        ``"mp_analysis.io.load_experiment"``. Used verbatim in the warning text.
    replacement
        The ARGUS (or other canonical) replacement to recommend, e.g.
        ``"argus.Dataset('data').view('trials', flag_policy='default_view_v1')"``.

    Returns
    -------
    decorator
        Wraps the target function with a ``DeprecationWarning`` emitter that
        preserves ``__name__``, ``__doc__``, and signature via ``functools.wraps``.
    """
    msg = (
        f"{name} is deprecated since ARGUS v0.35 Phase 7.5. "
        f"Use {replacement} instead. "
        f"See docs/guides/HOW_TO_ANALYZE_VIA_ARGUS.md. "
        f"Will be removed post-Phase-9."
    )

    def decorator(func: F) -> F:
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            warnings.warn(msg, DeprecationWarning, stacklevel=2)
            return func(*args, **kwargs)
        return wrapper  # type: ignore[return-value]

    return decorator
