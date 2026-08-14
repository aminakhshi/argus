"""Behavioral-photometry integration.

Bridges between photometry epoch metrics and behavioral trial-level data
from ``mp_analysis``. Enables cross-domain analyses: correlating neural
signals with WSLS, ITI, entropy, response time, etc.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pandas as pd

from photometry_analysis._deprecated import deprecated

if TYPE_CHECKING:
    from photometry_analysis.io.session import PhotometrySession


@deprecated(
    name="photometry_analysis.integration.enrich_events",
    replacement="argus ds.relate(...) / Dataset.event_trial_features(...)",
    note=(
        "Replaced by ARGUS's typed-ID relate join (no trial_number joins); "
        "kept only for back-compat with direct photometry_analysis use."
    ),
)
def enrich_events(
    session: PhotometrySession,
    behavioral_df: pd.DataFrame,
    merge_on: str = "trial_number",
) -> PhotometrySession:
    """Merge behavioral columns into a session's event table.

    Adds columns like ``win_stay``, ``lose_switch``, ``iti``,
    ``session_entropy``, etc. from a behavioral DataFrame produced by
    ``mp_analysis`` into the photometry session's events. After
    enrichment, ``split_epochs(epoch_data, "win_stay")`` works directly.

    Parameters
    ----------
    session : PhotometrySession
        Loaded photometry session.
    behavioral_df : DataFrame
        Behavioral trial data from ``mp_analysis.io.load_experiment``
        or ``mp_analysis.metrics.add_wsls`` / ``add_session_metrics``.
        Must contain *merge_on* column.
    merge_on : str
        Column to join on. Default ``"trial_number"``.

    Returns
    -------
    PhotometrySession
        New session with enriched events. All other fields (signals,
        raw, metadata, preprocessing) are shared references, not copies.
    """
    from photometry_analysis.io.session import PhotometrySession as _PS

    if merge_on not in session.events.columns:
        raise ValueError(
            f"Column '{merge_on}' not found in session events. "
            f"Available: {list(session.events.columns)}"
        )
    if merge_on not in behavioral_df.columns:
        raise ValueError(
            f"Column '{merge_on}' not found in behavioral DataFrame. "
            f"Available: {list(behavioral_df.columns)}"
        )

    # Identify new columns to add (avoid duplicating existing ones)
    existing_cols = set(session.events.columns)
    new_cols = [c for c in behavioral_df.columns
                if c not in existing_cols or c == merge_on]

    beh_subset = behavioral_df[new_cols].copy()

    enriched = session.events.merge(
        beh_subset, on=merge_on, how="left",
    )

    return _PS(
        signals=session._signals,
        raw=session.raw,
        events=enriched,
        metadata=session.metadata,
        preprocessing=session.preprocessing,
    )


@deprecated(
    name="photometry_analysis.integration.merge_epoch_behavior",
    replacement="argus ds.aggregate(...) joined via ds.relate(...)",
    note=(
        "Replaced by ARGUS's typed-ID relate join (no trial_number joins); "
        "kept only for back-compat with direct photometry_analysis use."
    ),
)
def merge_epoch_behavior(
    epoch_summary_df: pd.DataFrame,
    behavioral_df: pd.DataFrame,
    on: str = "trial_number",
) -> pd.DataFrame:
    """Merge epoch summary metrics with behavioral data.

    Combines per-trial photometry metrics (peak amplitude, AUC, etc.)
    with behavioral metrics (WSLS, ITI, entropy, etc.) into a single
    DataFrame ready for correlation, regression, or grouping.

    Parameters
    ----------
    epoch_summary_df : DataFrame
        Output of :func:`~photometry_analysis.epochs.epoch_summary`.
        Must contain *on* column.
    behavioral_df : DataFrame
        Behavioral trial data. Must contain *on* column.
    on : str
        Column to join on. Default ``"trial_number"``.

    Returns
    -------
    DataFrame
        Combined DataFrame with one row per trial, containing both
        photometry and behavioral metrics. Columns from both inputs
        are included; shared columns (other than *on*) use the
        epoch_summary version with behavioral suffixed ``_beh``.
    """
    if on not in epoch_summary_df.columns:
        raise ValueError(
            f"Column '{on}' not found in epoch summary. "
            f"Available: {list(epoch_summary_df.columns)}"
        )
    if on not in behavioral_df.columns:
        raise ValueError(
            f"Column '{on}' not found in behavioral DataFrame. "
            f"Available: {list(behavioral_df.columns)}"
        )

    merged = epoch_summary_df.merge(
        behavioral_df, on=on, how="left", suffixes=("", "_beh"),
    )
    return merged
