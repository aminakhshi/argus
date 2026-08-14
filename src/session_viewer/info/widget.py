"""Info panel showing current trial metadata.

Displays animal ID, session date, current time, trial number,
outcome, and choice. Updated on every time change.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QFormLayout, QLabel, QWidget


class InfoPanel(QWidget):
    """Panel displaying current session and trial information."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumWidth(220)
        self.setObjectName("infoPanel")
        self.setStyleSheet("""
            QWidget#infoPanel {
                background-color: #26272b;
                border: 1px solid #3b3d43;
                border-radius: 6px;
            }
            QLabel { font-size: 12px; }
        """)

        def _key(text: str) -> QLabel:
            lbl = QLabel(text)
            lbl.setStyleSheet("color: #9ca3af; background: transparent;")
            return lbl

        def _value() -> QLabel:
            lbl = QLabel("—")
            lbl.setStyleSheet(
                "color: #f3f4f6; font-weight: 600; background: transparent;"
            )
            return lbl

        self._animal_label = _value()
        self._date_label = _value()
        self._time_label = _value()
        self._time_label.setText("0.000 s")
        self._trial_label = _value()
        self._outcome_label = _value()
        self._choice_label = _value()

        layout = QFormLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)
        layout.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        layout.addRow(_key("Animal"), self._animal_label)
        layout.addRow(_key("Date"), self._date_label)
        layout.addRow(_key("Time"), self._time_label)
        layout.addRow(_key("Trial"), self._trial_label)
        layout.addRow(_key("Outcome"), self._outcome_label)
        layout.addRow(_key("Choice"), self._choice_label)

        # Session data
        self._events: pd.DataFrame | None = None
        self._trial_starts: np.ndarray | None = None

    def load_session(self, metadata: dict, events: pd.DataFrame) -> None:
        """Load session metadata and events table.

        Parameters
        ----------
        metadata : dict
            Must contain ``animal_id`` and ``session_date``.
        events : DataFrame
            Must contain ``trial_number`` and ideally ``tone_on_s``,
            ``outcome``, ``choice``.
        """
        self._animal_label.setText(str(metadata.get("animal_id", "?")))
        self._date_label.setText(str(metadata.get("session_date", "?")))

        self._events = events
        # Build sorted array of trial start times for binary search
        if "tone_on_s" in events.columns:
            self._trial_starts = events["tone_on_s"].values
        elif "trial_start_s" in events.columns:
            self._trial_starts = events["trial_start_s"].values
        else:
            self._trial_starts = None

    def update_info(self, phot_time_s: float) -> None:
        """Update display for the given photometry time."""
        self._time_label.setText(f"{phot_time_s:.3f} s")

        if self._events is None or self._trial_starts is None:
            return

        # Binary search for current trial (last trial that started <= phot_time)
        idx = np.searchsorted(self._trial_starts, phot_time_s, side="right") - 1
        if idx < 0 or idx >= len(self._events):
            self._trial_label.setText("—")
            self._outcome_label.setText("—")
            self._choice_label.setText("—")
            return

        row = self._events.iloc[idx]
        self._trial_label.setText(str(int(row.get("trial_number", 0))))

        outcome = row.get("outcome", np.nan)
        base = "background: transparent; font-weight: 700;"
        if outcome == 0.0:
            self._outcome_label.setText("Win")
            self._outcome_label.setStyleSheet(f"color: #34d399; {base}")
        elif outcome == 1.0:
            self._outcome_label.setText("Loss")
            self._outcome_label.setStyleSheet(f"color: #f97316; {base}")
        else:
            self._outcome_label.setText("—")
            self._outcome_label.setStyleSheet(
                "color: #f3f4f6; background: transparent; font-weight: 600;"
            )

        choice = row.get("choice", "")
        self._choice_label.setText(str(choice) if choice else "—")
