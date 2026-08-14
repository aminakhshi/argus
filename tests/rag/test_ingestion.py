from __future__ import annotations

import json

import pytest

from argus.ingestion import DocumentLoader, RecursiveChunker, UnsupportedDocumentError
from argus.knowledge import Document


def test_document_id_is_stable_for_a_source():
    first = Document.create(source="paper.md", content="first version")
    second = Document.create(source="paper.md", content="second version")
    assert first.id == second.id
    assert first.content_hash != second.content_hash


def test_chunker_preserves_heading_and_overlap():
    text = "# Retrieval\n" + " ".join(f"term{i}" for i in range(90))
    chunks = RecursiveChunker(chunk_size=40, overlap=10).split(
        Document.create(source="guide.md", content=text)
    )
    assert len(chunks) == 3
    assert {chunk.section for chunk in chunks} == {"Retrieval"}
    assert chunks[0].text.split()[-10:] == chunks[1].text.split()[:10]
    assert [chunk.ordinal for chunk in chunks] == [0, 1, 2]


def test_load_markdown_json_csv_and_html(tmp_path):
    (tmp_path / "note.md").write_text("# Note\nUseful text.")
    (tmp_path / "data.json").write_text(json.dumps({"answer": 42}))
    (tmp_path / "rows.csv").write_text("name,value\nalpha,1\n")
    (tmp_path / "page.html").write_text("<h1>Title</h1><p>Body</p>")
    documents = list(DocumentLoader().load_many(tmp_path))
    assert len(documents) == 4
    combined = "\n".join(document.content for document in documents)
    assert '"answer": 42' in combined
    assert "name | value" in combined
    assert "Title\n\nBody" in combined


def test_loader_rejects_unknown_type(tmp_path):
    path = tmp_path / "archive.bin"
    path.write_bytes(b"data")
    with pytest.raises(UnsupportedDocumentError):
        DocumentLoader().load(path)


def test_directory_ingestion_does_not_follow_symlinks(tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    outside = tmp_path / "private.md"
    outside.write_text("must not be loaded")
    (corpus / "linked.md").symlink_to(outside)
    assert list(DocumentLoader().load_many(corpus)) == []
