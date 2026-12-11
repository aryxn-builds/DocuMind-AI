import os
from unittest.mock import Mock

import pymupdf
import pytest

from app.ai.adapters.pdf_adapter import PdfAdapter
from app.ai.chunker import Chunker
from app.ai.local_ocr import (
    OcrBudget,
    OcrConfigurationError,
    extract_scanned_page,
    recognition_quality,
)
from app.core.config import settings


def fixture_pdf(scanned=True, mixed=False, rotation=0, overlay=None):
    with pymupdf.open() as source:
        page = source.new_page(width=612, height=792)
        page.insert_text((48, 80), "Synthetic archive record", fontsize=24)
        page.insert_text((48, 130), "The reference code is WILLOW 4827.", fontsize=20)
        page.insert_text((48, 170), "The warehouse holds twelve boxes.", fontsize=20)
        if not scanned:
            return source.tobytes()
        image = page.get_pixmap(dpi=200, alpha=False)
        with pymupdf.open() as result:
            if mixed:
                native = result.new_page(width=612, height=792)
                native.insert_text((48, 80), "Native document introduction.", fontsize=18)
            size = (792, 612) if rotation in (90, 270) else (612, 792)
            scan = result.new_page(width=size[0], height=size[1])
            scan.insert_image(scan.rect, pixmap=image, rotate=rotation)
            if overlay == "footer":
                scan.insert_text((50, 752), "Page 1", fontsize=10)
            if overlay == "header":
                scan.insert_text((50, 22), "Archive", fontsize=10)
            if overlay == "hidden":
                scan.insert_text(
                    (40, 500), "qzxwr ghlwk ztcrv fbdhs xykrp " * 3, fontsize=8, render_mode=3
                )
            return result.tobytes(deflate=True)


def adapter():
    return PdfAdapter(
        "synthetic-doc", "synthetic-user", "fixture.pdf", "application/pdf", "Fixture"
    )


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(settings, "embedding_provider", "bge")
    monkeypatch.setattr(settings, "local_ocr_enabled", True)
    monkeypatch.setattr(settings, "local_ocr_tessdata_dir", os.getenv("DOCUMIND_TEST_TESSDATA", ""))


def test_disabled_default_does_not_ocr(monkeypatch):
    monkeypatch.setattr(settings, "local_ocr_enabled", False)
    document = adapter().parse(fixture_pdf())
    assert not any(block.content.strip() for block in document.blocks)
    assert "local_ocr_pages" not in document.processing_metadata


def test_native_path_does_not_call_ocr(enabled, monkeypatch):
    from app.ai.adapters import pdf_adapter

    probe = Mock(side_effect=AssertionError("OCR must not run for native pages"))
    monkeypatch.setattr(pdf_adapter, "extract_scanned_page", probe)
    doc = adapter().parse(fixture_pdf(scanned=False))
    assert "WILLOW 4827" in " ".join(b.content for b in doc.blocks)
    probe.assert_not_called()


@pytest.mark.parametrize("mixed", [False, True])
def test_real_ocr_physical_page(enabled, mixed):
    if not os.getenv("DOCUMIND_TEST_TESSDATA"):
        pytest.skip("Real Tesseract language data required")
    document = adapter().parse(fixture_pdf(mixed=mixed))
    expected = 2 if mixed else 1
    assert document.processing_metadata["local_ocr_pages"] == [expected]
    blocks = [b for b in document.blocks if b.page_number == expected]
    assert "WILLOW 4827" in " ".join(b.content for b in blocks)
    chunks = Chunker().chunk(document)
    assert any("WILLOW 4827" in c.content and c.page_number == expected for c in chunks)
    assert not any("WILLOW 4827" in c.content and c.page_number != expected for c in chunks)


def test_missing_language_data_fails_closed(enabled, monkeypatch):
    monkeypatch.setattr(settings, "local_ocr_tessdata_dir", "")
    with pytest.raises(RuntimeError, match="PDF parsing failed") as error:
        adapter().parse(fixture_pdf())
    assert isinstance(error.value.__cause__, OcrConfigurationError)


