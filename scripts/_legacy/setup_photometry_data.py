"""LEGACY — do NOT run. Frozen B3/B4 photometry parity anchor.

This script predates the ARGUS ingest path. ``python scripts/build_dataset.py``
now reads each raw ``.doric`` directly and writes the canonical
``data/session_store/`` — there is no separate extraction step. This file is
retained only as a frozen parity anchor for the B3/B4 regression baselines (it
wrote the legacy ``data/photometry_sessions/`` store). It is NOT part of the
supported onboarding path — see ``scripts/README.md`` and
``docs/guides/HOW_TO_ADD_A_PHOTOMETRY_EXPERIMENT.md``.

----------------------------------------------------------------------------

Setup script: extract all photometry sessions into analysis-ready .h5 files.

Run this ONCE before opening the notebook. Creates one .h5 per session
in ``sessions_path``. Preprocessing is applied on demand by the analysis
code (using parameters from the catalog's ``analysis.preprocessing``
block), so no separate preprocess step is needed.

Usage:
    python scripts/setup_photometry_data.py
"""

from pathlib import Path
import warnings

warnings.filterwarnings("ignore")

from photometry_analysis.io import extract_all
from photometry_analysis.catalog import (
    load_photometry_catalog, get_data_paths, get_preprocessing_params,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
catalog = load_photometry_catalog(PROJECT_ROOT / "catalogs" / "photometry_mp_pilot.yaml")
paths = get_data_paths(catalog)
preproc = get_preprocessing_params(catalog)

SOURCE_DIR = PROJECT_ROOT / paths["source_path"]
SESSIONS_DIR = PROJECT_ROOT / paths["sessions_path"]

print(f"Source:   {SOURCE_DIR}")
print(f"Sessions: {SESSIONS_DIR}")
print(f"Default preprocessing: {preproc['method']} "
      f"(applied on demand at analysis time)")
print()

print("=" * 50)
print("Extracting sessions from source files...")
print("=" * 50)
results = extract_all(SOURCE_DIR, SESSIONS_DIR)
for r in results:
    print(f"  {r['animal_id']}_{r['date']}: {r['status']}")
print()

n_sessions = len(list(SESSIONS_DIR.glob("*.h5")))
print(f"Done! {n_sessions} sessions ready in {SESSIONS_DIR}")
print(f"\nNote: this script is a retired pre-ARGUS parity anchor. The supported")
print(f"path is `python scripts/build_dataset.py`. ARGUS-native reference notebook:")
print(f"  marimo edit notebooks/examples/photometry_mp_pilot_argus.py")
