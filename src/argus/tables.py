"""Canonical-table I/O — Parquet readers for ``data/tables/``.

The only legitimate path from disk to a DataFrame in ARGUS. Notebooks and
analysis code must not call ``pd.read_parquet`` or ``h5py.File`` directly
(see ``.claude/rules/argus-migration.md`` hard rule #4).

Two on-disk layouts are recognized:

- **Flat**: ``<root>/tables/<name>.parquet`` — used by ingest-emitted
  canonical tables (animals, sessions, intervals, etc.).
- **Run-partitioned (hive)**: ``<root>/tables/<name>/run_id=<run_id>/part-NNN.parquet``
  — used by tables that AnalysisRunHandle writes append-only
  (``entity_features``, ``analysis_runs``). The partition column
  (``run_id``) is reconstructed from the directory path on read.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pandera as pa_top
import pandera.pandas as pa

from .errors import SchemaValidationError
from .schemas import get_schema

__all__ = ["table_path", "read_table"]


def table_path(root: Path, name: str) -> Path:
    """Resolve the canonical flat-table Parquet path for *name* under *root*.

    Layout: ``<root>/tables/<name>.parquet`` (per
    ``DATA_ARCHITECTURE_v0.35.md`` §"File layout"). For run-partitioned
    tables the canonical location is the directory
    ``<root>/tables/<name>/``; use :func:`read_table` to read it.
    """
    return Path(root) / "tables" / f"{name}.parquet"


def _partitioned_dir(root: Path, name: str) -> Path:
    return Path(root) / "tables" / name


def _read_run_partitioned(directory: Path) -> pd.DataFrame:
    """Read a run-partitioned (hive-style) directory into a single DataFrame.

    The partition column (``run_id``) is reconstructed from the directory
    name via pyarrow's hive partitioning discovery. The column comes back
    as pandas ``category`` dtype; we coerce to ``object/str`` so it
    matches the schemas' ``Series[str]`` declarations.
    """
    import pyarrow as pa
    import pyarrow.dataset as pads

    ds = pads.dataset(str(directory), format="parquet", partitioning="hive")
    # A nullable string column that is all-None across the partition files
    # (e.g. analysis_runs.parent_run_id, which is always None until chained
    # runs land) is inferred by pyarrow as a `null`-typed field. Materializing
    # or unifying it against a partition that holds real strings raises
    # ArrowNotImplementedError ("Unsupported cast from string to null"). Coerce
    # any inferred `null` field to `string` so legacy partitions written before
    # the writer-side dtype fix still read back. Newer writes carry the proper
    # string dtype and are unaffected by this pass.
    if any(pa.types.is_null(field.type) for field in ds.schema):
        coerced = pa.schema(
            field.with_type(pa.string()) if pa.types.is_null(field.type) else field
            for field in ds.schema
        )
        ds = pads.dataset(
            str(directory), format="parquet", partitioning="hive", schema=coerced
        )
    df = ds.to_table().to_pandas()
    if "run_id" in df.columns and isinstance(df["run_id"].dtype, pd.CategoricalDtype):
        df["run_id"] = df["run_id"].astype(str)
    return df


def read_table(root: Path, name: str) -> pd.DataFrame:
    """Read the canonical table *name* under *root* and validate its schema.

    Resolution order:

    1. Flat file at ``<root>/tables/<name>.parquet`` — read with
       :func:`pandas.read_parquet`.
    2. Run-partitioned directory at ``<root>/tables/<name>/`` — read with
       :mod:`pyarrow.dataset` using hive partition discovery
       (``run_id=`` is reconstructed from the path).

    Phase-6 close-out audit Blocker 2: ``analysis_runs`` writes hit (2);
    previously the directory was unreadable as a logical table because
    the ``run_id`` column lived in both the file body and the partition
    path. :meth:`AnalysisRunHandle._write_partition` now drops the
    column from the file body, and this reader reconstructs it from
    the path.

    Parameters
    ----------
    root
        Dataset root directory. Tables live under ``root/tables/``.
    name
        Table name without extension (e.g. ``"animals"``,
        ``"analysis_runs"``).

    Returns
    -------
    pd.DataFrame
        The validated table.

    Raises
    ------
    FileNotFoundError
        If neither the flat file nor the partitioned directory exists.
    SchemaValidationError
        If the file exists but fails its registered pandera schema.
    """
    flat = table_path(root, name)
    partitioned = _partitioned_dir(root, name)

    if flat.is_file():
        df = pd.read_parquet(flat)
        location = flat
    elif partitioned.is_dir() and any(partitioned.glob("run_id=*/part-*.parquet")):
        df = _read_run_partitioned(partitioned)
        location = partitioned
    else:
        raise FileNotFoundError(
            f"Canonical table {name!r} not found at {flat} or "
            f"{partitioned}/run_id=*/part-*.parquet."
        )

    schema = get_schema(name)
    if schema is None:
        return df

    try:
        return schema.validate(df)
    except (pa.errors.SchemaError, pa_top.errors.SchemaErrors) as exc:
        raise SchemaValidationError(
            f"Table {name!r} at {location} failed schema validation:\n{exc}"
        ) from exc
