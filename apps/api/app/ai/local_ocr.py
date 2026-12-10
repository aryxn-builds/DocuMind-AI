"""Bounded CPU-only OCR for textless PDF pages, using PyMuPDF's Tesseract integration."""
from __future__ import annotations

import math
import time
from pathlib import Path

from app.core.config import settings


class OcrConfigurationError(ImportError):
    """The worker cannot initialize its locally installed English OCR data."""


class OcrBudget:
    def __init__(self):
        self.pages = 0
        self.started = None

    def before_page(self, page):
        if self.started is None:
            self.started = time.monotonic()
        if self.pages >= settings.local_ocr_max_pages:
            raise ValueError("PDF exceeds local OCR page budget.")
        self.check_time()
        scale = settings.local_ocr_dpi / 72
        width = math.ceil(page.rect.width * scale) + 2
        height = math.ceil(page.rect.height * scale) + 2
        if width <= 2 or height <= 2 or width * height > settings.local_ocr_max_pixels:
            raise ValueError("PDF page exceeds local OCR pixel budget.")
        self.pages += 1

    def check_time(self):
        if self.started is not None and time.monotonic() - self.started > settings.local_ocr_budget_seconds:
            raise ValueError("PDF exceeds local OCR time budget.")


def extract_scanned_page(page, budget: OcrBudget) -> list[str]:
    """Return bounded text blocks without writing files or making network calls."""
    budget.before_page(page)
    directory = Path(settings.local_ocr_tessdata_dir)
    try:
        available = directory.is_absolute() and (directory / "eng.traineddata").is_file()
    except OSError:
        available = False
    if not available:
        raise OcrConfigurationError("Local OCR language data unavailable.")
    # Full-page OCR intentionally avoids trying to OCR individual image regions.
    # Native Tesseract runs inside the supervised worker child process.
    try:
        textpage = page.get_textpage_ocr(
            language="eng", dpi=settings.local_ocr_dpi, full=True, tessdata=str(directory)
        )
    except Exception as exc:
        if "tesseract language init" in str(exc).lower():
            raise OcrConfigurationError("Local OCR language data could not be loaded.") from None
        raise
    text = page.get_text("text", textpage=textpage, sort=True)
    budget.check_time()
    if not any(c.isalnum() for c in text):
        raise ValueError("No readable text found by local OCR.")
    if len(text) > 100_000:
        raise ValueError("OCR text exceeds the page output limit.")
    # Preserve word order and avoid a single oversized parser block.
    # Page-level citations remain accurate; pixel-level OCR highlights are not claimed.
    parts = []
    current = ""
    for word in text.split():
        if len(word) > 600:
            raise ValueError("OCR token exceeds the output limit.")
        if current and len(current) + len(word) + 1 > 600:
            parts.append(current)
            current = ""
        current = (current + " " + word).strip()
    if current:
        parts.append(current)
    return parts
