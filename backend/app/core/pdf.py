"""Extract text from uploaded PDFs.

Pure Python (`pypdf`) on purpose: the Docker image has no `pdftotext` binary,
and adding one OS package for a single feature is a deployment risk. Text is
what the RAG pipeline can embed; layout, images and tables are out of scope.

A PDF with no text layer (a scan) is not silently accepted as empty content —
the caller turns `PdfTextError` into a clear 422 instead of indexing nothing.
"""

from __future__ import annotations

import io
import logging

from pypdf import PdfReader

MAX_PAGES = 300

log = logging.getLogger(__name__)


class PdfTextError(ValueError):
    """The upload is not a readable PDF, or has no extractable text."""


def extract_text(data: bytes) -> str:
    if not data:
        raise PdfTextError("The PDF is empty.")

    try:
        reader = PdfReader(io.BytesIO(data))
    except Exception as exc:  # pypdf raises many types here
        raise PdfTextError("Could not read that file as a PDF.") from exc

    if reader.is_encrypted:
        # Many PDFs are "encrypted" with an empty owner password; pypdf can
        # still read those. If decryption fails, say so instead of returning
        # an empty string that looks like a scanned document.
        try:
            reader.decrypt("")
        except Exception as exc:
            raise PdfTextError("This PDF is password-protected.") from exc

    if len(reader.pages) > MAX_PAGES:
        raise PdfTextError(f"The PDF has more than {MAX_PAGES} pages.")

    pages: list[str] = []
    for page in reader.pages:
        try:
            pages.append(page.extract_text() or "")
        except Exception as exc:  # noqa: BLE001 - one bad page must not lose the rest
            log.warning("Could not extract text from a PDF page: %s", exc)
            continue

    text = "\n".join(pages).strip()
    if len(text) < 20:
        raise PdfTextError(
            "No extractable text found. Scanned or image-only PDFs need OCR first."
        )
    return text
