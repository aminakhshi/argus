"""Source loading and structure-aware document chunking."""

from .chunking import RecursiveChunker
from .loaders import DocumentLoader, UnsupportedDocumentError
from .pipeline import IngestionPipeline, IngestionReport

__all__ = [
    "DocumentLoader",
    "IngestionPipeline",
    "IngestionReport",
    "RecursiveChunker",
    "UnsupportedDocumentError",
]
