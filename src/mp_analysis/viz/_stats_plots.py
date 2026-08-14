"""Statistical visualization: correlation, slope histograms, coefficient scatter.

Items 34, 35, 37 from the conversion roadmap.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from matplotlib.figure import Figure
import matplotlib.pyplot as plt

from mp_analysis.stats import correlation
from mp_analysis.viz._style import condition_color


def plot_correlation(
    df: pd.DataFrame,
    x_col: str,
    y_col: str,
    group_col: str | None = None,
    title: str | None = None,
) -> Figure:
    """Scatter plot with OLS regression line per group, R-squared annotation.

    Parameters
    ----------
    df : pd.DataFrame
        Data.
    x_col, y_col : str
        Columns for x and y axes.
    group_col : str or None, optional
        Column for grouping (separate colors/lines per group).
    title : str or None, optional
        Figure title.

    Returns
    -------
    Figure
    """
    fig, ax = plt.subplots(figsize=(6, 5))

    corr_df = correlation(df, x_col, y_col, group_col=group_col)

    if group_col is not None:
        for _, row in corr_df.iterrows():
            grp_label = row[group_col]
            grp_data = df[df[group_col] == grp_label]
            color = condition_color(str(grp_label))
            ax.scatter(grp_data[x_col], grp_data[y_col], alpha=0.5,
                       color=color, label=f"{grp_label}")
            # Regression line
            x_range = np.linspace(grp_data[x_col].min(), grp_data[x_col].max(), 100)
            y_line = row["slope"] * x_range + row["intercept"]
            ax.plot(x_range, y_line, color=color,
                    label=f"R²={row['r2']:.3f}, p={row['p_value']:.3g}")
        ax.legend(frameon=False, fontsize=8)
    else:
        ax.scatter(df[x_col], df[y_col], alpha=0.5, color="steelblue")
        if len(corr_df) > 0:
            row = corr_df.iloc[0]
            x_range = np.linspace(df[x_col].min(), df[x_col].max(), 100)
            y_line = row["slope"] * x_range + row["intercept"]
            ax.plot(x_range, y_line, color="firebrick")
            ax.set_title(f"R²={row['r2']:.3f}, p={row['p_value']:.3g}")

    ax.set_xlabel(x_col.replace("_", " ").title())
    ax.set_ylabel(y_col.replace("_", " ").title())
    if title:
        ax.set_title(title)
    fig.tight_layout()
    return fig


def plot_slope_histogram(
    slopes: np.ndarray,
    group_labels: np.ndarray | None = None,
    title: str | None = None,
) -> Figure:
    """Histogram of per-subject regression slopes.

    Parameters
    ----------
    slopes : array-like
        Slope values (one per subject).
    group_labels : array-like or None, optional
        Group label per subject for separate histograms.
    title : str or None, optional
        Figure title.

    Returns
    -------
    Figure
    """
    fig, ax = plt.subplots(figsize=(6, 4))
    slopes = np.asarray(slopes, dtype=float)

    if group_labels is not None:
        group_labels = np.asarray(group_labels)
        for g in np.unique(group_labels):
            mask = group_labels == g
            color = condition_color(str(g))
            ax.hist(slopes[mask], bins=15, alpha=0.5, color=color, label=str(g))
        ax.legend(frameon=False)
    else:
        ax.hist(slopes[~np.isnan(slopes)], bins=15, alpha=0.7, color="steelblue")

    ax.axvline(0, color="black", linestyle="--", linewidth=0.8)
    ax.set_xlabel("Slope")
    ax.set_ylabel("Count")
    ax.set_title(title or "Per-Subject Slope Distribution")
    fig.tight_layout()
    return fig


def plot_coefficient_scatter(
    coef_df: pd.DataFrame,
    x_coef: str,
    y_coef: str,
    group_col: str | None = None,
    title: str | None = None,
) -> Figure:
    """Scatter plot of regression coefficients, one dot per subject.

    Parameters
    ----------
    coef_df : pd.DataFrame
        From :func:`~mp_analysis.iti_analysis.run_iti_analysis_per_subject`.
    x_coef, y_coef : str
        Column names for x and y coefficients (e.g. ``"coef_0"``, ``"coef_1"``).
    group_col : str or None, optional
        Column for grouping.
    title : str or None, optional
        Figure title.

    Returns
    -------
    Figure
    """
    fig, ax = plt.subplots(figsize=(6, 5))

    if group_col is not None and group_col in coef_df.columns:
        for g, grp in coef_df.groupby(group_col):
            color = condition_color(str(g))
            ax.scatter(grp[x_coef], grp[y_coef], color=color, label=str(g), alpha=0.7)
        ax.legend(frameon=False)
    else:
        ax.scatter(coef_df[x_coef], coef_df[y_coef], alpha=0.7, color="steelblue")

    ax.set_xlabel(x_coef.replace("_", " ").title())
    ax.set_ylabel(y_coef.replace("_", " ").title())
    ax.set_title(title or f"{x_coef} vs {y_coef}")
    fig.tight_layout()
    return fig
