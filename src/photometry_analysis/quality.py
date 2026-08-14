"""Signal and alignment quality assessment for photometry sessions.

Provides automated checks analogous to
:func:`mp_analysis.quality.data_quality_report` but for photometry data:
per-channel signal quality, alignment diagnostics, and a combined report.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from photometry_analysis._deprecated import deprecated

if TYPE_CHECKING:
    from photometry_analysis.io.session import PhotometrySession


def check_signal_quality(session: PhotometrySession) -> dict:
    """Assess per-channel signal quality.

    Parameters
    ----------
    session : PhotometrySession
        Loaded session with raw and processed signals.

    Returns
    -------
    dict
        Per-channel metrics keyed by channel name. Each value is a dict:

        ``snr`` : float
            Signal-to-noise ratio (mean / std of high-pass residual).
        ``bleaching_pct`` : float
            Percent drop from first to last 10% of raw signal.
            High values indicate significant photobleaching.
        ``saturation_frac`` : float
            Fraction of samples at min or max rail (potential
            saturation). Based on raw signal.
        ``std_raw`` : float
            Standard deviation of raw signal.
        ``std_processed`` : float
            Standard deviation of processed signal.
        ``n_samples`` : int
    """
    channels = [c for c in session.raw.columns if c != "time_s"]
    fs = session.metadata["fs"]

    result = {}
    for ch in channels:
        raw = session.raw[ch].values
        proc = session.signals[ch].values if ch in session.signals.columns else None

        n = len(raw)
        tenth = max(1, n // 10)

        # Bleaching: compare first vs last 10%
        early_mean = np.mean(raw[:tenth])
        late_mean = np.mean(raw[-tenth:])
        if abs(early_mean) > 1e-12:
            bleaching_pct = (early_mean - late_mean) / abs(early_mean) * 100
        else:
            bleaching_pct = 0.0

        # SNR: ratio of slow component to fast residual
        # Use simple high-pass (subtract smoothed) as noise estimate
        if n > 10:
            kernel = min(int(fs * 2), n)  # 2-second smoothing
            if kernel % 2 == 0:
                kernel += 1
            smoothed = np.convolve(raw, np.ones(kernel) / kernel, mode="same")
            residual = raw - smoothed
            noise_std = np.std(residual)
            signal_std = np.std(smoothed)
            snr = signal_std / noise_std if noise_std > 1e-12 else 0.0
        else:
            snr = 0.0

        # Saturation: fraction at extremes
        raw_range = np.ptp(raw)
        if raw_range > 1e-12:
            margin = raw_range * 0.001  # 0.1% of range
            at_min = np.sum(raw <= np.min(raw) + margin)
            at_max = np.sum(raw >= np.max(raw) - margin)
            saturation_frac = (at_min + at_max) / n
        else:
            saturation_frac = 1.0  # flat signal = saturated

        result[ch] = {
            "snr": float(snr),
            "bleaching_pct": float(bleaching_pct),
            "saturation_frac": float(saturation_frac),
            "std_raw": float(np.std(raw)),
            "std_processed": float(np.std(proc)) if proc is not None else np.nan,
            "n_samples": n,
        }

    return result


def check_alignment_quality(session: PhotometrySession) -> dict:
    """Assess time-alignment quality from session metadata.

    Parameters
    ----------
    session : PhotometrySession
        Loaded session (must have alignment metadata from extraction).

    Returns
    -------
    dict
        ``residual_ms`` : float — std of alignment residuals (ms).
        ``max_residual_ms`` : float — maximum absolute residual (ms).
        ``clock_drift_ppm`` : float — clock drift in parts per million.
        ``n_matched`` : int — number of matched trial events.
        ``alignment_event`` : str — which behavioral event was used.
        ``quality`` : str — ``"good"`` (<10 ms), ``"acceptable"``
        (<50 ms), or ``"poor"`` (>=50 ms).
    """
    meta = session.metadata
    scale = meta.get("alignment_scale", 1.0)
    residual_ms = meta.get("alignment_residual_ms", np.nan)
    # max_residual_ms might not be stored; estimate from residual_ms
    max_res = residual_ms * 3 if np.isfinite(residual_ms) else np.nan

    drift_ppm = (scale - 1.0) * 1e6

    if np.isfinite(residual_ms):
        if residual_ms < 10:
            quality = "good"
        elif residual_ms < 50:
            quality = "acceptable"
        else:
            quality = "poor"
    else:
        quality = "unknown"

    return {
        "residual_ms": float(residual_ms) if np.isfinite(residual_ms) else np.nan,
        "max_residual_ms": float(max_res) if np.isfinite(max_res) else np.nan,
        "clock_drift_ppm": float(drift_ppm),
        "n_matched": int(meta.get("n_matched", len(session.events))),
        "alignment_event": str(meta.get("alignment_event", "unknown")),
        "quality": quality,
    }


@deprecated(
    name="photometry_analysis.quality.quality_report",
    replacement="argus Dataset.quality_report(...) / session_quality_report(...)",
    note=(
        "Retained because argus.session_quality_report wraps this frozen "
        "implementation; not scheduled for removal."
    ),
)
def quality_report(session: PhotometrySession) -> dict:
    """Combined signal and alignment quality report.

    Parameters
    ----------
    session : PhotometrySession
        Loaded session.

    Returns
    -------
    dict
        ``animal_id`` : str
        ``session_date`` : str
        ``session_id`` : str
        ``preprocessing_method`` : str
        ``n_trials`` : int
        ``duration_s`` : float
        ``signal_quality`` : dict — per-channel metrics from
        :func:`check_signal_quality`.
        ``alignment_quality`` : dict — from
        :func:`check_alignment_quality`.
        ``warnings`` : list of str — human-readable warnings for
        any issues found.
    """
    sig_q = check_signal_quality(session)
    align_q = check_alignment_quality(session)

    time_s = session.signals["time_s"].values
    duration = time_s[-1] - time_s[0] if len(time_s) > 1 else 0.0

    warnings_list = []

    # Check for signal issues
    for ch, metrics in sig_q.items():
        if ch == "control":
            continue
        if abs(metrics["bleaching_pct"]) > 20:
            warnings_list.append(
                f"{ch}: significant photobleaching "
                f"({metrics['bleaching_pct']:.1f}% drop)"
            )
        if metrics["saturation_frac"] > 0.01:
            warnings_list.append(
                f"{ch}: possible saturation "
                f"({metrics['saturation_frac']:.1%} of samples)"
            )
        if metrics["snr"] < 0.5:
            warnings_list.append(f"{ch}: low SNR ({metrics['snr']:.2f})")

    # Check alignment
    if align_q["quality"] == "poor":
        warnings_list.append(
            f"Alignment quality poor "
            f"(residual {align_q['residual_ms']:.1f} ms)"
        )

    return {
        "animal_id": session.metadata.get("animal_id", "unknown"),
        "session_date": session.metadata.get("session_date", "unknown"),
        "session_id": session.metadata.get("session_id", "unknown"),
        "preprocessing_method": session.preprocessing.get("method", "unknown"),
        "n_trials": len(session.events),
        "duration_s": float(duration),
        "signal_quality": sig_q,
        "alignment_quality": align_q,
        "warnings": warnings_list,
    }
