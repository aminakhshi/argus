from __future__ import annotations

import csv
import io
import json
import mimetypes
from collections.abc import Iterable
from html.parser import HTMLParser
from pathlib import Path

from argus.knowledge import Document


class UnsupportedDocumentError(ValueError):
    pass


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        value = data.strip()
        if value:
            self.parts.append(value)


class DocumentLoader:
    """Load common knowledge-base formats without coupling ingestion to a vendor."""

    supported_suffixes = {".csv", ".html", ".htm", ".json", ".md", ".pdf", ".txt"}

    def load(self, path: str | Path) -> Document:
        source = Path(path).expanduser().resolve()
        if not source.is_file():
            raise FileNotFoundError(source)
        suffix = source.suffix.lower()
        if suffix not in self.supported_suffixes:
            raise UnsupportedDocumentError(f"unsupported document type: {suffix or '<none>'}")

        if suffix == ".pdf":
            content = self._read_pdf(source)
        elif suffix in {".html", ".htm"}:
            parser = _TextExtractor()
            parser.feed(source.read_text(encoding="utf-8", errors="replace"))
            content = "\n\n".join(parser.parts)
        elif suffix == ".json":
            payload = json.loads(source.read_text(encoding="utf-8"))
            content = json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True)
        elif suffix == ".csv":
            content = self._read_csv(source)
        else:
            content = source.read_text(encoding="utf-8", errors="replace")

        media_type = mimetypes.guess_type(source.name)[0] or "text/plain"
        return Document.create(
            source=str(source),
            content=content,
            title=source.stem.replace("_", " ").replace("-", " ").strip(),
            media_type=media_type,
            metadata={"filename": source.name, "suffix": suffix},
        )

    def load_many(self, root: str | Path, *, recursive: bool = True) -> Iterable[Document]:
        base = Path(root).expanduser().resolve()
        if base.is_file():
            yield self.load(base)
            return
        if not base.is_dir():
            raise FileNotFoundError(base)
        iterator = base.rglob("*") if recursive else base.glob("*")
        for path in sorted(iterator):
            # Do not let a corpus directory smuggle reads outside its boundary
            # through a symlink. A directly supplied symlink is resolved before
            # the API's source-root check.
            if path.is_symlink():
                continue
            if path.is_file() and path.suffix.lower() in self.supported_suffixes:
                yield self.load(path)

    @staticmethod
    def _read_csv(path: Path) -> str:
        rows = csv.reader(io.StringIO(path.read_text(encoding="utf-8-sig")))
        rendered: list[str] = []
        for row in rows:
            rendered.append(" | ".join(cell.strip() for cell in row))
        return "\n".join(rendered)

    @staticmethod
    def _read_pdf(path: Path) -> str:
        try:
            from pypdf import PdfReader
        except ImportError as exc:
            raise RuntimeError("PDF ingestion requires `pip install argus[rag]`") from exc
        pages = []
        for number, page in enumerate(PdfReader(str(path)).pages, start=1):
            text = page.extract_text() or ""
            pages.append(f"[Page {number}]\n{text.strip()}")
        return "\n\n".join(pages)
