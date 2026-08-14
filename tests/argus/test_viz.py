"""Tests for ``argus.viz.plot_group_features``.

# SPEC: docs/dev/ARGUS_Design_v0.35_MD/FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 1045
#       — `plot_group_features(result, x, y, group=None)` canonical signature.
# SPEC: docs/dev/ARGUS_v0.35_DECISIONS.md ADR-034 — single-function viz surface,
#       no wrapper proliferation; Wong palette via condition_color.
"""

from __future__ import annotations

import matplotlib

matplotlib.use("Agg")  # headless

import matplotlib.figure
import numpy as np
import pandas as pd
import pytest

from argus.viz import plot_group_features


def _two_condition_frame() -> pd.DataFrame:
    """Hand-crafted 2 conditions × 4 bins frame with sem column."""
    return pd.DataFrame({
        "condition": ["none"] * 4 + ["clon"] * 4,
        "trial_bin": [1, 2, 3, 4, 1, 2, 3, 4],
        "mean": [0.55, 0.62, 0.65, 0.70, 0.50, 0.58, 0.55, 0.52],
        "sem": [0.05, 0.04, 0.05, 0.06, 0.07, 0.06, 0.08, 0.07],
        "n_animals": [5, 5, 5, 5, 4, 4, 4, 4],
    })


# ──────────────────────────────────────────────────────────────────────
# Return type + line count
# ──────────────────────────────────────────────────────────────────────


def test_returns_figure():
    fig = plot_group_features(
        _two_condition_frame(), x="trial_bin", y="mean", group="condition",
    )
    assert isinstance(fig, matplotlib.figure.Figure)


def test_one_line_per_group_value():
    fig = plot_group_features(
        _two_condition_frame(), x="trial_bin", y="mean", group="condition",
    )
    ax = fig.axes[0]
    # errorbar() labels live on the ErrorbarContainer, not on get_lines().
    # Use the legend-handles API which works uniformly for plot+errorbar.
    handles, labels = ax.get_legend_handles_labels()
    assert len(labels) == 2  # 'none' + 'clon'
    assert set(labels) == {"none", "clon"}


def test_group_none_single_line():
    df = _two_condition_frame()
    df_one = df.loc[df["condition"] == "none"].copy()
    fig = plot_group_features(df_one, x="trial_bin", y="mean")
    ax = fig.axes[0]
    # No grouping → no legend; one or two Line2D objects (errorbar main +
    # caps), but no labeled (non-_) entries.
    labeled = [
        line for line in ax.get_lines()
        if line.get_label() and not line.get_label().startswith("_")
    ]
    assert labeled == []
    # And no legend was added.
    assert ax.get_legend() is None


# ──────────────────────────────────────────────────────────────────────
# yerr resolution
# ──────────────────────────────────────────────────────────────────────


def test_yerr_defaults_to_sem_when_y_is_mean():
    """Per ADR-034: yerr=None + y='mean' + 'sem' column → use 'sem'."""
    fig = plot_group_features(
        _two_condition_frame(), x="trial_bin", y="mean", group="condition",
    )
    ax = fig.axes[0]
    # Errorbar containers store the (line, caplines, barlines). At least one
    # errorbar container should be present.
    containers = ax.containers
    assert len(containers) >= 1
    assert any(
        c.__class__.__name__ == "ErrorbarContainer" for c in containers
    )


def test_explicit_yerr_column_used():
    df = _two_condition_frame()
    df["custom_err"] = df["sem"] * 2  # double size, visually distinguishable
    fig = plot_group_features(
        df, x="trial_bin", y="mean", group="condition", yerr="custom_err",
    )
    # Just verify it didn't crash and returned a Figure; the actual error-bar
    # height isn't worth pinning here (matplotlib internals).
    assert isinstance(fig, matplotlib.figure.Figure)


def test_no_yerr_when_y_is_not_mean():
    """yerr default only kicks in when y='mean' to avoid surprise."""
    df = pd.DataFrame({
        "condition": ["a", "b"],
        "x": [1, 2],
        "value": [10, 20],
        "sem": [1.0, 2.0],  # present but should NOT be used (y != 'mean')
    })
    fig = plot_group_features(df, x="x", y="value", group="condition")
    ax = fig.axes[0]
    # Should be plain plot, no ErrorbarContainer.
    assert not any(
        c.__class__.__name__ == "ErrorbarContainer" for c in ax.containers
    )


