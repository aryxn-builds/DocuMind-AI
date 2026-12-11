"""Bounded English OCR using the Tesseract engine bundled with PyMuPDF."""

from __future__ import annotations

import gzip
import math
import re
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from PIL import Image

from app.core.config import settings

ROTATIONS = (0, 90, 180, 270)
MAX_OUTPUT = 100_000
# Closed-class words generalize across subjects. Names, codes and digits can
# accompany evidence, but they do not establish that OCR read English.
_FUNCTION_WORDS = frozenset(
    """
a an and are as at be been being by can could did do does for from had has have
he her here him his how i if in is it its may me might must my no nor not of on
one or our ours out over per she should so some than that the their them then
there these they this those through to under up us upon was we were what when
where which who will with would you your after before between during until
""".split()
)
_WORD = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)?")
_TRANSPOSE = {
    90: Image.Transpose.ROTATE_90,
    180: Image.Transpose.ROTATE_180,
    270: Image.Transpose.ROTATE_270,
}


class OcrConfigurationError(ImportError):
    """The worker cannot initialize its locally installed English OCR data."""


class OcrBudget:
    def __init__(self, checkpoint: Callable[[], None] | None = None):
        self.checkpoint = checkpoint
        self.pages = 0
        self.attempts = 0
        self.recognition_pixels = 0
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

    def before_attempt(self, pixels):
        self.check_time()
        if pixels > settings.local_ocr_max_pixels:
            raise ValueError("PDF page exceeds local OCR pixel budget.")
        if self.attempts >= self.pages * len(ROTATIONS):
            raise ValueError("PDF exceeds local OCR orientation budget.")
        self.attempts += 1
        self.recognition_pixels += pixels

    def check_time(self):
        if self.checkpoint is not None:
            self.checkpoint()
        if self.started is not None:
            if time.monotonic() - self.started > settings.local_ocr_budget_seconds:
                raise ValueError("PDF exceeds local OCR time budget.")


@dataclass(frozen=True)
class RecognitionQuality:
    anchors: int
    distinct_words: int
    dictionary_ratio: float
    readable_ratio: float

    @property
    def acceptable(self) -> bool:
        return (
            self.distinct_words >= 3
            and self.dictionary_ratio >= 0.54
            and self.readable_ratio >= 0.75
        )

    @property
    def strong(self) -> bool:
        return self.acceptable and self.distinct_words >= 7 and self.dictionary_ratio >= 0.79

    @property
    def score(self) -> float:
        # Diversity and token proportions matter more than extra characters.
        return (
            min(self.distinct_words, 12) / 24
            + min(self.anchors, 12) / 32
            + self.dictionary_ratio
            + self.readable_ratio
        )


@cache
def _english_words() -> frozenset[str]:
    source = Path(__file__).with_name("ocr_data") / "english_words.txt.gz"
    try:
        with gzip.open(source, "rt", encoding="ascii") as words:
            return frozenset(word.strip() for word in words)
    except (OSError, EOFError, UnicodeError):
        raise OcrConfigurationError("Local OCR English word list unavailable.") from None


def recognition_quality(text: str) -> RecognitionQuality:
    folded = unicodedata.normalize("NFKD", text.casefold()).replace("’", "'")
    words = _WORD.findall("".join(char for char in folded if not unicodedata.combining(char)))
    anchors = [word for word in words if word in _FUNCTION_WORDS]
    dictionary = _english_words()
    known = [word for word in words if word in dictionary or word in _FUNCTION_WORDS]
    # Penalize symbol floods, broken tokens and excessive fragments while
    # keeping common punctuation, Unicode letters and numeric fields.
    visible = [char for char in text if not char.isspace()]
    readable = sum(char.isalnum() or char in ".,:;!?'-’/()&%$+" for char in visible)
    return RecognitionQuality(
        len(anchors),
        len(set(known)),
        len(known) / max(len(words), 1),
        readable / max(len(visible), 1),
    )


