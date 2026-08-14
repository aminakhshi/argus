from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from argus.dataset import Dataset

from .base import ToolResult


class DatasetSummaryTool:
    name = "dataset_summary"
    description = "Return governed counts and column metadata from an Argus dataset."

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser().resolve()

    def run(self, arguments: Mapping[str, Any]) -> ToolResult:
        experiment = str(arguments.get("experiment", "")).strip()
        try:
            dataset = Dataset(self.root)
            animals = dataset.table("animals")
            sessions = dataset.table("sessions")
            trials = dataset.view("trials", assert_fresh=False)
            if experiment and "experiment_id" in sessions:
                session_ids = sessions.loc[
                    sessions["experiment_id"].astype(str) == experiment, "session_id"
                ]
                sessions = sessions[sessions["session_id"].isin(session_ids)]
                if "session_id" in trials:
                    trials = trials[trials["session_id"].isin(session_ids)]
                if "animal_id" in sessions:
                    animals = animals[animals["animal_id"].isin(sessions["animal_id"])]
            payload = {
                "experiment": experiment or "all",
                "animals": int(len(animals)),
                "sessions": int(len(sessions)),
                "trials": int(len(trials)),
                "trial_columns": sorted(str(column) for column in trials.columns),
            }
            return ToolResult(self.name, json.dumps(payload, sort_keys=True), payload)
        except Exception as exc:
            return ToolResult(
                self.name,
                "",
                {"root": str(self.root)},
                error=f"{type(exc).__name__}: {exc}",
            )

