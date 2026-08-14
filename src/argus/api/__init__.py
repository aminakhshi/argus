"""HTTP application factory. FastAPI remains an optional dependency."""

from .app import create_app

__all__ = ["create_app"]
