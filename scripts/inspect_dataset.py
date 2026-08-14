#!/usr/bin/env python
"""Inspect a raw experiment / session directory before authoring a ARGUS catalog.

READ-ONLY diagnostic — it never writes anything. Point it at:

  - a raw experiment dir (e.g. ``data/raw/photometry_mp_pilot``),
  - a single session folder, or
  - a single ``.doric`` file,

and it reports what's actually inside: photometry analog channels, digital /
sync lines, sampling rates, durations; behavioral CSV columns; plus a
**catalog-readiness checklist** — what ARGUS can infer for you vs. what you must
author.

This is step 0 of bringing a new experiment into ARGUS
(see ``docs/guides/HOW_TO_ADD_A_PHOTOMETRY_EXPERIMENT.md``): it answers "what does this
data look like?" so you can fill the catalog's ``photometry.channels`` / ``sync``
map. After authoring the catalog and placing raw under ``data/raw/<id>/``, run
``python scripts/build_dataset.py`` — ARGUS reads the ``.doric`` directly (no
legacy extraction step).

For a recognized Doric NC500 layout it wraps the validated reader
(``photometry_analysis.io.doric.load_doric``); for any other layout it falls
back to a raw HDF5 structure dump so unfamiliar files are still legible. (The
``.doric`` is a *raw vendor* file, not a ARGUS canonical backend, so reading its
HDF5 structure directly here is appropriate — the no-direct-backend rule governs
the canonical session store / Parquet, not raw inspection.)

Usage:
    python scripts/inspect_dataset.py data/raw/photometry_mp_pilot
    python scripts/inspect_dataset.py path/to/SessionFolder
    python scripts/inspect_dataset.py path/to/recording.doric
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import h5py
import pandas as pd


def inspect_doric(path: Path) -> dict:
    """Report the channel / digital / sampling structure of one ``.doric`` file.

    Tries the validated NC500 reader first (clean named channels); on a layout
    mismatch, walks the HDF5 tree so the real structure is still visible.
    Returns a findings dict and prints a human-readable summary.
    """
    print(f"  .doric  : {path.name}")
    try:
        from photometry_analysis.io.doric import load_doric

        d = load_doric(path)
        sig = [c for c in d["signals"].columns if c != "time_s"]
        dig = [c for c in d["digital"].columns if c != "time_s"]
        m = d["metadata"]
        dur = m["n_samples"] / m["fs"] if m["fs"] else 0.0
        print("    layout       : Doric NC500 default map ✓")
        print(
            f"    channels     : {', '.join(sig)}  "
            f"({m['fs']:.0f} Hz, {m['n_samples']:,} samples, {dur:.0f} s)"
        )
        print(
            f"    digital      : {', '.join(dig)}  "
            f"({m['fs_digital']:.0f} Hz, {m['n_digital_samples']:,} samples)"
        )
        return {"ok": True, "channels": sig, "digital": dig, "metadata": m}
    except Exception as e:  # noqa: BLE001 — diagnostic: report any reader failure
        print(f"    layout       : default NC500 map did NOT load "
              f"({type(e).__name__}: {e})")
        print("    → raw HDF5 structure (use it to build a custom signal_map):")
        tree = _doric_tree(path)
        for line in tree:
            print(f"        {line}")
        return {"ok": False, "tree": tree, "error": str(e)}


def _doric_tree(path: Path, max_lines: int = 60) -> list[str]:
    """Raw HDF5 dataset paths + shapes for an unrecognized ``.doric`` layout."""
    lines: list[str] = []

    def _visit(name: str, obj) -> None:
        if isinstance(obj, h5py.Dataset) and not name.endswith("/Time"):
            lines.append(f"{name}  shape={tuple(obj.shape)}")

    with h5py.File(path, "r") as f:
        f.visititems(_visit)
    if len(lines) > max_lines:
        lines = lines[:max_lines] + [f"... ({len(lines) - max_lines} more datasets)"]
    return lines


def inspect_behavior_csv(path: Path) -> dict:
    """Report columns + row count of a behavioral CSV; flag event-time candidates."""
    df = pd.read_csv(path)
    cols = [c.strip() for c in df.columns]
    # Behavioral-event timestamps follow the lab's ``*_ts`` convention — the
    # columns sync.behavioral_event is chosen from (e.g. ``tone_on_ts``).
    event_like = [c for c in cols if c.lower().endswith("_ts")]
    print(f"  behavior: {path.name}  ({len(df):,} rows, {len(cols)} cols)")
    print(f"    columns      : {', '.join(cols)}")
    print(
        "    event-time candidates (*_ts → sync.behavioral_event): "
        f"{', '.join(event_like) or '(none with a _ts suffix — read columns above)'}"
    )
    return {"columns": cols, "n_rows": len(df), "event_candidates": event_like}


def _first_match(folder: Path, patterns: tuple[str, ...]) -> Path | None:
    for pat in patterns:
        hits = sorted(folder.glob(pat))
        if hits:
            return hits[0]
    return None


def inspect_session_folder(folder: Path) -> dict:
    """Inspect one session folder: its ``.doric`` and behavioral CSV."""
    try:
        from argus.ingest.metadata import parse_session_stem

        parsed = parse_session_stem(folder.name)
    except Exception:  # noqa: BLE001
        parsed = None
    label = f"{parsed[0]} / {parsed[1]}" if parsed else "(unparsed folder name)"
    print(f"\n▸ session folder: {folder.name}   [{label}]")

    findings: dict = {"folder": folder.name, "parsed": parsed}
    doric = _first_match(folder, ("*Photometry.doric", "*.doric"))
    if doric is not None:
        findings["doric"] = inspect_doric(doric)
    else:
        print("  .doric  : (none found)")
    beh = _first_match(folder, ("*BEH.csv", "*Beh.csv", "*.csv"))
    if beh is not None:
        findings["behavior"] = inspect_behavior_csv(beh)
    else:
        print("  behavior: (no .csv found)")
    return findings


def _readiness_checklist(session_findings: list[dict]) -> None:
    """Print what ARGUS can infer vs. what the author must supply for the catalog."""
    animals = sorted(
        {f["parsed"][0] for f in session_findings if f.get("parsed")}
    )
    first_doric = next(
        (f["doric"] for f in session_findings if f.get("doric", {}).get("ok")),
        None,
    )
    first_beh = next(
        (f["behavior"] for f in session_findings if f.get("behavior")), None
    )

    print("\n" + "=" * 70)
    print("CATALOG-READINESS CHECKLIST")
    print("=" * 70)
    print("ARGUS can infer these for you:")
    print(f"  • animals (from folder names)     : {', '.join(animals) or '(none parsed)'}")
    print(f"  • sessions discovered             : {len(session_findings)}")
    if first_doric:
        print(f"  • photometry channels present     : {', '.join(first_doric['channels'])}")
        print(f"  • digital lines present           : {', '.join(first_doric['digital'])}")
    if first_beh:
        print(f"  • behavioral-event candidates     : "
              f"{', '.join(first_beh['event_candidates']) or '(inspect columns)'}")

    print("\nYou must author (ARGUS cannot infer experimental meaning):")
    print("  • conditions          — what varies across sessions, and which session is which")
    print("  • photometry.channels — per channel: indicator / measures / region")
    print("  • photometry.sync.digital_channel  — which digital line is the behavioral sync")
    print("  • photometry.sync.behavioral_event — which CSV column timestamps the event")
    print("  • groups              — how animals group for analysis")

    print("\nNext:")
    print("  1. cp catalogs/_photometry_template.yaml catalogs/<experiment_id>.yaml")
    print("  2. fill the fields above (set data.source_path: data/raw/<experiment_id>)")
    print("  3. place raw under data/raw/<experiment_id>/<session_folder>/")
    print("  4. python scripts/build_dataset.py   # ARGUS reads the .doric directly")
    print("  See docs/guides/HOW_TO_ADD_A_PHOTOMETRY_EXPERIMENT.md for the full walkthrough.")


def inspect_path(target: Path) -> list[dict]:
    """Dispatch on *target*: a ``.doric`` file, a session folder, or an experiment dir."""
    if target.is_file() and target.suffix == ".doric":
        print(f"Inspecting single .doric: {target}")
        return [{"folder": target.parent.name, "parsed": None,
                 "doric": inspect_doric(target)}]

    if not target.is_dir():
        print(f"error: not a .doric file or directory: {target}", file=sys.stderr)
        return []

    # Session folder = contains a .doric directly; else treat as experiment dir.
    if _first_match(target, ("*.doric",)) is not None:
        return [inspect_session_folder(target)]

    subdirs = sorted(d for d in target.iterdir() if d.is_dir())
    session_dirs = [d for d in subdirs if _first_match(d, ("*.doric", "*.csv"))]
    if not session_dirs:
        print(f"No session folders (with a .doric/.csv) found under {target}")
        return []
    print(f"Inspecting experiment dir: {target}  "
          f"({len(session_dirs)} session folder(s))")
    return [inspect_session_folder(d) for d in session_dirs]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Read-only inspector for a raw ARGUS experiment / session / .doric.",
    )
    parser.add_argument(
        "path",
        type=Path,
        help="Raw experiment dir, a session folder, or a single .doric file.",
    )
    args = parser.parse_args(argv)

    findings = inspect_path(args.path)
    if not findings:
        return 1
    # Only the multi-session / folder views get the catalog checklist.
    if not (args.path.is_file() and args.path.suffix == ".doric"):
        _readiness_checklist(findings)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