# ──────────────────────────────────────────────────────────────────────
# Wong palette via condition_color fallback
# ──────────────────────────────────────────────────────────────────────


def _container_colors_by_label(ax) -> dict[str, str]:
    """Extract (label → hex color) from ErrorbarContainer instances on ax."""
    import matplotlib.colors as mcolors
    out = {}
    for container in ax.containers:
        if container.__class__.__name__ != "ErrorbarContainer":
            continue
        label = container.get_label()
        if not label or label.startswith("_"):
            continue
        # container.lines = (mainline, caplines, barlines). mainline is the
        # connecting line; its color matches what we passed via color=.
        mainline = container.lines[0]
        color = mainline.get_color() if mainline is not None else None
        if color is not None:
            out[label] = mcolors.to_hex(color).lower()
    return out


def test_wong_palette_default():
    """Without color_map, 'none' / 'clon' get condition_color hex values."""
    from mp_analysis.viz import condition_color

    fig = plot_group_features(
        _two_condition_frame(), x="trial_bin", y="mean", group="condition",
    )
    colors = _container_colors_by_label(fig.axes[0])
    assert colors["none"] == condition_color("none").lower()
    assert colors["clon"] == condition_color("clon").lower()


def test_explicit_color_map_overrides():
    fig = plot_group_features(
        _two_condition_frame(), x="trial_bin", y="mean", group="condition",
        color_map={"none": "#000000", "clon": "#FF0000"},
    )
    colors = _container_colors_by_label(fig.axes[0])
    assert colors["none"] == "#000000"
    assert colors["clon"] == "#ff0000"


# ──────────────────────────────────────────────────────────────────────
# Validation errors
# ──────────────────────────────────────────────────────────────────────


def test_unknown_x_column_raises_keyerror():
    df = _two_condition_frame()
    with pytest.raises(KeyError, match="x='nonexistent'"):
        plot_group_features(df, x="nonexistent", y="mean", group="condition")


def test_unknown_group_column_raises_keyerror():
    df = _two_condition_frame()
    with pytest.raises(KeyError, match="group='nope'"):
        plot_group_features(df, x="trial_bin", y="mean", group="nope")


def test_unknown_yerr_column_raises_keyerror():
    df = _two_condition_frame()
    with pytest.raises(KeyError, match="yerr='no_such_col'"):
        plot_group_features(
            df, x="trial_bin", y="mean", group="condition",
            yerr="no_such_col",
        )


def test_non_dataframe_non_measure_raises_typeerror():
    with pytest.raises(TypeError, match="AggregatedMeasure or DataFrame"):
        plot_group_features(
            np.array([1, 2, 3]), x="trial_bin", y="mean",  # type: ignore[arg-type]
        )


# ──────────────────────────────────────────────────────────────────────
# Axis label / title plumbing
# ──────────────────────────────────────────────────────────────────────


def test_axis_labels_default_to_column_names():
    fig = plot_group_features(
        _two_condition_frame(), x="trial_bin", y="mean", group="condition",
    )
    ax = fig.axes[0]
    assert ax.get_xlabel() == "trial_bin"
    assert ax.get_ylabel() == "mean"


def test_explicit_labels_override():
    fig = plot_group_features(
        _two_condition_frame(), x="trial_bin", y="mean", group="condition",
        xlabel="Trial bin (size=20)",
        ylabel="Win-stay rate",
        title="B2 — win-stay per condition",
    )
    ax = fig.axes[0]
    assert ax.get_xlabel() == "Trial bin (size=20)"
    assert ax.get_ylabel() == "Win-stay rate"
    assert ax.get_title() == "B2 — win-stay per condition"


# ──────────────────────────────────────────────────────────────────────
# AggregatedMeasure input path
# ──────────────────────────────────────────────────────────────────────


def test_aggregated_measure_input_path():
    """Verify the .to_dataframe() dispatch branch works.

    Build a tiny duck-typed object exposing the right method; we don't need
    a real AggregatedMeasure for this test — the contract is "anything with
    .to_dataframe()".
    """
    class _FakeMeasure:
        def to_dataframe(self, include_counts: bool = False) -> pd.DataFrame:
            return _two_condition_frame()

    fig = plot_group_features(
        _FakeMeasure(), x="trial_bin", y="mean", group="condition",
    )
    assert isinstance(fig, matplotlib.figure.Figure)
    _, labels = fig.axes[0].get_legend_handles_labels()
    assert len(labels) == 2