def test_invalid_language_data_is_worker_configuration_failure(enabled, monkeypatch, tmp_path):
    from app.ingestion_worker import classify_failure

    (tmp_path / "eng.traineddata").write_bytes(b"synthetic invalid language data")
    monkeypatch.setattr(settings, "local_ocr_tessdata_dir", str(tmp_path))
    with pytest.raises(RuntimeError, match="PDF parsing failed") as error:
        adapter().parse(fixture_pdf())
    assert classify_failure(error.value) == ("invalid_config", False)


def test_pixel_budget_before_engine(enabled, monkeypatch):
    monkeypatch.setattr(settings, "local_ocr_max_pixels", 100_000)
    page = Mock()
    page.rect.width = 612
    page.rect.height = 792
    with pytest.raises(ValueError, match="pixel budget"):
        extract_scanned_page(page, OcrBudget())
    page.get_pixmap.assert_not_called()


def test_page_limit(enabled, monkeypatch):
    monkeypatch.setattr(settings, "local_ocr_max_pages", 1)
    page = Mock()
    page.rect.width = 612
    page.rect.height = 792
    budget = OcrBudget()
    budget.before_page(page)
    with pytest.raises(ValueError, match="page budget"):
        budget.before_page(page)


@pytest.mark.parametrize("rotation", [90, 180, 270])
def test_real_quarter_turns_keep_source_page(enabled, rotation):
    if not os.getenv("DOCUMIND_TEST_TESSDATA"):
        pytest.skip("Real Tesseract language data required")
    original = fixture_pdf(mixed=True, rotation=rotation)
    document = adapter().parse(original)
    assert document.processing_metadata["local_ocr_details"] == [
        {"page": 2, "rotation": (-rotation) % 360, "attempts": 4}
    ]
    assert any(
        block.page_number == 2 and "WILLOW 4827" in block.content for block in document.blocks
    )
    with pymupdf.open(stream=original) as pdf:
        assert not pdf[1].get_text().strip()


@pytest.mark.parametrize("overlay", ["header", "footer", "hidden"])
def test_real_scan_with_sparse_or_corrupt_native_layer(enabled, overlay):
    if not os.getenv("DOCUMIND_TEST_TESSDATA"):
        pytest.skip("Real Tesseract language data required")
    document = adapter().parse(fixture_pdf(overlay=overlay))
    assert document.processing_metadata["local_ocr_pages"] == [1]
    assert all(block.metadata.get("extraction") == "local_ocr" for block in document.blocks)
    assert "WILLOW 4827" in " ".join(block.content for block in document.blocks)


def test_short_native_without_scan_is_preserved(enabled):
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((40, 40), "Approved", fontsize=14)
        document = adapter().parse(pdf.tobytes())
    assert [block.content for block in document.blocks] == ["Approved"]
    assert "local_ocr_pages" not in document.processing_metadata


def test_quality_rejects_long_and_numeric_alphanumeric_noise():
    assert not recognition_quality("XQZV LTRPK RYZX FZVD QKPX 6372 " * 40).acceptable
    assert not recognition_quality("18764923 806522 ID6712").acceptable
    assert recognition_quality("The note records a café receipt number of 3625.").strong


def test_rotation_attempts_charge_pixel_and_time_budget(enabled, monkeypatch):
    from app.ai import local_ocr

    clock = iter((0, 0, 0, 91))
    monkeypatch.setattr(local_ocr.time, "monotonic", lambda: next(clock))
    page = Mock()
    page.rect.width = 200
    page.rect.height = 200
    budget = OcrBudget()
    budget.before_page(page)
    budget.before_attempt(100_000)
    assert budget.recognition_pixels == 100_000
    with pytest.raises(ValueError, match="time budget"):
        budget.before_attempt(100_000)