def needs_ocr(page, spans: list[dict]) -> bool:
    """Use the native layer unless a dominant image makes it suspect."""
    import pymupdf

    if not spans:
        return True
    viewport = page.rect
    largest = max(
        (
            (pymupdf.Rect(image["bbox"]) * page.rotation_matrix & viewport).get_area()
            for image in page.get_image_info()
        ),
        default=0,
    )
    if largest < 0.65 * viewport.get_area():
        return False
    text = " ".join(span["text"].strip() for span in spans)
    # Visible text away from page edges can be a legitimate short title over
    # a background. Invisible text is trusted only when it is coherent.
    trace = page.get_texttrace()
    visible = [span for span in trace if span["type"] != 3 and span["opacity"] > 0]
    healthy_chars = sum(char.isalnum() for char in text) / max(len(text.replace(" ", "")), 1)
    visible_chars = sum(len(span["chars"]) for span in visible)
    if visible_chars < len(text) / 2 or healthy_chars < 0.55:
        return not recognition_quality(text).strong

    sparse = len(text) <= 64 and len(text.split()) <= 10
    band = viewport.height * 0.18
    margin_only = all(
        (box := pymupdf.Rect(span["bbox"]) * page.rotation_matrix).y1 <= viewport.y0 + band
        or box.y0 >= viewport.y1 - band
        for span in visible
    )
    return sparse and margin_only


@dataclass(frozen=True)
class OcrPage:
    parts: list[str]
    rotation: int
    attempts: int


def _recognize(pixmap, directory: Path) -> str:
    import pymupdf

    try:
        data = pixmap.pdfocr_tobytes(language="eng", tessdata=str(directory))
    except Exception as exc:
        if "tesseract language init" in str(exc).lower():
            raise OcrConfigurationError("Local OCR language data could not be loaded.") from None
        raise
    with pymupdf.open(stream=data, filetype="pdf") as recognized:
        return recognized[0].get_text("text", sort=True)


def extract_scanned_page(page, budget: OcrBudget) -> OcrPage:
    """Recognize one physical page without writing files or altering the PDF."""
    import pymupdf

    budget.before_page(page)
    directory = Path(settings.local_ocr_tessdata_dir)
    try:
        available = directory.is_absolute() and (directory / "eng.traineddata").is_file()
    except OSError:
        available = False
    if not available:
        raise OcrConfigurationError("Local OCR language data unavailable.")

    dpi = settings.local_ocr_dpi
    raster = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB, alpha=False, annots=False)
    pixels = raster.width * raster.height
    image = None
    candidates = []
    attempts_before = budget.attempts
    for rotation in ROTATIONS:
        budget.before_attempt(pixels)
        candidate = raster
        if rotation:
            if image is None:
                image = Image.frombytes("RGB", (raster.width, raster.height), raster.samples)
            with image.transpose(_TRANSPOSE[rotation]) as rotated:
                candidate = pymupdf.Pixmap(pymupdf.csRGB, *rotated.size, rotated.tobytes(), False)
                candidate.set_dpi(dpi, dpi)
        text = _recognize(candidate, directory)
        del candidate
        budget.check_time()
        if len(text) > MAX_OUTPUT or any(len(word) > 600 for word in text.split()):
            continue
        quality = recognition_quality(text)
        if quality.acceptable:
            candidates.append((quality.score, rotation, text))
        # Skip extra OCR on ordinary pages supported by multiple English
        # anchors. We compare all candidates when the first read is uncertain.
        if not rotation and quality.strong:
            break

    if not candidates:
        raise ValueError("Local OCR did not produce readable English text.")
    _, rotation, text = max(candidates, key=lambda row: row[0])
    parts = []
    current = ""
    for word in text.split():
        if current and len(current) + len(word) + 1 > 600:
            parts.append(current)
            current = ""
        current = f"{current} {word}".strip()
    if current:
        parts.append(current)
    budget.check_time()
    return OcrPage(parts, rotation, budget.attempts - attempts_before)
