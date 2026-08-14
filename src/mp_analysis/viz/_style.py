"""Shared styling constants and color utilities for visualization.

Contains matplotlib rcParams configuration, the colorblind-safe Wong palette,
condition-to-color mapping, and marker/color constants used across all viz
sub-modules.
"""
from __future__ import annotations

import matplotlib as mpl

# ---------------------------------------------------------------------------
# Publication style defaults
# ---------------------------------------------------------------------------

mpl.rcParams.update(
    {
        # Font sizes
        "axes.labelsize": 12,
        "xtick.labelsize": 10,
        "ytick.labelsize": 10,
        "axes.titlesize": 14,
        # Line widths
        "axes.linewidth": 1.0,
        "lines.linewidth": 1.5,
        "patch.linewidth": 1.0,
        # Figure DPI (screen rendering)
        "figure.dpi": 150,
        # Save DPI (file output)
        "savefig.dpi": 300,
        # Clean spines
        "axes.spines.top": False,
        "axes.spines.right": False,
    }
)

# ---------------------------------------------------------------------------
# Condition color palette
# ---------------------------------------------------------------------------
# Colors are from the Wong (2011) colorblind-safe palette, as used by
# seaborn's "colorblind" palette.  Keys are condition labels as they appear
# in experiment catalog YAML files.  Add new conditions here when new
# experiments introduce new labels; existing assignments will not shift.

_WONG_BLUE: str = "#0072B2"
_WONG_ORANGE: str = "#E69F00"
_WONG_GREEN: str = "#009E73"
_WONG_VERMILLION: str = "#D55E00"
_WONG_SKY: str = "#56B4E9"
_WONG_PURPLE: str = "#CC79A7"
_WONG_YELLOW: str = "#F0E442"

CONDITION_COLORS: dict[str, str] = {
    # -- Clonidine pilot ----------------------------------------------------
    "none": _WONG_BLUE,         # baseline / no drug
    "clon": _WONG_ORANGE,       # clonidine injection
    # -- Common future-experiment labels (add as needed) --------------------
    "vehicle": _WONG_GREEN,
    "saline": _WONG_GREEN,
    "sham": _WONG_BLUE,
    "lesion": _WONG_VERMILLION,
    "short": _WONG_SKY,
    "long": _WONG_PURPLE,
}

# Deterministic fallback cycle for condition labels not listed above.
_FALLBACK_COLORS: list[str] = [
    _WONG_GREEN,
    _WONG_VERMILLION,
    _WONG_SKY,
    _WONG_PURPLE,
    _WONG_YELLOW,
]


def condition_color(label: str) -> str:
    """Return a colorblind-safe hex color for a condition label.

    Known labels are looked up in :data:`CONDITION_COLORS`.  Unknown labels
    fall back to a deterministic assignment from the same palette so new
    experiments never raise errors.

    Parameters
    ----------
    label : str
        Condition name as it appears in the catalog (e.g. ``"clon"``,
        ``"none"``).

    Returns
    -------
    str
        Hex color string (e.g. ``"#0072B2"``).
    """
    if label in CONDITION_COLORS:
        return CONDITION_COLORS[label]
    return _FALLBACK_COLORS[hash(label) % len(_FALLBACK_COLORS)]


# ---------------------------------------------------------------------------
# Shared plot constants
# ---------------------------------------------------------------------------

_WIN_COLOR: str = "#2ECC71"   # green  -- correct trials
_LOSE_COLOR: str = "#E74C3C"  # red    -- error trials

# Matlab marker cycle (from getColor.m)
_MARKER_CYCLE = ["o", "s", "^", "D", "v", "P", "X", "*"]
