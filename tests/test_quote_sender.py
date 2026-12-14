"""Tests for sending a new quote: its PDF and, when it has online lines, the spreadsheet of sources, in one message."""

import pytest

from dimasagent.quotes import quote_sender
from dimasagent.quotes.quote_messages import delivery_caption_html
from dimasagent.quotes.quote_schema import Quote
from dimasagent.quotes.quote_sender import QuoteSender
from dimasagent.quotes.store_profile import StoreProfile
from dimasagent.settings import TelegramSettings
from fake_quotes import RECIPIENT_CHAT_ID, STORE, bling_line, invented_quote, stored_quote
from fake_settings import telegram_settings

FAKE_PDF = b"%PDF-fake"


class FakeTelegramSends:
    """Stands in for the PDF printer and for the two ways the sender sends documents: keeps what would have been sent."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Replace the printer and both senders of documents for this test."""
        self.sent: list[dict] = []
        monkeypatch.setattr(quote_sender, "render_quote_pdf", self.print_fake_pdf)
        monkeypatch.setattr(quote_sender, "send_document_with_html_caption", self.record_one_document)
        monkeypatch.setattr(quote_sender, "send_documents_with_html_caption", self.record_documents)

    def print_fake_pdf(self, quote: Quote, quote_label: str, store_profile: StoreProfile) -> bytes:
        """Skip printing: the PDF itself is tested with the renderer."""
        return FAKE_PDF

    def record_one_document(
        self, settings: TelegramSettings, chat_id: int, file_name: str, file_content: bytes, caption_html: str
    ) -> None:
        """Keep a document sent alone."""
        self.sent.append({"chat_id": chat_id, "documents": [(file_name, file_content)], "caption_html": caption_html})

    def record_documents(
        self, settings: TelegramSettings, chat_id: int, documents: list[tuple[str, bytes]], caption_html: str
    ) -> None:
        """Keep documents sent together, as one message."""
        self.sent.append({"chat_id": chat_id, "documents": documents, "caption_html": caption_html})


def test_a_quote_with_online_lines_goes_as_its_pdf_and_spreadsheet_in_one_message(monkeypatch: pytest.MonkeyPatch) -> None:
    """The PDF first, then the .xlsx (a zip, so it starts with "PK"), under the delivery caption."""
    telegram = FakeTelegramSends(monkeypatch)
    stored = stored_quote(number=12)

    QuoteSender(telegram_settings(), STORE).send_delivery(RECIPIENT_CHAT_ID, stored)

    [message] = telegram.sent
    (pdf_name, pdf_content), (sheet_name, sheet_content) = message["documents"]
    assert message["chat_id"] == RECIPIENT_CHAT_ID
    assert (pdf_name, pdf_content) == ("Proposta AG-12.pdf", FAKE_PDF)
    assert sheet_name == "Fontes AG-12.xlsx"
    assert sheet_content.startswith(b"PK")
    assert message["caption_html"] == delivery_caption_html(stored)


def test_a_quote_all_from_bling_goes_as_its_pdf_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    """No spreadsheet to send; the delivery caption says every price came from Bling."""
    telegram = FakeTelegramSends(monkeypatch)
    all_bling = stored_quote(quote=invented_quote(lines=[bling_line()]))

    QuoteSender(telegram_settings(), STORE).send_delivery(RECIPIENT_CHAT_ID, all_bling)

    [message] = telegram.sent
    assert message["documents"] == [("Proposta AG-1.pdf", FAKE_PDF)]
    assert message["caption_html"] == delivery_caption_html(all_bling)
