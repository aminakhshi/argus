"""I/O module: data loading, alignment, extraction, and preprocessing I/O.

Public API
----------
extract_session, extract_all
    Step 1: source files (.doric + behavioral CSV) -> extracted .h5
preprocess_session, preprocess_all
    Step 2: extracted .h5 -> preprocessed .h5
load_session, load_experiment
    Load preprocessed .h5 -> PhotometrySession for analysis
PhotometrySession
    Dataclass returned by load_session / load_experiment
"""

from photometry_analysis.io.extract import extract_all, extract_session
from photometry_analysis.io.preprocess_io import preprocess_all, preprocess_session
from photometry_analysis.io.session import (
    PhotometrySession,
    load_experiment,
    load_session,
)

__all__ = [
    "extract_session",
    "extract_all",
    "preprocess_session",
    "preprocess_all",
    "load_session",
    "load_experiment",
    "PhotometrySession",
]
