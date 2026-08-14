"""Embedding providers with an offline default and an OpenAI adapter."""

from .base import Embedder
from .local import HashingEmbedder
from .openai import OpenAIEmbedder

__all__ = ["Embedder", "HashingEmbedder", "OpenAIEmbedder"]
