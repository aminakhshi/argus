"""Catalog → canonical-tables compilers.

Phase 2: ``metadata.py`` compiles a catalog YAML to Parquet tables
(groups, animals, tasks, sessions, interventions, session_subjects).
Phase 2 also adds ``raw_files.py`` (content-hashed raw-file registry).
Phase 3 adds ``annotations.py`` (intervals/events/relations).
Phase 8 adds ``clock_alignment.py`` (clock_sources + session_alignment +
clock_transforms), ``streams.py`` (streams registry), ``photometry.py``
(session-store writer), and ``conditioning.py`` (derived dF/F streams,
ADR-036).
"""

from argus.ingest.clock_alignment import ingest_clock_alignment
from argus.ingest.conditioning import condition_photometry
from argus.ingest.metadata import ingest_catalog
from argus.ingest.photometry import ingest_photometry
from argus.ingest.pipeline import build_dataset, discover_catalogs
from argus.ingest.raw_files import ingest_raw_files
from argus.ingest.streams import ingest_streams

__all__ = [
    "build_dataset",
    "condition_photometry",
    "discover_catalogs",
    "ingest_catalog",
    "ingest_clock_alignment",
    "ingest_photometry",
    "ingest_raw_files",
    "ingest_streams",
]
