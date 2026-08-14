"""Trial strip — a scrolling window of ±2 trials around the current time.

Shows the chosen well (L or R), outcome (win/loss color), and an EFS
badge when the animal sampled both wells before choosing.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget


def backfill_efs(events: pd.DataFrame, metadata: dict) -> tuple[pd.DataFrame, str]:
    """Return *(events, status)* with a ``sampled_both_wells`` column if possible.

    ``status`` is a human-readable string describing what happened — useful
    to surface in the status bar so the user can tell whether EFS is live.

    If the column is already present, *events* is returned unchanged. Otherwise
    the source behavioral CSV (path stored in ``metadata['source_behavioral']``)
    is loaded and EFS is computed via :func:`mp_analysis.io._derived
    ._compute_sampled_both_wells`, then merged in on ``trial_number``.
    """
    if "sampled_both_wells" in events.columns:
        n_yes = int((events["sampled_both_wells"] == 1).sum())
        return events, f"EFS: already in events ({n_yes} trials Y)"

    source = metadata.get("source_behavioral")
    if not source:
        return events, "EFS: unavailable (no source_behavioral in h5 metadata)"
    csv_path = Path(source)
    if not csv_path.exists():
        return events, f"EFS: unavailable (source CSV not found: {csv_path})"

    try:
        from mp_analysis.io._derived import _compute_sampled_both_wells

        raw = _minimal_parse_for_efs(csv_path)
        efs = _compute_sampled_both_wells(raw)
        raw = raw.assign(sampled_both_wells=efs)
        merged = events.merge(
            raw[["trial_number", "sampled_both_wells"]],
            on="trial_number", how="left",
        )
        n_yes = int((merged["sampled_both_wells"] == 1).sum())
        n_no = int((merged["sampled_both_wells"] == 0).sum())
        return merged, f"EFS: backfilled from CSV ({n_yes} Y, {n_no} N)"
    except Exception as exc:
        return events, f"EFS: backfill failed — {type(exc).__name__}: {exc}"


def _minimal_parse_for_efs(csv_path: Path) -> pd.DataFrame:
    """Minimal CSV parse for EFS computation — avoids the full
    :func:`mp_analysis.io.load_session` loader, which fails on some CSVs
    whose ``trial_start_ts`` column is kept as string dtype.

    Returns a DataFrame with the columns required by
    ``_compute_sampled_both_wells``: ``session_id``, ``trial_number``,
    ``odor_port_on_ts`` (float), ``L_well_all_off_ts``, ``R_well_all_off_ts``.
    """
    df = pd.read_csv(csv_path, low_memory=False)
    df.columns = df.columns.str.strip()
    for col in df.select_dtypes(include="object").columns:
        df[col] = df[col].str.strip()
    df = df.iloc[:-1].reset_index(drop=True)  # always-empty last row
    df.insert(0, "session_id", csv_path.stem)
    df.insert(1, "trial_number", range(1, len(df) + 1))
    if "odor_port_on_ts" in df.columns:
        df["odor_port_on_ts"] = pd.to_numeric(
            df["odor_port_on_ts"], errors="coerce"
        )
    return df


WIN_COLOR = "#34d399"      # green — matches InfoPanel
LOSS_COLOR = "#f97316"     # orange — matches InfoPanel
UNKNOWN_COLOR = "#6b7280"  # gray — missing outcome
EMPTY_BG = "#2a2c31"
MUTED_FG = "#9ca3af"
BRIGHT_FG = "#f3f4f6"
CURRENT_BORDER = "#ef4444"


class _TrialRow(QFrame):
    """One row: trial number, L cell, R cell, EFS badge."""

    CELL = 26

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("trialRow")
        self._set_current(False)

        self._num = QLabel("")
        self._num.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._num.setFixedWidth(34)

        self._l = self._make_cell()
        self._r = self._make_cell()

        self._efs = QLabel("")
        self._efs.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._efs.setFixedWidth(36)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 2, 4, 2)
        lay.setSpacing(6)
        lay.addWidget(self._num)
        lay.addWidget(self._l)
        lay.addWidget(self._r)
        lay.addWidget(self._efs)

    def _make_cell(self) -> QLabel:
        lbl = QLabel("")
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setFixedSize(self.CELL, self.CELL)
        lbl.setStyleSheet(self._cell_style(None, None))
        return lbl

    @staticmethod
    def _cell_style(letter: str | None, color: str | None) -> str:
        if letter is None:
            return (
                f"QLabel {{ background: {EMPTY_BG}; border: 1px solid #3b3d43;"
                " border-radius: 4px; color: #4b5563;"
                " font-weight: 700; font-size: 13px; }"
            )
        return (
            f"QLabel {{ background: {color}; border: 1px solid {color};"
            " border-radius: 4px; color: #0f1012;"
            " font-weight: 800; font-size: 13px; }"
        )

    def _set_current(self, is_current: bool) -> None:
        border = CURRENT_BORDER if is_current else "transparent"
        self.setStyleSheet(
            f"QFrame#trialRow {{ background: transparent;"
            f" border: 2px solid {border};"
            " border-radius: 6px; }"
        )

    def clear(self) -> None:
        self._set_current(False)
        self._num.setText("")
        self._l.setText("")
        self._l.setStyleSheet(self._cell_style(None, None))
        self._r.setText("")
        self._r.setStyleSheet(self._cell_style(None, None))
        self._efs.setText("")

    def set_trial(
        self,
        trial_num: int,
        choice: str | None,
        outcome: float | None,
        efs: bool | None,
        is_current: bool,
    ) -> None:
        """Populate the row.

        ``efs`` semantics: ``True`` → "Y" (sampled both wells), ``False`` → "N",
        ``None`` → "—" (column absent from events or value is NaN).
        """
        self._set_current(is_current)
        fg = BRIGHT_FG if is_current else MUTED_FG
        weight = "700" if is_current else "500"
        self._num.setText(str(trial_num))
        self._num.setStyleSheet(
            f"color: {fg}; background: transparent; font-weight: {weight};"
        )

        if outcome == 0.0:
            color = WIN_COLOR
        elif outcome == 1.0:
            color = LOSS_COLOR
        else:
            color = UNKNOWN_COLOR

        if choice == "L":
            self._l.setText("L")
            self._l.setStyleSheet(self._cell_style("L", color))
            self._r.setText("")
            self._r.setStyleSheet(self._cell_style(None, None))
        elif choice == "R":
            self._l.setText("")
            self._l.setStyleSheet(self._cell_style(None, None))
            self._r.setText("R")
            self._r.setStyleSheet(self._cell_style("R", color))
        else:
            # No choice recorded — show both cells empty
            self._l.setText("")
            self._l.setStyleSheet(self._cell_style(None, None))
            self._r.setText("")
            self._r.setStyleSheet(self._cell_style(None, None))

        if efs is True:
            self._efs.setText("Y")
            self._efs.setStyleSheet(
                "color: #fbbf24; background: transparent;"
                " font-weight: 800; font-size: 12px;"
            )
        elif efs is False:
            self._efs.setText("N")
            self._efs.setStyleSheet(
                f"color: {MUTED_FG}; background: transparent;"
                " font-weight: 600; font-size: 12px;"
            )
        else:
            self._efs.setText("—")
            self._efs.setStyleSheet(
                "color: #4b5563; background: transparent;"
                " font-weight: 500; font-size: 12px;"
            )


class TrialStripWidget(QWidget):
    """Rolling window of ±2 trials around the current playback time.

    Each row shows the trial number, the chosen well (L or R, colored by
    outcome — green=win, orange=loss), and an "EFS" badge if the animal
    sampled both wells before committing. The current trial has a red border.
    """

    WINDOW_RADIUS = 2

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("trialStrip")
        self.setMinimumWidth(220)
        self.setStyleSheet("""
            QWidget#trialStrip {
                background-color: #26272b;
                border: 1px solid #3b3d43;
                border-radius: 6px;
            }
            QLabel { font-size: 12px; }
        """)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 10, 12, 10)
        outer.setSpacing(2)

        # Title
        title = QLabel("Trials")
        title.setStyleSheet(
            f"color: {BRIGHT_FG}; background: transparent;"
            " font-weight: 700; font-size: 13px;"
        )
        outer.addWidget(title)

        # Column headers
        header = QHBoxLayout()
        header.setContentsMargins(4, 2, 4, 2)
        header.setSpacing(6)
        for text, width in (("#", 34), ("L", _TrialRow.CELL),
                            ("R", _TrialRow.CELL), ("EFS", 36)):
            lbl = QLabel(text)
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setFixedWidth(width)
            lbl.setStyleSheet(
                f"color: {MUTED_FG}; background: transparent;"
                " font-weight: 600; font-size: 11px;"
            )
            header.addWidget(lbl)
        outer.addLayout(header)

        # Rows
        self._rows: list[_TrialRow] = []
        for _ in range(2 * self.WINDOW_RADIUS + 1):
            row = _TrialRow()
            outer.addWidget(row)
            self._rows.append(row)
        outer.addStretch(1)

        self._events: pd.DataFrame | None = None
        self._trial_starts: np.ndarray | None = None

    def load_session(self, events: pd.DataFrame) -> None:
        """Bind the trial table. ``events`` must have ``trial_number`` and a
        trial-start column (``tone_on_s`` or ``trial_start_s``)."""
        self._events = events
        if "tone_on_s" in events.columns:
            self._trial_starts = events["tone_on_s"].values
        elif "trial_start_s" in events.columns:
            self._trial_starts = events["trial_start_s"].values
        else:
            self._trial_starts = None
        for row in self._rows:
            row.clear()

    def update_info(self, phot_time_s: float) -> None:
        """Refresh the strip for the given photometry time."""
        if self._events is None or self._trial_starts is None:
            return

        n = len(self._events)
        cur = int(np.searchsorted(self._trial_starts, phot_time_s, side="right") - 1)
        cur = max(0, min(cur, n - 1))

        for row_i, offset in enumerate(
            range(-self.WINDOW_RADIUS, self.WINDOW_RADIUS + 1)
        ):
            idx = cur + offset
            if idx < 0 or idx >= n:
                self._rows[row_i].clear()
                continue

            row_data = self._events.iloc[idx]
            trial_num_val = row_data.get("trial_number", np.nan)
            if pd.isna(trial_num_val):
                self._rows[row_i].clear()
                continue
            trial_num = int(trial_num_val)

            choice = row_data.get("choice", None)
            if choice is None or (isinstance(choice, float) and pd.isna(choice)):
                choice = None
            else:
                choice = str(choice)

            outcome_val = row_data.get("outcome", np.nan)
            outcome = None if pd.isna(outcome_val) else float(outcome_val)

            if "sampled_both_wells" in self._events.columns:
                efs_val = row_data.get("sampled_both_wells", np.nan)
                efs: bool | None = (
                    None if pd.isna(efs_val) else bool(int(efs_val))
                )
            else:
                efs = None

            self._rows[row_i].set_trial(
                trial_num, choice, outcome, efs, is_current=(offset == 0)
            )
