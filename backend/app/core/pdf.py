"""Extract text from uploaded PDFs.

Text-layer extraction uses pure-Python `pypdf`. Pages without a text layer
(scans, photos, screenshots) are rendered with `pypdfium2` and OCR'd with
Tesseract through `pytesseract`. The tesseract binary ships in the Docker image;
a local checkout without it gets a clear error rather than silently indexing
nothing.

Limits are deliberate: OCR is CPU-bound and a free instance has ~0.1 CPU, so the
page count, per-page time and overall time are all bounded. Larger scans must be
split by the user.
"""

from __future__ import annotations

import io
import logging
import shutil
import time

from pypdf import PdfReader

from app.core.config import settings

MAX_PAGES = 300
MIN_TEXT_CHARS = 20
MIN_PAGE_CHARS = 15

log = logging.getLogger(__name__)


class PdfTextError(ValueError):
    """The upload is not a readable PDF, or has no extractable text."""


class ScannedPdfError(PdfTextError):
    """The pages are images, and OCR did not produce usable text."""


class OcrUnavailableError(RuntimeError):
    """The OCR toolchain is missing, disabled, or lacks a language."""


def extract_text(data: bytes, *, ocr: bool = True) -> str:
    """Return the PDF's text, OCR'ing pages that have no text layer.

    `ocr=False` is for tests and offline tools that must not shell out.
    """
    reader = _open_reader(data)
    pages = _page_texts(reader)
    scanned = [index for index, text in enumerate(pages) if len(text.strip()) < MIN_PAGE_CHARS]

    attempted = bool(scanned) and ocr and settings.ocr_enabled
    if attempted:
        try:
            pages = _ocr_scanned_pages(data, pages, scanned)
        except OcrUnavailableError as exc:
            # A text PDF with a stray image page should still be usable; a pure
            # scan cannot be. Only fail when there is not enough text either way.
            if len("\n".join(pages).strip()) < MIN_TEXT_CHARS:
                raise ScannedPdfError(
                    "No extractable text found. This looks like a scanned PDF, "
                    f"and OCR is unavailable: {exc}"
                ) from exc
            log.warning("Skipped OCR for %d page(s): %s", len(scanned), exc)

    text = "\n".join(pages).strip()
    if len(text) < MIN_TEXT_CHARS:
        if scanned and attempted:
            raise ScannedPdfError(
                "No extractable text found. OCR ran on the scanned pages but "
                "produced no usable text; the scan may be too low-resolution, "
                "rotated, or not in a supported language."
            )
        if scanned:
            raise ScannedPdfError(
                "No extractable text found. This is a scanned or image-only PDF; "
                "OCR is disabled on this server."
            )
        raise ScannedPdfError("No extractable text found in this PDF.")
    return text


def _open_reader(data: bytes) -> PdfReader:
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
    return reader


def _page_texts(reader: PdfReader) -> list[str]:
    pages: list[str] = []
    for page in reader.pages:
        try:
            pages.append(page.extract_text() or "")
        except Exception as exc:  # noqa: BLE001 - one bad page must not lose the rest
            log.warning("Could not extract text from a PDF page: %s", exc)
            pages.append("")
    return pages


def _ocr_scanned_pages(data: bytes, pages: list[str], indices: list[int]) -> list[str]:
    if len(indices) > settings.ocr_max_pages:
        raise PdfTextError(
            f"{len(indices)} pages have no text layer. OCR is limited to "
            f"{settings.ocr_max_pages} pages per upload; split the PDF and upload "
            "the scanned chapters separately."
        )

    try:
        import pypdfium2 as pdfium
        import pytesseract
    except ImportError as exc:
        raise OcrUnavailableError(
            "OCR libraries are not installed (pypdfium2 and pytesseract are required)."
        ) from exc

    if shutil.which("tesseract") is None:
        raise OcrUnavailableError("the tesseract binary is not installed on this server.")

    requested = [code.strip() for code in settings.ocr_languages.split("+") if code.strip()]
    try:
        available = set(pytesseract.get_languages(config=""))
    except Exception as exc:  # missing binary or traineddata
        raise OcrUnavailableError(f"Tesseract could not start: {exc}") from exc
    missing = [code for code in requested if code not in available]
    if missing:
        raise OcrUnavailableError(
            f"Tesseract language data is missing for: {', '.join(missing)}."
        )

    deadline = time.monotonic() + settings.ocr_time_budget_s
    scale = settings.ocr_dpi / 72
    result = list(pages)

    document = pdfium.PdfDocument(data)
    try:
        for index in indices:
            if time.monotonic() > deadline:
                raise PdfTextError(
                    "OCR exceeded its time budget for this upload. Split the PDF "
                    "and upload fewer scanned pages at a time."
                )
            index_text = _ocr_page(document, index, scale, pytesseract)
            # A short text page (e.g. just a heading) is OCR'd too; never let an
            # empty OCR result erase text the text layer already provided.
            if index_text and len(index_text) >= len(result[index].strip()):
                result[index] = index_text
    finally:
        document.close()
    return result


def _ocr_page(document, index: int, scale: float, pytesseract) -> str:
    page = document[index]
    try:
        bitmap = page.render(scale=scale)
        try:
            # `to_pil()` may share memory with the bitmap, so OCR must finish
            # before either is closed.
            image = bitmap.to_pil()
            text = pytesseract.image_to_string(
                image,
                lang=settings.ocr_languages,
                timeout=settings.ocr_page_timeout_s,
            )
        finally:
            bitmap.close()
    except Exception as exc:  # noqa: BLE001 - skip one unreadable page, keep the rest
        log.warning("OCR failed on PDF page %d: %s", index + 1, exc)
        return ""
    finally:
        page.close()

    cleaned = text.replace("\x0c", "\n").strip()
    if not cleaned:
        log.warning("OCR found no text on PDF page %d", index + 1)
    return cleaned
