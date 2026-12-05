"""PDF extraction tests.

The PDFs are built in-process: a hand-written text PDF (no binary fixture) and a
raster image saved as PDF for the OCR path. The OCR test runs only where the
tesseract binary exists; the Docker image installs it, a bare checkout may not.
"""

from __future__ import annotations

import io
import shutil
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

from app.core.config import settings
from app.core.pdf import PdfTextError, ScannedPdfError, extract_text

OCR_READY = shutil.which("tesseract") is not None
FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
)


def _pdf(text: str) -> bytes:
    stream = f"BT /F1 18 Tf 72 720 Td ({text}) Tj ET".encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>"
        ),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n"
    ).encode()
    return bytes(out)


def _font(size: int):
    for candidate in FONT_CANDIDATES:
        if Path(candidate).is_file():
            return ImageFont.truetype(candidate, size)
    return ImageFont.load_default(size=size)


def _scanned_pdf(text: str, pages: int = 1) -> bytes:
    """A PDF with no text layer: rendered text saved as a raster image."""
    images = []
    for _ in range(pages):
        image = Image.new("RGB", (1700, 500), "white")
        ImageDraw.Draw(image).text((70, 190), text, fill="black", font=_font(64))
        images.append(image)

    out = io.BytesIO()
    images[0].save(
        out,
        format="PDF",
        resolution=150,
        save_all=True,
        append_images=images[1:],
    )
    return out.getvalue()


def test_extracts_text_from_a_pdf():
    assert "Hello PDF from the test suite" in extract_text(
        _pdf("Hello PDF from the test suite")
    )


def test_rejects_bytes_that_are_not_a_pdf():
    with pytest.raises(PdfTextError):
        extract_text(b"this is not a pdf")


def test_rejects_a_pdf_with_no_text_layer_when_ocr_is_off():
    with pytest.raises(ScannedPdfError, match="No extractable text"):
        extract_text(_pdf(""), ocr=False)


def test_rejects_a_scanned_pdf_when_ocr_is_off():
    with pytest.raises(ScannedPdfError, match="scanned or image-only"):
        extract_text(_scanned_pdf("NORTHWIND ATLAS"), ocr=False)


def test_page_limit_is_reported_before_ocring(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "ocr_max_pages", 1)
    with pytest.raises(PdfTextError, match="OCR is limited to 1 pages"):
        extract_text(_scanned_pdf("NORTHWIND ATLAS", pages=2))


@pytest.mark.skipif(not OCR_READY, reason="tesseract binary is not installed")
def test_ocr_reads_an_image_only_pdf():
    text = extract_text(_scanned_pdf("NORTHWIND ATLAS CUTOVER"))
    assert "ATLAS" in text.upper()
