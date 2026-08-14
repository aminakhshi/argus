"""Smoke test for the read-only raw-dataset inspector (``scripts/inspect_dataset.py``).

The inspector is onboarding step 0 — it reports a raw ``.doric`` session's
channels / digital lines / sampling and the behavioral CSV columns so a new
user can author a catalog. This test runs it end-to-end on the committed
P7757 Long pilot fixture (the small ``.doric`` that ships in git) and checks
the report surfaces the expected fields. It is a smoke test, not a parity test:
it guards the tool from silent breakage, not the numbers.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_SCRIPT = _REPO / "scripts" / "inspect_dataset.py"
_SESSION = (
    _REPO / "data" / "raw" / "photometry_mp_pilot"
    / "P7757_2026_03_21_22_02_52_S01_Long"
)


def test_inspect_session_folder_smoke():
    if not _SESSION.is_dir() or not list(_SESSION.glob("*.doric")):
        pytest.skip("pilot .doric fixture not present")

    res = subprocess.run(
        [sys.executable, str(_SCRIPT), str(_SESSION)],
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stderr
    out = res.stdout
    # Recognized NC500 layout → named channels + digital lines.
    assert "Doric NC500 default map" in out
    assert "green" in out and "red_VS" in out
    # Behavioral CSV columns surfaced, incl. the pilot's sync event.
    assert "tone_on_ts" in out
    # The catalog-readiness checklist is the actionable output.
    assert "CATALOG-READINESS CHECKLIST" in out
    assert "P7757" in out  # animal inferred from the folder name
