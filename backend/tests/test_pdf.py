"""PDF extraction tests.

The fixture is a hand-built single-page PDF so the suite needs no binary
sample in the repository and no network access.
"""

from __future__ import annotations

import pytest

from app.core.pdf import PdfTextError, extract_text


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


def test_extracts_text_from_a_pdf():
    assert "Hello PDF from the test suite" in extract_text(
        _pdf("Hello PDF from the test suite")
    )


def test_rejects_bytes_that_are_not_a_pdf():
    with pytest.raises(PdfTextError):
        extract_text(b"this is not a pdf")


def test_rejects_a_pdf_with_no_text_layer():
    with pytest.raises(PdfTextError, match="No extractable text"):
        extract_text(_pdf(""))
