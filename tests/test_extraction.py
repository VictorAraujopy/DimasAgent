"""Tests for reading the text out of a PDF, with small real PDFs built by the tests."""

import io

import pytest
from pypdf import PdfWriter

from dimasagent.attachments import extraction
from dimasagent.attachments.extraction import PdfNotReadError, extract_pdf_text
from fake_files import pdf_with_pages


def locked_pdf(user_password: str) -> bytes:
    """A one-page PDF locked by its owner; with an empty user_password anyone may still open it."""
    writer = PdfWriter(clone_from=io.BytesIO(pdf_with_pages("NOTA FISCAL 123")))
    writer.encrypt(user_password=user_password, owner_password="dono", algorithm="RC4-128")
    locked_file = io.BytesIO()
    writer.write(locked_file)
    return locked_file.getvalue()


def test_the_text_of_every_page_comes_in_order() -> None:
    """Pages are joined with a blank line between them."""
    extracted_pdf = extract_pdf_text(pdf_with_pages("ORCAMENTO 123", "DISJUNTOR 20A X 10"))

    assert extracted_pdf.text == "ORCAMENTO 123\n\nDISJUNTOR 20A X 10"
    assert extracted_pdf.page_count == 2
    assert not extracted_pdf.was_cut


def test_the_spaces_padding_each_line_are_dropped() -> None:
    """Some PDF makers fill every line with spaces; they would only cost tokens."""
    extracted_pdf = extract_pdf_text(pdf_with_pages("ITEM 1          \nITEM 2          "))

    assert extracted_pdf.text == "ITEM 1\nITEM 2"


def test_pages_without_text_give_an_empty_text() -> None:
    """Scanned pages are pictures, with no text inside: the caller tells the person."""
    extracted_pdf = extract_pdf_text(pdf_with_pages("", ""))

    assert extracted_pdf.text == ""
    assert extracted_pdf.page_count == 2


def test_a_long_text_is_cut_and_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only the first MAX_PDF_TEXT_CHARACTERS reach the conversation."""
    monkeypatch.setattr(extraction, "MAX_PDF_TEXT_CHARACTERS", 10)

    extracted_pdf = extract_pdf_text(pdf_with_pages("PRIMEIRA PAGINA LONGA", "SEGUNDA"))

    assert extracted_pdf.text == "PRIMEIRA P"
    assert extracted_pdf.was_cut


def test_a_pdf_locked_only_against_editing_is_read() -> None:
    """Many PDFs open with an empty password: they only forbid changes."""
    assert extract_pdf_text(locked_pdf(user_password="")).text == "NOTA FISCAL 123"


def test_a_pdf_that_needs_a_password_is_refused() -> None:
    """Without the password there is nothing to read."""
    with pytest.raises(PdfNotReadError):
        extract_pdf_text(locked_pdf(user_password="senha"))


def test_a_file_that_is_not_a_pdf_is_refused() -> None:
    """Any failure inside pypdf becomes the one error the caller handles."""
    with pytest.raises(PdfNotReadError):
        extract_pdf_text(b"isto nao e um pdf")
