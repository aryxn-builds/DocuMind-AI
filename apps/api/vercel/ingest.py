"""Vercel entry point. The request carries only a wake-up signal."""

from hmac import compare_digest, digest
from http.server import BaseHTTPRequestHandler
from functools import cache
import json
import logging
import os
from pathlib import Path
from time import time


def authorized(secret: str, timestamp: str, signature: str) -> bool:
    if len(secret) < 32 or len(timestamp) != 10 or not timestamp.isascii() or not timestamp.isdecimal():
        return False
    if not -10 <= time() - int(timestamp) <= 120:
        return False
    expected = digest(secret.encode(), f"{timestamp}:documind-ingestion".encode(), "sha256").hex()
    return compare_digest(expected.encode(), signature.encode())


@cache
def configure_logging() -> None:
    allowed = {__name__, "app.serverless_ingestion", "app.ingestion_worker", "app.ai.processing_orchestrator"}
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    for handler in logging.getLogger().handlers:
        handler.addFilter(lambda record: record.name in allowed)


class handler(BaseHTTPRequestHandler):
    def do_POST(self):
        secret = os.environ.get("INGESTION_SERVERLESS_TOKEN", "")
        if not authorized(secret, self.headers.get("X-DocuMind-Timestamp", ""), self.headers.get("X-DocuMind-Signature", "")):
            self._reply(401, "unauthorized")
            return

        from app.core.config import settings
        from app.serverless_ingestion import run_one

        configure_logging()
        settings.local_ocr_tessdata_dir = str(Path(__file__).resolve().parents[1] / "tessdata")
        try:
            self._reply(200, run_one())
        except Exception as error:
            logging.getLogger(__name__).warning("ingestion.serverless_unavailable error_type=%s", type(error).__name__)
            self._reply(503, "unavailable")

    def _reply(self, status: int, result: str) -> None:
        data = json.dumps({"status": result}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format, *args):
        pass
