#!/usr/bin/env python
"""Validate an experiment catalog and print a friendly summary (or problem list).

Authoring-time check used by the ``onboard`` skill. Works for both modalities —
it dispatches on the catalog's ``photometry:`` section. On success it prints a
one-line summary; on failure it prints a numbered list of problems and exits 1,
never a Python traceback.

Usage:
    python scripts/validate_catalog.py catalogs/<experiment_id>.yaml
"""

from __future__ import annotations

import sys

from argus import CatalogValidationError, validate_catalog


def main() -> int:
    if len(sys.argv) == 2 and sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        return 0
    if len(sys.argv) != 2:
        print(
            "usage: python scripts/validate_catalog.py catalogs/<experiment_id>.yaml",
            file=sys.stderr,
        )
        return 2
    try:
        summary = validate_catalog(sys.argv[1])
    except CatalogValidationError as exc:
        print(f"✗ {exc}")
        return 1
    extra = f", {summary['n_channels']} channels" if summary["n_channels"] else ""
    print(
        f"✓ Catalog '{summary['id']}' valid — {summary['modality']}: "
        f"{summary['n_animals']} animals, {summary['n_conditions']} "
        f"conditions{extra}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
