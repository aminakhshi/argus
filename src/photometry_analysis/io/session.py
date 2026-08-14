"""Load photometry .h5 files into PhotometrySession objects.

Supports two on-disk layouts:

- **Preprocessed** (``raw/`` + ``processed/``): output of
  :func:`photometry_analysis.io.preprocess_io.preprocess_session`.
  Baked-in processed signals are exposed through :attr:`PhotometrySession.signals`.
- **Extracted** (``signals/``): output of
  :func:`photometry_analysis.io.extract.extract_session`. No baked-in
  processing; use :meth:`PhotometrySession.get_signals` to compute a
  preprocessing variant on demand (cached per session).
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import h5py
import numpy as np
import pandas as pd

from photometry_analysis._deprecated import deprecated


class PhotometrySession:
    """Container for one photometry session.

    Can be constructed from either on-disk layout:

    - preprocessed (``raw/`` + ``processed/`` groups) — :attr:`signals`
      returns the baked-in processed DataFrame;
    - extracted (``signals/`` at top) — :attr:`signals` raises with
      a helpful error until a method is selected via :meth:`get_signals`.

    Attributes
    ----------
    raw : DataFrame
        Raw signal channels with a leading ``time_s`` column.
    events : DataFrame
        Trial-level event table.
    metadata : dict
        Session metadata (``animal_id``, ``session_date``, ``fs``, ...).
    preprocessing : dict
        Preprocessing parameters for baked-in processing.
        ``{"method": "none"}`` for extracted-only sessions.
    """

    def __init__(
        self,
        signals: Optional[pd.DataFrame] = None,
        raw: Optional[pd.DataFrame] = None,
        events: Optional[pd.DataFrame] = None,
        metadata: Optional[dict] = None,
        preprocessing: Optional[dict] = None,
    ) -> None:
        self._signals: Optional[pd.DataFrame] = signals
        self.raw: pd.DataFrame = raw if raw is not None else pd.DataFrame()
        self.events: pd.DataFrame = events if events is not None else pd.DataFrame()
        self.metadata: dict = dict(metadata) if metadata is not None else {}
        self.preprocessing: dict = (
            dict(preprocessing) if preprocessing is not None else {}
        )
        self._cache: dict[str, pd.DataFrame] = {}

    # ------------------------------------------------------------------
    # Signals access
    # ------------------------------------------------------------------

    @property
    def signals(self) -> pd.DataFrame:
        """Baked-in processed signals.

        Raises
        ------
        RuntimeError
            If the session was loaded from an extracted-only file. Use
            :meth:`get_signals` with an explicit method name instead.
        """
        if self._signals is None:
            method = self.preprocessing.get("method", "none")
            raise RuntimeError(
                "This session has no baked-in processed signals "
                f"(preprocessing method = {method!r}). Call "
                "session.get_signals(method='isosbestic_dff') — or any other "
                "method name — to compute preprocessing on demand from raw."
            )
        return self._signals

    @signals.setter
    def signals(self, value: Optional[pd.DataFrame]) -> None:
        self._signals = value

    def has_baked_signals(self) -> bool:
        """Return True if :attr:`signals` has a baked-in DataFrame."""
        return self._signals is not None

    def get_signals(self, method: Optional[str] = None) -> pd.DataFrame:
        """Return signals under a named preprocessing method.

        Parameters
        ----------
        method : str, optional
            - ``None`` (default): return the baked-in :attr:`signals`.
              Raises ``RuntimeError`` for extracted-only sessions.
            - ``"raw"``: return :attr:`raw`.
            - any method accepted by
              :func:`photometry_analysis.preprocessing.preprocess`:
              compute lazily from :attr:`raw` (+ control channel, if
              required by the method) and cache the result on the session.

        Returns
        -------
        DataFrame
            ``time_s`` column + one column per (non-control) signal channel.
            For the ``"raw"`` method and for the baked-in default, the
            channel set is whatever is stored in the file.
        """
        if method is None:
            return self.signals
        if method == "raw":
            return self.raw
        if method in self._cache:
            return self._cache[method]

        if self.raw is None or self.raw.empty:
            raise RuntimeError(
                "Session has no raw signals available to preprocess."
            )

        # Lazy import to avoid circular dependency at module import time.
        from photometry_analysis.preprocessing import preprocess

        time_s = self.raw["time_s"].values
        fs = float(self.metadata.get("fs", 0.0)) or None
        control = (
            self.raw["control"].values if "control" in self.raw.columns else None
        )

        out = {"time_s": time_s}
        for ch in self.raw.columns:
            if ch in ("time_s", "control"):
                continue
            out[ch] = preprocess(
                self.raw[ch].values,
                control=control,
                time=time_s,
                fs=fs,
                method=method,
            )
        df = pd.DataFrame(out)
        self._cache[method] = df
        return df

    def clear_signal_cache(self) -> None:
        """Drop any lazy-computed preprocessing variants."""
        self._cache.clear()

    def __repr__(self) -> str:  # pragma: no cover — debug aid only
        animal = self.metadata.get("animal_id", "?")
        date = self.metadata.get("session_date", "?")
        n_samples = len(self.raw) if self.raw is not None else 0
        n_trials = len(self.events) if self.events is not None else 0
        method = self.preprocessing.get("method", "none")
        baked = "yes" if self._signals is not None else "no"
        return (
            f"PhotometrySession({animal} / {date}, "
            f"{n_samples} samples, {n_trials} trials, "
            f"method={method}, baked_signals={baked})"
        )


@deprecated(
    name="photometry_analysis.io.load_session",
    replacement="argus SessionStoreReader / Dataset.snippets(...)",
)
def load_session(path: str | Path) -> PhotometrySession:
    """Load a photometry .h5 file into a :class:`PhotometrySession`.

    Auto-detects the on-disk layout:

    - If ``raw/`` + ``processed/`` groups are present (output of
      :func:`preprocess_session`), the processed group populates the
      baked-in :attr:`~PhotometrySession.signals`.
    - If only a top-level ``signals/`` group is present (output of
      :func:`extract_session`), the session is loaded as extracted-only:
      :attr:`raw` is populated, :attr:`signals` raises until a method
      is chosen via :meth:`~PhotometrySession.get_signals`.

    Parameters
    ----------
    path : str or Path
        Path to a .h5 file.

    Returns
    -------
    PhotometrySession

    Raises
    ------
    FileNotFoundError
        If *path* does not exist.
    KeyError
        If the file has neither layout.
    """
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Session file not found: {path}")

    with h5py.File(path, "r") as f:
        top_keys = set(f.keys())

        if "raw" in top_keys and "processed" in top_keys:
            # Preprocessed layout.
            raw_df = _read_signals_group(f["raw"], require_time=True)
            proc_df = _read_signals_group(
                f["processed"], time_s=raw_df["time_s"].values, require_time=False
            )
            signals_df: Optional[pd.DataFrame] = proc_df
            preprocessing = (
                dict(f["preprocessing"].attrs) if "preprocessing" in f else {}
            )
        elif "signals" in top_keys:
            # Extracted-only layout.
            raw_df = _read_signals_group(f["signals"], require_time=True)
            signals_df = None
            preprocessing = {"method": "none"}
        else:
            raise KeyError(
                f"{path}: expected either 'raw/'+'processed/' (preprocessed) "
                f"or 'signals/' (extracted) at top level. Found: {sorted(top_keys)}"
            )

        events_df = (
            _read_events(f["events"]) if "events" in f else pd.DataFrame()
        )
        metadata = dict(f.attrs)

    return PhotometrySession(
        signals=signals_df,
        raw=raw_df,
        events=events_df,
        metadata=metadata,
        preprocessing=preprocessing,
    )


@deprecated(
    name="photometry_analysis.io.load_experiment",
    replacement="ARGUS build_dataset(...) + Dataset.snippets(...)",
)
def load_experiment(
    session_dir: str | Path,
    pattern: str = "*.h5",
) -> list[PhotometrySession]:
    """Load all photometry sessions from a directory.

    Accepts both preprocessed and extracted .h5 files (mixed is OK).

    Parameters
    ----------
    session_dir : str or Path
        Directory containing .h5 files.
    pattern : str
        Glob pattern for matching files. Default ``"*.h5"``.

    Returns
    -------
    list of PhotometrySession
        Sessions sorted by ``(animal_id, session_date)``.
    """
    session_dir = Path(session_dir)
    paths = sorted(session_dir.glob(pattern))

    sessions = [load_session(p) for p in paths]
    sessions.sort(
        key=lambda s: (
            s.metadata.get("animal_id", ""),
            s.metadata.get("session_date", ""),
        )
    )
    return sessions


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _read_signals_group(
    grp: h5py.Group,
    time_s: Optional[np.ndarray] = None,
    require_time: bool = True,
) -> pd.DataFrame:
    """Read a signals-style HDF5 group into a DataFrame.

    If the group has its own ``time_s`` dataset it is used; otherwise
    the caller-provided *time_s* array is inserted as the first column.
    """
    data: dict = {}
    if "time_s" in grp:
        data["time_s"] = grp["time_s"][:]
    elif time_s is not None:
        data["time_s"] = time_s
    elif require_time:
        raise KeyError("Group is missing 'time_s' dataset.")

    for name in grp:
        if name == "time_s":
            continue
        data[name] = grp[name][:]

    return pd.DataFrame(data)


def _read_events(events_grp: h5py.Group) -> pd.DataFrame:
    """Read the events group into a DataFrame, decoding string columns."""
    data = {}
    for name in events_grp:
        ds = events_grp[name]
        vals = ds[:]

        # h5py returns bytes for string datasets — decode to str
        if vals.dtype.kind in ("O", "S") or (
            hasattr(vals.dtype, "char") and vals.dtype.char == "O"
        ):
            vals = np.array(
                [v.decode("utf-8") if isinstance(v, bytes) else str(v)
                 for v in vals],
                dtype=object,
            )

        data[name] = vals

    return pd.DataFrame(data)
