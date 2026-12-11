"""Preview-only synthetic probe for the Vercel Linux Python runtime."""

from hashlib import file_digest
from hmac import compare_digest
from http.server import BaseHTTPRequestHandler
import json
import logging
import os
from pathlib import Path
import platform
from threading import Lock
from time import monotonic, process_time, sleep
from traceback import extract_tb
from urllib.error import HTTPError
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
TESSDATA = ROOT / "tessdata"
ENGLISH_SHA256 = "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2"
PROBE_MAX_DURATION_SECONDS = 150
PROBE_LOCK = Lock()
ARTIFACT_BYTES = {"bge-small.onnx": 133_093_490, "tokenizer.json": 711_396}
encoder = None


def fetch_artifact(name: str) -> bytes:
    from app.ai.embedding_profile import BGE_ARTIFACTS, BGE_REVISION

    source, _ = BGE_ARTIFACTS[name]
    expected_size = ARTIFACT_BYTES[name]
    url = f"https://huggingface.co/BAAI/bge-small-en-v1.5/resolve/{BGE_REVISION}/{source}"
    with urlopen(url, timeout=60) as response:
        artifact = response.read(expected_size + 1)
    if len(artifact) != expected_size:
        raise ValueError("Pinned BGE artifact size does not match")
    return artifact


def synthetic_pdf() -> bytes:
    import pymupdf

    with pymupdf.open() as source, pymupdf.open() as result:
        original = source.new_page(width=612, height=792)
        original.insert_text((48, 80), "Synthetic archive record", fontsize=24)
        original.insert_text((48, 130), "The reference code is WILLOW 4827.", fontsize=20)
        original.insert_text((48, 170), "The warehouse holds twelve boxes.", fontsize=20)
        image = original.get_pixmap(dpi=200, alpha=False)
        native = result.new_page(width=612, height=792)
        native.insert_text((48, 80), "Native document introduction.", fontsize=18)
        scanned = result.new_page(width=792, height=612)
        scanned.insert_image(scanned.rect, pixmap=image, rotate=90)
        return result.tobytes(deflate=True)


def near_limit_pdf() -> bytes:
    import pymupdf

    with pymupdf.open() as result:
        for page_number in range(1, 11):
            with pymupdf.open() as source:
                original = source.new_page(width=1000, height=1000)
                original.insert_text((65, 115), f"Warehouse load test page {page_number}", fontsize=32)
                original.insert_text(
                    (65, 180), "The carrier received the package at the service desk.", fontsize=26
                )
                inverted = result.new_page(width=1000, height=1000)
                inverted.insert_image(inverted.rect, pixmap=original.get_pixmap(dpi=200), rotate=180)
        return result.tobytes(deflate=True)


def qualify(fixture: str) -> dict:
    global encoder

    import resource

    started = monotonic()
    cpu_started = process_time()
    import pymupdf

    from app.ai.adapters.pdf_adapter import PdfAdapter
    from app.ai.bge_embedding import BgeEmbeddingService
    from app.ai.chunker import Chunker
    from app.ai.embedding_profile import BGE
    from app.core.config import settings

    with (TESSDATA / "eng.traineddata").open("rb") as english:
        if file_digest(english, "sha256").hexdigest() != ENGLISH_SHA256:
            raise ValueError("English language artifact failed verification")
    settings.embedding_provider = "bge"
    settings.local_ocr_enabled = True
    settings.local_ocr_tessdata_dir = str(TESSDATA)
    pdf = near_limit_pdf() if fixture == "near-limit" else synthetic_pdf()
    ocr_started = monotonic()
    adapter = PdfAdapter("synthetic-doc", "synthetic-user", "fixture.pdf", "application/pdf", "Fixture")
    chunks = Chunker().chunk(adapter.parse(pdf))
    ocr_seconds = monotonic() - ocr_started
    if fixture == "near-limit":
        pages = sorted({chunk.page_number for chunk in chunks if "carrier received" in chunk.content})
        valid_pages = pages == list(range(1, 11))
        native_preserved = None
    else:
        pages = sorted({chunk.page_number for chunk in chunks if "WILLOW 4827" in chunk.content})
        native_preserved = any(
            chunk.page_number == 1 and "Native document introduction" in chunk.content for chunk in chunks
        )
        valid_pages = pages == [2] and native_preserved
    if not valid_pages:
        raise ValueError("Synthetic physical page assertion failed")

    cold_model = encoder is None
    candidate_encoder = BgeEmbeddingService(fetch_artifact) if cold_model else encoder
    embed_started = monotonic()
    indexed = candidate_encoder.embed(chunks)
    query = candidate_encoder.embed_query("What is the reference code?")
    if any(len(vector) != BGE.dimension for _, vector in indexed) or len(query) != BGE.dimension:
        raise ValueError("Unexpected embedding dimension")
    encoder = candidate_encoder
    return {
        "architecture": platform.machine(),
        "python": platform.python_version(),
        "pymupdf": pymupdf.__version__,
        "fixture": fixture,
        "cold_model": cold_model,
        "reference_pages": pages,
        "native_preserved": native_preserved,
        "embedding_profile": BGE.version,
        "embedding_dimensions": len(query),
        "ocr_seconds": round(ocr_seconds, 3),
        "embedding_seconds": round(monotonic() - embed_started, 3),
        "total_handler_seconds": round(monotonic() - started, 3),
        "process_cpu_seconds": round(process_time() - cpu_started, 3),
        "process_peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    }


class handler(BaseHTTPRequestHandler):
    def do_POST(self):
        secret = os.environ.get("OCR_PROBE_TOKEN", "")
        authorization = self.headers.get("Authorization", "").encode()
        if not secret or not compare_digest(authorization, f"Bearer {secret}".encode()):
            self._respond(401, {"status": "unauthorized"})
            return
        fixture = self.headers.get("X-Probe-Fixture", "mixed")
        if fixture not in ("mixed", "near-limit", "timeout"):
            self._respond(400, {"status": "invalid_fixture"})
            return
        if not PROBE_LOCK.acquire(blocking=False):
            self._respond(409, {"status": "busy"})
            return
        try:
            if fixture == "timeout":
                sleep(PROBE_MAX_DURATION_SECONDS + 10)
                self._respond(500, {"status": "platform_timeout_not_observed"})
                return
            self._respond(200, qualify(fixture))
        except HTTPError as error:
            self._respond(503, {"status": "artifact_fetch_failed", "upstream_status": error.code})
        except Exception as error:
            origin = extract_tb(error.__traceback__, limit=-1)[0]
            failure = {
                "status": "probe_failed",
                "error_type": type(error).__name__,
                "error_module": Path(origin.filename).name,
                "error_function": origin.name,
                "error_number": error.errno if isinstance(error, OSError) else None,
            }
            logging.getLogger(__name__).error("ocr_probe.failed error_type=%s", failure["error_type"])
            self._respond(500, failure)
        finally:
            PROBE_LOCK.release()

    def log_message(self, format, *args):
        pass

    def _respond(self, status: int, payload: dict):
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
