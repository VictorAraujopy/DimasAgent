"""Tests for turning what a person sent into what the agent reads, with Telegram's download replaced."""

import base64

import pytest

from dimasagent.attachments import attachment_reader
from dimasagent.attachments.attachment_reader import (
    BYTES_PER_MEGABYTE,
    IMAGE_TOO_BIG_TEXT,
    PDF_NOT_READ_TEXT,
    PDF_WITHOUT_TEXT_TEXT,
    UNSUPPORTED_FILE_TEXT,
    AttachmentRefusedError,
    message_for_agent,
    messages_for_agent,
)
from dimasagent.settings import MAX_IMAGE_MEGABYTES
from dimasagent.telegram.update_schema import IncomingMessage, SentFile
from fake_files import pdf_with_pages
from fake_settings import telegram_settings

TOO_BIG_FOR_AN_IMAGE = (MAX_IMAGE_MEGABYTES + 1) * BYTES_PER_MEGABYTE


class FakeDownloads:
    """Stands in for download_file: returns the given content and records which files were asked for."""

    def __init__(self, content: bytes) -> None:
        self.content = content
        self.asked_file_ids: list[str] = []

    def download_file(self, settings: object, file_id: str) -> bytes:
        """Record the file and return the prepared content."""
        self.asked_file_ids.append(file_id)
        return self.content


def use_downloads(monkeypatch: pytest.MonkeyPatch, content: bytes) -> FakeDownloads:
    """Make every download in this test return the given content."""
    fake_downloads = FakeDownloads(content)
    monkeypatch.setattr(attachment_reader, "download_file", fake_downloads.download_file)
    return fake_downloads


def message_with(text: str | None, sent_file: SentFile | None) -> IncomingMessage:
    """A private message from an invented person, with the given text and file."""
    return IncomingMessage(chat_id=111, is_private_chat=True, user_id=111, user_name="Ana", text=text, sent_file=sent_file)


def sent(mime_type: str, file_name: str = "", file_size: int | None = 1000) -> SentFile:
    """An invented file, the way Telegram describes it."""
    return SentFile(file_id="file-1", file_name=file_name, mime_type=mime_type, file_size=file_size)


def refusal_for(message: IncomingMessage) -> str:
    """Read the message, expecting a refusal, and return the reply the person gets."""
    with pytest.raises(AttachmentRefusedError) as refusal:
        message_for_agent(telegram_settings(), message)
    return str(refusal.value)


def test_plain_text_goes_as_it_is_without_downloading(monkeypatch: pytest.MonkeyPatch) -> None:
    """Most messages have no file at all."""
    downloads = use_downloads(monkeypatch, b"")

    for_agent = message_for_agent(telegram_settings(), message_with("tem fita?", None))

    assert (for_agent.text, for_agent.image_data_urls) == ("tem fita?", ())
    assert downloads.asked_file_ids == []


def test_a_photo_goes_as_an_image_with_its_caption(monkeypatch: pytest.MonkeyPatch) -> None:
    """The image travels as a data URL; the caption is the text."""
    use_downloads(monkeypatch, b"bytes of a jpeg")

    for_agent = message_for_agent(telegram_settings(), message_with("que peca e essa?", sent("image/jpeg")))

    expected_data_url = "data:image/jpeg;base64," + base64.b64encode(b"bytes of a jpeg").decode("ascii")
    assert for_agent.text == "que peca e essa?"
    assert for_agent.image_data_urls == (expected_data_url,)


def test_a_pdf_goes_as_text_after_the_caption(monkeypatch: pytest.MonkeyPatch) -> None:
    """The extracted text comes after a line saying which file it is."""
    use_downloads(monkeypatch, pdf_with_pages("DISJUNTOR 20A X 10"))

    for_agent = message_for_agent(telegram_settings(), message_with("confere", sent("application/pdf", "orcamento.pdf")))

    assert for_agent.text == 'confere\n\n[PDF "orcamento.pdf", 1 pages. Its text:]\n\nDISJUNTOR 20A X 10'
    assert for_agent.image_data_urls == ()


@pytest.mark.parametrize(
    ("pdf_content", "reply"),
    [(pdf_with_pages(""), PDF_WITHOUT_TEXT_TEXT), (b"pedaco de arquivo", PDF_NOT_READ_TEXT)],
    ids=["scanned", "broken"],
)
def test_a_pdf_without_readable_text_gets_a_reply_saying_why(monkeypatch: pytest.MonkeyPatch, pdf_content: bytes, reply: str) -> None:
    """Scanned pages and broken files are told apart, so the person knows what to send instead."""
    use_downloads(monkeypatch, pdf_content)

    assert refusal_for(message_with(None, sent("application/pdf", "scan.pdf"))) == reply


def test_a_file_announced_too_big_is_refused_before_downloading(monkeypatch: pytest.MonkeyPatch) -> None:
    """Telegram tells the size up front, so nothing is downloaded."""
    downloads = use_downloads(monkeypatch, b"")

    reply = refusal_for(message_with(None, sent("image/png", "foto.png", file_size=TOO_BIG_FOR_AN_IMAGE)))

    assert reply == IMAGE_TOO_BIG_TEXT
    assert downloads.asked_file_ids == []


def test_a_file_without_announced_size_is_checked_after_downloading(monkeypatch: pytest.MonkeyPatch) -> None:
    """When Telegram leaves the size out, the downloaded bytes are measured."""
    use_downloads(monkeypatch, b"x" * TOO_BIG_FOR_AN_IMAGE)

    assert refusal_for(message_with(None, sent("image/png", "foto.png", file_size=None))) == IMAGE_TOO_BIG_TEXT


def test_a_file_of_another_type_is_refused_without_downloading(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only photos and PDFs are read."""
    downloads = use_downloads(monkeypatch, b"")

    assert refusal_for(message_with(None, sent("application/zip", "fotos.zip"))) == UNSUPPORTED_FILE_TEXT
    assert downloads.asked_file_ids == []


def test_the_messages_of_an_album_become_one_text_and_every_image(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each photo is downloaded; the caption, on one photo only, is the text."""
    downloads = use_downloads(monkeypatch, b"jpeg")
    first_photo = message_with("quais sao essas?", SentFile(file_id="photo-1", file_name="", mime_type="image/jpeg", file_size=1000))
    second_photo = message_with(None, SentFile(file_id="photo-2", file_name="", mime_type="image/jpeg", file_size=1000))

    for_agent = messages_for_agent(telegram_settings(), [first_photo, second_photo])

    assert for_agent.text == "quais sao essas?"
    assert len(for_agent.image_data_urls) == 2
    assert downloads.asked_file_ids == ["photo-1", "photo-2"]


def test_one_refused_file_refuses_the_whole_album(monkeypatch: pytest.MonkeyPatch) -> None:
    """Same rule as a single message: the person gets the reason and sends again."""
    use_downloads(monkeypatch, b"jpeg")
    album = [message_with(None, sent("image/jpeg")), message_with(None, sent("application/zip", "fotos.zip"))]

    with pytest.raises(AttachmentRefusedError, match=UNSUPPORTED_FILE_TEXT):
        messages_for_agent(telegram_settings(), album)
