"""Rebuild the canonical ARGUS dataset from catalogs + raw inputs.

This reconstructs the canonical layer — ``data/tables``, ``data/views``, and
the photometry ``data/session_store`` — deterministically from the authored
catalogs (``catalogs/*.yaml``) and the raw inputs under ``data/raw/<exp>/``
(behavioral CSVs and the raw ``.doric`` photometry files). Derived
tables/views/session_store are *not* tracked in git — they are rebuilt with
this command on a fresh checkout, in CI, and for disaster recovery.

For photometry, ARGUS ingest reads each raw ``.doric`` directly (wrapping the
validated ``photometry_analysis.io.doric.load_doric``) and writes the canonical
``data/session_store/<animal>/<session>.h5`` — so the heavy raw ``.doric`` must
be present for every photometry session it builds. There is no separate
extraction step; the legacy ``scripts/_legacy/setup_photometry_data.py`` (which wrote
the old ``data/photometry_sessions/`` store) is a frozen parity anchor, not part
of this path. See ``docs/guides/DATA_MANAGEMENT.md`` for the full data model.

Usage:
    python scripts/build_dataset.py                 # build all catalogs, clean
    python scripts/build_dataset.py --no-clean      # append into existing tables
    python scripts/build_dataset.py --catalog catalogs/clonidine_pilot.yaml ...
"""

from __future__ import annotations

import argparse
from pathlib import Path

from argus import resolve_data_root
from argus.ingest import build_dataset, discover_catalogs

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--catalog",
        action="append",
        dest="catalogs",
        help="Catalog YAML to ingest (repeatable). Default: all non-template "
        "catalogs under catalogs/.",
    )
    parser.add_argument(
        "--no-clean",
        action="store_false",
        dest="clean",
        help="Append into existing tables instead of clearing tables/ + views/.",
    )
    parser.add_argument(
        "--root",
        default=str(resolve_data_root(project_root=PROJECT_ROOT)),
        help="Dataset root (default: $ARGUS_DATA_ROOT, else <project_root>/data).",
    )
    args = parser.parse_args()

    catalogs = args.catalogs
    if catalogs is None:
        catalogs = [str(p) for p in discover_catalogs(PROJECT_ROOT / "catalogs")]

    print(f"Project root: {PROJECT_ROOT}")
    print(f"Dataset root: {args.root}  (clean={args.clean})")
    print("Catalogs:")
    for c in catalogs:
        print(f"  - {c}")

    result = build_dataset(
        args.root,
        catalogs=catalogs,
        project_root=PROJECT_ROOT,
        clean=args.clean,
    )

    print(f"\nBuilt {len(result['tables'])} tables, {len(result['views'])} views "
          f"in {result['steps']} steps.")
    print(f"Validation: {result['validation']}")


if __name__ == "__main__":
    main()
