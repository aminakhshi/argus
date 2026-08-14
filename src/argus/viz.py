"""Canonical ARGUS plotting surface.

Per ADR-034 and ``docs/dev/ARGUS_Design_v0.35_MD/FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md``
lines 1044-1045, the canonical plotting surface is exactly two functions:

- ``plot_group_features(result, x, y, group=None)`` — scalar-per-entity
  aggregated outputs (behavior). Ships in Phase 7.5.D.iii.
- ``plot_group_snippets(batch, reducer, ...)`` — entity × stream × time
  outputs (photometry). Ships in Phase 9.5 (S5 / gap G3); reduces via
  ``aggregate_trace`` and draws mean ± SEM.

Domain-specific multi-panel figures (ITI 4-panel diagnostic, session overview,
metric grid, photometry waterfall) **stay in** ``mp_analysis.viz`` /
``photometry_analysis.viz`` per ADR-034 — the "rich plotting library" the
spec relegates to lower-priority backlog (``TODO_v0.35.md`` line 248,
``MIGRATION_PLAN_v0.35.md`` line 314). Notebooks call those directly; they are
not wrapped here.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Optional

import matplotlib.figure
import matplotlib.pyplot as plt
import pandas as pd

if TYPE_CHECKING:  # avoid runtime circular import
    from .aggregate import AggregatedMeasure


__all__ = ["plot_group_features", "plot_group_snippets"]


def plot_group_features(
    result: "AggregatedMeasure | pd.DataFrame",
    x: str,
    y: str,
    group: Optional[str] = None,
    *,
    yerr: Optional[str] = None,
    title: Optional[str] = None,
    xlabel: Optional[str] = None,
    ylabel: Optional[str] = None,
    color_map: Optional[dict[str, str]] = None,
) -> matplotlib.figure.Figure:
    """Single-axes line/errorbar plot of an aggregated-measure result.

    Per ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` line 1045
    (``plot_group_features(result, x, y, group=None)``). The spec signature
    is honoured verbatim; ``yerr``, ``title``, ``xlabel``, ``ylabel``,
    ``color_map`` are migration-defined keyword-only extensions so notebook
    sites need no axis-label boilerplate.

    Parameters
    ----------
    result
        Either an ``AggregatedMeasure`` (its ``.to_dataframe(include_counts=
        True)`` is called) or a ``pd.DataFrame`` already in flat form. Both
        are valid for the spec's ``result`` parameter.
    x, y
        Column names on the resolved DataFrame. ``x`` typically ``'trial_bin'``
        or another bucketed axis; ``y`` typically ``'mean'`` from an
        ``AggregatedMeasure``.
    group
        Column name for the grouping variable (e.g. ``'condition'``). If
        ``None``, a single line is drawn with no legend.
    yerr
        Column name for symmetric error bars. If ``None`` and the DataFrame
        has a ``'sem'`` column, ``sem`` is used; else plain line.
    title, xlabel, ylabel
        Standard matplotlib axis labels. Defaults to ``y`` / ``x`` strings.
    color_map
        Optional explicit per-group hex color override. Unmapped group values
        fall back to ``mp_analysis.viz.condition_color`` (Wong palette).

    Returns
    -------
    matplotlib.figure.Figure
        Never calls ``plt.show()`` — matches the ``mp_viz`` contract.
    """
    # Dispatch on input shape (AggregatedMeasure vs DataFrame).
    if hasattr(result, "to_dataframe"):
        df = result.to_dataframe(include_counts=True)
    elif isinstance(result, pd.DataFrame):
        df = result
    else:
        raise TypeError(
            f"plot_group_features: result must be AggregatedMeasure or "
            f"DataFrame, got {type(result).__name__}"
        )

    for col_name, col in [("x", x), ("y", y)] + (
        [("group", group)] if group is not None else []
    ):
        if col not in df.columns:
            raise KeyError(
                f"plot_group_features: {col_name}={col!r} not in "
                f"result columns {list(df.columns)}"
            )

    # Resolve yerr default: 'sem' if present and yerr not explicitly given.
    if yerr is None and "sem" in df.columns and y == "mean":
        yerr = "sem"
    if yerr is not None and yerr not in df.columns:
        raise KeyError(
            f"plot_group_features: yerr={yerr!r} not in result columns "
            f"{list(df.columns)}"
        )

    # Import inside function to delay matplotlib backend selection.
    from mp_analysis.viz import condition_color

    fig, ax = plt.subplots(figsize=(6, 4))

    if group is None:
        sub = df.sort_values(x)
        if yerr is not None:
            ax.errorbar(sub[x], sub[y], yerr=sub[yerr], marker="o", capsize=3)
        else:
            ax.plot(sub[x], sub[y], marker="o")
    else:
        cmap = color_map or {}
        for gval, sub in df.groupby(group, sort=True):
            sub = sub.sort_values(x)
            color = cmap.get(gval) or condition_color(str(gval))
            if yerr is not None:
                ax.errorbar(
                    sub[x], sub[y], yerr=sub[yerr],
                    marker="o", capsize=3, label=str(gval), color=color,
                )
            else:
                ax.plot(
                    sub[x], sub[y],
                    marker="o", label=str(gval), color=color,
                )
        ax.legend(title=group)

    ax.set_xlabel(xlabel if xlabel is not None else x)
    ax.set_ylabel(ylabel if ylabel is not None else y)
    if title is not None:
        ax.set_title(title)
    ax.grid(True, alpha=0.3)
    fig.tight_layout()
    return fig


def plot_group_snippets(
    batch,
    reducer: str = "group_mean",
    *,
    title: Optional[str] = None,
    xlabel: Optional[str] = None,
    ylabel: Optional[str] = None,
    by: str = "session",
    dataset=None,
    color: Optional[str] = None,
) -> matplotlib.figure.Figure:
    """Mean ± SEM trace of a photometry ``SnippetBatch`` — the ARGUS PETH figure.

    SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` line 1044
    (``plot_group_snippets(batch, reducer, title=None, xlabel=None,
    ylabel=None)``) + ADR-034. The spec signature is honoured verbatim;
    ``by``, ``dataset``, ``color`` are migration-defined keyword-only
    extensions (mirrors :func:`plot_group_features`).

    Reduces the batch through :func:`argus.aggregate.aggregate_trace` (the S4
    trace primitive → frozen ``group_mean``; hard rule #1) and draws the mean
    line + an SEM band on a single axes, with an event-onset marker at ``t=0``.
    The rich PETH / waterfall figures stay in ``photometry_analysis.viz`` per
    the boundary / ADR-034. **Baseline-free:** apply any per-epoch baseline to
    ``batch`` before plotting (same contract as ``aggregate_trace``).

    Parameters
    ----------
    batch
        Single-stream :class:`~argus.loaders.SnippetBatch` from
        :meth:`~argus.dataset.Dataset.snippets`.
    reducer
        Trace reducer passed to ``aggregate_trace``; only ``'group_mean'`` is
        wired in Horizon 1 (others raise ``NotImplementedError`` there).
    title, xlabel, ylabel
        Axis labels; default ``xlabel='time (s)'`` and a stream-derived
        ``ylabel``.
    by
        Grouping level for the SEM (forwarded to ``aggregate_trace``).
        ``'session'`` (default) works without a dataset; ``'animal'`` requires
        ``dataset``.
    dataset
        Owning :class:`~argus.dataset.Dataset`, needed only for ``by='animal'``.
    color
        Line/band color; defaults to the Wong palette blue.

    Returns
    -------
    matplotlib.figure.Figure
        Never calls ``plt.show()`` — matches the ``mp_viz`` contract.
    """
    from .aggregate import aggregate_trace

    res = aggregate_trace(batch, by=by, reducer=reducer, dataset=dataset)
    df = res.data
    stream = res.metric_names[0] if res.metric_names else "signal"

    fig, ax = plt.subplots(figsize=(6, 4))
    line_color = color or "#0072B2"  # Wong palette blue
    ax.plot(df["time_s"], df["mean"], color=line_color, label=str(stream))
    ax.fill_between(
        df["time_s"],
        df["mean"] - df["sem"],
        df["mean"] + df["sem"],
        alpha=0.3,
        color=line_color,
        linewidth=0,
    )
    ax.axvline(0.0, color="0.4", linestyle="--", linewidth=1)  # event onset

    ax.set_xlabel(xlabel if xlabel is not None else "time (s)")
    ax.set_ylabel(ylabel if ylabel is not None else f"{stream} (mean ± SEM)")
    if title is not None:
        ax.set_title(title)
    n_groups = res.provenance.get("n_groups")
    ax.legend(title=(f"n={n_groups}" if n_groups is not None else None), loc="best")
    ax.grid(True, alpha=0.3)
    fig.tight_layout()
    return fig
