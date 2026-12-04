from io import BytesIO
from uuid import uuid4
from unittest.mock import AsyncMock, Mock

import pymupdf
import pytest
from docx import Document
from qdrant_client import QdrantClient, models

from app.ai.processing_orchestrator import InvalidDocument, ProcessingOrchestrator


def pdf_file():
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_textbox(pymupdf.Rect(36, 36, 560, 720), "Page one: " + "Synthetic evidence for extraction. " * 10)
        page = document.new_page()
        page.insert_textbox(pymupdf.Rect(36, 36, 560, 720), "Page two: " + "Synthetic evidence confirms the label willow. " * 10)
        return document.tobytes()


def docx_file():
    document = Document()
    document.add_heading("Synthetic heading", 1)
    document.add_paragraph("Synthetic evidence confirms the label willow. " * 8)
    output = BytesIO()
    document.save(output)
    return output.getvalue()


@pytest.fixture
def pipeline(monkeypatch):
    from app.ai import processing_orchestrator as module
    worker = ProcessingOrchestrator()
    client = QdrantClient(":memory:")
    client.create_collection("document_chunks", vectors_config=models.VectorParams(size=768, distance=models.Distance.COSINE))
    worker.qdrant_service.client = client
    worker.qdrant_service._initialized = True
    worker.vision_service.enrich = Mock(side_effect=lambda document: document)
    worker.summarization_service.summarize_document = AsyncMock(return_value=[])
    worker.embedding_service.embed = Mock(side_effect=lambda chunks, **_: [
        (chunk, [1.0] + [0.0] * 767) for chunk in chunks
    ])
    done = Mock(return_value=True)
    stage = Mock(return_value=True)
    monkeypatch.setattr(module.job_repository, "finish", done)
    monkeypatch.setattr(module.job_repository, "progress", stage)
    try:
        yield worker, client, done, stage, module.storage_service
    finally:
        client.close()


def run_fixture(data, mime, extension, pipeline, monkeypatch):
    worker, _, _, _, storage = pipeline
    owner, doc, attempt = (str(uuid4()) for _ in range(3))
    key = f"{owner}/{doc}/synthetic.{extension}"
    obj = {"id": "synthetic", "metadata": {"size": len(data), "mimetype": mime, "eTag": "test"}}
    version = storage.object_version(obj)
    download = Mock(return_value=data)
    monkeypatch.setattr(storage, "get_uploaded_object", Mock(return_value=obj))
    monkeypatch.setattr(storage, "download_document", download)
    job = {"job_id": str(uuid4()), "attempt_id": attempt, "document_id": doc, "user_id": owner,
           "file_type": mime, "file_path": key, "file_size_bytes": len(data), "title": "Synthetic",
           "object_version": version}
    worker.run(job)
    download.assert_called_once_with(key, user_id=owner, document_id=doc)
    return job


@pytest.mark.parametrize(("make_file", "mime", "extension", "pages"), [
    (pdf_file, "application/pdf", "pdf", 2),
    (docx_file, "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "docx", 1),
])
def test_actual_parser_and_qdrant_index_publish_one_generation(pipeline, monkeypatch, make_file, mime, extension, pages):
    _, client, done, stage, _ = pipeline
    job = run_fixture(make_file(), mime, extension, pipeline, monkeypatch)
    record = done.call_args.kwargs
    assert record["pages"] == pages
    assert any(len(chunk["content_preview"]) > 200 for chunk in record["chunks"])
    if pages == 2:
        assert {row["page_number"] for row in record["chunks"]} == {1, 2}
    points, _ = client.scroll("document_chunks", with_payload=True)
    assert {point.id for point in points} == {row["id"] for row in record["chunks"]}
    assert {point.payload["ingestion_generation"] for point in points} == {job["attempt_id"]}
    assert {point.payload["user_id"] for point in points} == {job["user_id"]}
    assert stage.call_args.args[1] == "persisting"


def test_corrupt_file_never_publishes(pipeline, monkeypatch):
    _, client, done, _, _ = pipeline
    with pytest.raises(InvalidDocument):
        run_fixture(b"invalid PDF fixture", "application/pdf", "pdf", pipeline, monkeypatch)
    done.assert_not_called()
    assert client.count("document_chunks", exact=True).count == 0
