# `scripts/_legacy/` — frozen pre-ARGUS parity anchors

These two scripts predate ARGUS and are kept **only** as historical references
for the B1–B5 regression baselines (`tests/regression_v035/freeze_baseline.py`
cites their call sequences in comments). **Do not run them.**

- `setup_photometry_data.py` — pre-ARGUS photometry extractor (`extract_all` →
  `data/photometry_sessions/`); superseded by `python scripts/build_dataset.py`.
- `clonidine_pilot_analysis.py` — pre-ARGUS behavioral one-off that bypasses the
  ARGUS boundary; superseded by `notebooks/examples/clonidine_pilot_argus.py`.

They bypass the ARGUS `Dataset` boundary by design (they are the legacy path the
boundary replaced). Note their internal `Path(__file__).parent.parent` now
resolves to `scripts/` rather than the repo root after this relocation — one
more reason they are not runnable from here. They are frozen: do not edit or run.
