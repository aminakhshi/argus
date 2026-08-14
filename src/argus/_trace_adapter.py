"""SnippetBatch → EpochData adapter (Phase 9.5 S3 — the photometry keystone).

Internal Phase-3 bridge: extracts the reduction the B3/B4 parity tests perform
inline (``tests/regression_v035/test_argus_parity.py:2090-2107``) into one
reusable function, so the frozen photometry reducers
(``photometry_analysis.epochs.group_mean`` / ``epoch_summary`` — hard rule #1,
never rewritten) can consume a ARGUS canonical ``SnippetBatch``. **Not public
API** — S4 ``aggregate_trace`` / S5 ``plot_group_snippets`` are the public
surfaces that consume this.

SPEC basis:
- ``MIGRATION_PLAN_v0.35.md:30`` — ``extract_epochs() → Dataset.snippets()``.
- ``CODE_EXAMPLES_v0.35.md:233`` — a ``SnippetBatch`` is reduced by operating
  on ``batch.data`` directly.
- Missing-sample handling is a **declared** ``missing_policy``
  (``DATA_ARCHITECTURE_v0.35.md:1128`` vocabulary ``{nan_with_mask,
  drop_entity, error}``; :1165 "Rows with missing samples must use
  ``valid_mask`` and declared missing policy ... must not silently return
  shorter vectors"; :1197 ``DefaultStrictPolicy`` = "missing samples masked").
- Grouping metadata (animal/condition) is resolved downstream by
  ``aggregate_trace(ds, batch, by, hierarchy, ...)``
  (``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md:1042``), not baked here.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np
import pandas as pd

if TYPE_CHECKING:
    from photometry_analysis.epochs import EpochData

    from .loaders import SnippetBatch


def _snippetbatch_to_epochdata(
    batch: "SnippetBatch",
    stream: str,
    *,
    missing_policy: str = "drop_entity",
) -> "EpochData":
    """Adapt a single stream of a ``SnippetBatch`` to a photometry ``EpochData``.

    Mirrors the B3/B4 inline reduction exactly, so parity with the frozen
    baselines is preserved by construction.

    Parameters
    ----------
    batch
        A :class:`~argus.loaders.SnippetBatch` from ``Dataset.snippets(...)``.
    stream
        Which ``stream_id`` to extract (one of ``batch.stream_ids``). One
        stream per call (subtract pass: multi-stream batches are handled by
        the caller looping per stream).
    missing_policy
        Declared handling of windows containing out-of-bounds samples
        (``DATA_ARCHITECTURE_v0.35.md:1128`` vocabulary):

        - ``'drop_entity'`` (default, wired): drop any entity whose window has
          a ``False`` ``valid_mask`` sample for this stream. Reproduces the
          frozen B3/B4 baseline + the legacy
          ``photometry_analysis.epochs.extract_epochs`` off-edge drop, and is
          the only policy parity-safe with the frozen reducers (which are
          **not** NaN-aware — masked rows would poison the mean; making them
          NaN-aware would rewrite validated math, hard rule #1).
        - ``'nan_with_mask'`` (spec strict default, :1197): keep fixed shape
          with ``NaN`` where invalid. **Not implemented** — needs a NaN-aware
          reducer (deferred, ``docs/dev/ARGUS_v0.35_DEFERRED.md`` #36).
        - ``'error'``: not implemented (no consumer yet).

    Returns
    -------
    photometry_analysis.epochs.EpochData
        ``epochs`` = ``(n_kept, n_timepoints)`` for *stream*; ``time`` =
        ``batch.time_axis_s``; ``trial_info`` carries only the identity keys
        present on the batch (``entity_id`` + ``session_id``). Richer grouping
        metadata (``animal_id``, ``condition``, …) is joined downstream by
        ``aggregate_trace`` via the Dataset, not baked here.

    Raises
    ------
    KeyError
        If *stream* is not in ``batch.stream_ids``.
    NotImplementedError
        For ``missing_policy in {'nan_with_mask', 'error'}`` (deferred).
    ValueError
        For an unknown ``missing_policy``.
    """
    from photometry_analysis.epochs import EpochData

    stream_ids = list(batch.stream_ids)
    if stream not in stream_ids:
        raise KeyError(
            f"_snippetbatch_to_epochdata: stream {stream!r} not in batch "
            f"stream_ids {stream_ids}."
        )
    stream_idx = stream_ids.index(stream)

    if missing_policy == "drop_entity":
        # Drop any entity whose window has an out-of-bounds sample for this
        # stream — the exact B3/B4 reduction (test_argus_parity.py:2090-2092)
        # and the legacy extract_epochs off-edge drop.
        keep = batch.valid_mask[:, stream_idx, :].all(axis=1)
        epochs = batch.data[keep, stream_idx, :].copy()
        trial_info = pd.DataFrame(
            {
                "entity_id": np.asarray(batch.entity_ids)[keep],
                "session_id": np.asarray(batch.session_ids)[keep],
            }
        )
        return EpochData(
            epochs=epochs,
            time=np.asarray(batch.time_axis_s),
            trial_info=trial_info,
        )

    if missing_policy in ("nan_with_mask", "error"):
        raise NotImplementedError(
            f"_snippetbatch_to_epochdata(missing_policy={missing_policy!r}): "
            f"only 'drop_entity' is wired. 'nan_with_mask' (the spec strict "
            f"default, DATA_ARCHITECTURE:1197) needs a NaN-aware reducer — the "
            f"frozen group_mean/epoch_summary are not NaN-aware and rewriting "
            f"them is hard rule #1; deferred (docs/dev/ARGUS_v0.35_DEFERRED.md #36). "
            f"'error' has no consumer yet."
        )

    raise ValueError(
        f"_snippetbatch_to_epochdata: unknown missing_policy {missing_policy!r}. "
        f"Known: 'drop_entity' (wired), 'nan_with_mask' / 'error' (deferred)."
    )
