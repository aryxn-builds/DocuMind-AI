"""Exercise the real spawn supervisor with a blocked OCR engine and a good PDF."""

import multiprocessing
import os
import threading
import time
from unittest.mock import Mock

import pymupdf
import pytest

from app import ingestion_worker as worker
from app.ai.adapters.pdf_adapter import PdfAdapter
from app.core.config import settings


def _synthetic_ocr_job(job):
    settings.embedding_provider = "bge"
    settings.local_ocr_enabled = True
    settings.local_ocr_tessdata_dir = job["tessdata"]

    def blocked(*args, **kwargs):
        job["inside_ocr"].set()
        # A native engine call may never return control to the parser.
        time.sleep(60)

    if job["block"]:
        pymupdf.Page.get_textpage_ocr = blocked
    with pymupdf.open() as source, pymupdf.open() as scan:
        page = source.new_page(width=270, height=360)
        page.insert_text((25, 55), "Synthetic recovery HARBOR 5921", fontsize=13)
        raster = page.get_pixmap(dpi=200)
        page = scan.new_page(width=270, height=360)
        page.insert_image(page.rect, pixmap=raster)
        result = PdfAdapter(
            "fixture", "fixture", "fixture.pdf", "application/pdf", "Fixture"
        ).parse(scan.tobytes())
    if result.processing_metadata["local_ocr_pages"] == [1] and any(
        "HARBOR 5921" in block.content for block in result.blocks
    ):
        job["published"].set()


def _noop_encoder():
    pass


def test_spawned_ocr_deadline_and_next_job_recovery(monkeypatch):
    tessdata = os.getenv("DOCUMIND_TEST_TESSDATA")
    if not tessdata:
        pytest.skip("Real Tesseract language data required")
    for name, value in {
        "embedding_provider": "bge",
        "ingestion_execution_mode": "dedicated_worker",
        "quota_enabled": True,
        "processing_timeout_seconds": 7,
        "ingestion_poll_seconds": 0.05,
        "concurrent_processing_limit": 1,
    }.items():
        monkeypatch.setattr(settings, name, value)

    ctx = multiprocessing.get_context("spawn")
    first = {
        "job_id": "blocked",
        "attempts": 1,
        "tessdata": tessdata,
        "block": True,
        "inside_ocr": ctx.Event(),
        "published": ctx.Event(),
    }
    second = dict(first, job_id="next", block=False, inside_ocr=ctx.Event(), published=ctx.Event())
    pending = iter([first, second])
    stop = threading.Event()
    failures = []
    recovered = []

    def claim():
        if second["published"].is_set():
            recovered.append(time.monotonic())
            stop.set()
            return None
        return next(pending, None)

    def record(job, code, retry):
        failures.append((job["job_id"], code, retry, time.monotonic()))

    monkeypatch.setattr(worker, "_verify_local_encoder", _noop_encoder)
    monkeypatch.setattr(worker, "execute_job", _synthetic_ocr_job)
    monkeypatch.setattr(worker, "_record_failure", record)
    monkeypatch.setattr(worker.QdrantService, "verify_ingestion", Mock())
    for method in ("advertise_worker", "claim_cleanup"):
        monkeypatch.setattr(worker.job_repository, method, lambda: None)
    monkeypatch.setattr(worker.job_repository, "claim", claim)

    # Bound a test that fails to make progress without depending on worker internals.
    with threading_timeout(stop, 28):
        worker.run_worker(stop)
    assert first["inside_ocr"].is_set()
    assert not first["published"].is_set()
    assert failures and [row[:3] for row in failures] == [("blocked", "timed_out", True)]
    assert second["published"].is_set() and recovered
    recovery_seconds = recovered[0] - failures[0][3]
    print(f"Spawned worker recovery after timeout: {recovery_seconds:.3f} s")


class threading_timeout:
    def __init__(self, stop, seconds):
        self.timer = threading.Timer(seconds, stop.set)

    def __enter__(self):
        self.timer.start()

    def __exit__(self, *_):
        self.timer.cancel()
