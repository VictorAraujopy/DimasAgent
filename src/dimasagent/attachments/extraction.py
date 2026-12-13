"""Read the text out of a PDF the person sent, so the agent gets it as plain text.

pypdf is pure Python (nothing to install in the Docker image) and reads only
text: a PDF of scanned pages gives an empty text, and the caller says so. The
PDF comes from outside, so any failure to read it becomes PdfNotReadError, and
the text is cut at MAX_PDF_TEXT_CHARACTERS so one document never fills the
conversation.
"""

import io
import logging

from pypdf import PdfReader

from dimasagent.attachments.attachment_schema import ExtractedPdf

LOGGER = logging.getLogger(__name__)

# About 6,000 tokens by the memory's estimate: a quote or an invoice fits whole, a catalog does not.
MAX_PDF_TEXT_CHARACTERS = 12_000


class PdfNotReadError(RuntimeError):
    """The file could not be read as a PDF: protected by a password, broken, or not a PDF at all."""


def extract_pdf_text(pdf_content: bytes) -> ExtractedPdf:
    """Return the PDF's text, page after page, cut at MAX_PDF_TEXT_CHARACTERS."""
    try:
        reader = PdfReader(io.BytesIO(pdf_content))
        if reader.is_encrypted:
            # Many PDFs are locked only against editing, and open with an empty password.
            reader.decrypt("")
        text = text_until_limit(reader)
        page_count = len(reader.pages)
    except Exception as read_error:
        # A file from outside can break pypdf in many ways; none of them may stop the bot.
        LOGGER.warning("could not read a PDF: %s", type(read_error).__name__)
        raise PdfNotReadError("the PDF is protected by a password, broken, or not a PDF") from read_error
    return ExtractedPdf(
        text=text[:MAX_PDF_TEXT_CHARACTERS],
        page_count=page_count,
        was_cut=len(text) > MAX_PDF_TEXT_CHARACTERS,
    )


def text_until_limit(reader: PdfReader) -> str:
    """Join the text of the pages in order, stopping after the page that goes over MAX_PDF_TEXT_CHARACTERS."""
    page_texts: list[str] = []
    total_length = 0
    for page in reader.pages:
        page_text = tidy(page.extract_text())
        if page_text:
            page_texts.append(page_text)
            total_length += len(page_text)
        if total_length > MAX_PDF_TEXT_CHARACTERS:
            break
    return "\n\n".join(page_texts)


def tidy(page_text: str) -> str:
    """Drop the spaces some PDFs pad at the end of every line, and the blank lines around the page."""
    lines = [line.rstrip() for line in page_text.splitlines()]
    return "\n".join(lines).strip()
