"""Tests for talking to the Telegram Bot API and reading its updates, with the network replaced."""

import json

import httpx
import pytest

from dimasagent.telegram import telegram_api
from dimasagent.telegram.telegram_api import (
    CONNECTION_ATTEMPTS,
    MAX_CAPTION_LENGTH,
    SECONDS_BETWEEN_CONNECTION_ATTEMPTS,
    TelegramConnectionError,
    TelegramRequestError,
    call,
    download_file,
    get_updates,
    send_document,
    send_document_with_html_caption,
    send_documents_with_html_caption,
    send_message,
    split_text,
)
from dimasagent.telegram.update_schema import SentFile, belongs_to_album, incoming_message_from
from fake_settings import FAKE_BOT_TOKEN, telegram_settings


@pytest.fixture(autouse=True)
def pauses(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Replace the pauses between connection attempts with a record of them, so no test waits."""
    recorded_pauses: list[float] = []
    monkeypatch.setattr(telegram_api.time, "sleep", recorded_pauses.append)
    return recorded_pauses


class FakeTelegram:
    """Stands in for httpx.post: answers every method with the given answer and keeps the requests."""

    def __init__(self, answer: httpx.Response | Exception) -> None:
        self.answer = answer
        self.requests: list[tuple[str, dict]] = []

    def post(self, url: str, json: dict, timeout: float) -> httpx.Response:
        """Record the method and payload, then answer."""
        self.requests.append((url.rsplit("/", 1)[-1], json))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def use_fake_telegram(monkeypatch: pytest.MonkeyPatch, answer: httpx.Response | Exception) -> FakeTelegram:
    """Send this test's calls to a fake Telegram."""
    fake_telegram = FakeTelegram(answer)
    monkeypatch.setattr(telegram_api.httpx, "post", fake_telegram.post)
    return fake_telegram


def update_with(message: dict) -> dict:
    """An update carrying the given message."""
    return {"update_id": 5, "message": message}


def private_text(text: str | None) -> dict:
    """A message from an invented person in a private chat."""
    message = {"chat": {"id": 111, "type": "private"}, "from": {"id": 111, "first_name": "Ana"}}
    if text is not None:
        message["text"] = text
    return message


def test_a_long_text_is_cut_at_line_breaks_within_the_limit() -> None:
    """No piece goes over the limit, and lines are not cut in half when there is a line break."""
    text = "\n".join(f"linha {number}" for number in range(100))

    pieces = split_text(text, max_length=50)

    assert all(len(piece) <= 50 for piece in pieces)
    assert all(piece.startswith("linha") for piece in pieces)
    assert "\n".join(pieces) == text


def test_a_text_without_line_breaks_is_cut_at_the_limit() -> None:
    """One very long line still fits Telegram's limit."""
    assert split_text("x" * 120, max_length=50) == ["x" * 50, "x" * 50, "x" * 20]


def test_long_answers_go_in_several_messages(monkeypatch: pytest.MonkeyPatch) -> None:
    """Telegram refuses more than 4096 characters per message."""
    fake_telegram = use_fake_telegram(monkeypatch, httpx.Response(200, json={"ok": True, "result": {}}))

    send_message(telegram_settings(), 111, "x" * 5000)

    assert [method for method, _ in fake_telegram.requests] == ["sendMessage", "sendMessage"]


def test_the_offset_is_sent_only_when_there_is_one(monkeypatch: pytest.MonkeyPatch) -> None:
    """The first poll has no offset; the next ones confirm what was already handled."""
    fake_telegram = use_fake_telegram(monkeypatch, httpx.Response(200, json={"ok": True, "result": []}))

    get_updates(telegram_settings(), None)
    get_updates(telegram_settings(), 6)

    first_payload, second_payload = (payload for _, payload in fake_telegram.requests)
    assert "offset" not in first_payload
    assert second_payload["offset"] == 6


@pytest.mark.parametrize(
    "answer",
    [httpx.ConnectError(f"failed to reach https://api.telegram.org/bot{FAKE_BOT_TOKEN}/getUpdates"), httpx.Response(401, json={"ok": False, "description": "Unauthorized"})],
    ids=["network-error", "refused"],
)
def test_errors_never_carry_the_bot_token(monkeypatch: pytest.MonkeyPatch, answer: httpx.Response | Exception) -> None:
    """Neither the message nor the chained exception holds the token, so the log cannot leak it."""
    use_fake_telegram(monkeypatch, answer)

    with pytest.raises(TelegramRequestError) as raised:
        get_updates(telegram_settings(), None)

    assert FAKE_BOT_TOKEN not in str(raised.value)
    assert raised.value.__cause__ is None
    assert "getUpdates" in str(raised.value)


def test_a_private_text_message_is_read() -> None:
    """Who wrote, where, and what."""
    message = incoming_message_from(update_with(private_text("tem fita?")))

    assert message is not None
    assert (message.chat_id, message.user_id, message.user_name, message.text) == (111, 111, "Ana", "tem fita?")
    assert message.is_private_chat is True


def test_a_photo_has_no_text() -> None:
    """Non-text messages are read with text None, to be answered with a notice."""
    message = incoming_message_from(update_with(private_text(None)))

    assert message is not None
    assert message.text is None


def test_a_group_message_is_marked_as_not_private() -> None:
    """The handler ignores groups, so the flag has to be right."""
    group_message = {"chat": {"id": -900, "type": "group"}, "from": {"id": 111, "first_name": "Ana"}, "text": "oi"}

    message = incoming_message_from(update_with(group_message))

    assert message is not None
    assert message.is_private_chat is False


def test_an_update_without_a_message_is_skipped() -> None:
    """Other kinds of update (edits, channel posts) carry no message from a person."""
    assert incoming_message_from({"update_id": 5, "edited_message": {}}) is None


def test_a_photo_brings_its_largest_size_and_its_caption_as_text() -> None:
    """Telegram sends each photo in several sizes, smallest first."""
    photo_message = private_text(None) | {
        "caption": "que peca e essa?",
        "photo": [{"file_id": "small", "file_size": 900}, {"file_id": "large", "file_size": 90_000}],
    }

    message = incoming_message_from(update_with(photo_message))

    assert message is not None
    assert message.text == "que peca e essa?"
    assert message.sent_file == SentFile(file_id="large", file_name="", mime_type="image/jpeg", file_size=90_000)


def test_a_document_brings_its_name_type_and_size() -> None:
    """Without a caption, the message has no text."""
    document = {"file_id": "doc-1", "file_name": "orcamento.pdf", "mime_type": "application/pdf", "file_size": 2048}

    message = incoming_message_from(update_with(private_text(None) | {"document": document}))

    assert message is not None
    assert message.text is None
    assert message.sent_file == SentFile(file_id="doc-1", file_name="orcamento.pdf", mime_type="application/pdf", file_size=2048)


def test_a_file_is_found_by_its_id_then_downloaded(monkeypatch: pytest.MonkeyPatch) -> None:
    """getFile says where the file is kept; the download comes from there."""
    found_file = httpx.Response(200, json={"ok": True, "result": {"file_path": "documents/file_7.pdf"}})
    fake_telegram = use_fake_telegram(monkeypatch, found_file)
    downloaded_urls: list[str] = []

    def fake_get(url: str, timeout: float) -> httpx.Response:
        downloaded_urls.append(url)
        return httpx.Response(200, content=b"conteudo do pdf")

    monkeypatch.setattr(telegram_api.httpx, "get", fake_get)

    assert download_file(telegram_settings(), "file-7") == b"conteudo do pdf"
    assert fake_telegram.requests == [("getFile", {"file_id": "file-7"})]
    assert downloaded_urls == [f"https://api.telegram.org/file/bot{FAKE_BOT_TOKEN}/documents/file_7.pdf"]


def test_a_failed_download_never_shows_the_token(monkeypatch: pytest.MonkeyPatch) -> None:
    """The download URL carries the token: the error names only what failed, and drops the original exception."""
    use_fake_telegram(monkeypatch, httpx.Response(200, json={"ok": True, "result": {"file_path": "photos/file_1.jpg"}}))

    def failing_get(url: str, timeout: float) -> httpx.Response:
        raise httpx.ConnectError(f"could not reach {url}")

    monkeypatch.setattr(telegram_api.httpx, "get", failing_get)

    with pytest.raises(TelegramRequestError) as raised:
        download_file(telegram_settings(), "file-1")

    assert FAKE_BOT_TOKEN not in str(raised.value)
    assert raised.value.__cause__ is None


def test_a_document_goes_as_a_multipart_form_with_its_name_and_caption(monkeypatch: pytest.MonkeyPatch) -> None:
    """sendDocument uploads the bytes as a file, with the chat and a caption cut to Telegram's limit."""
    sent: list[dict] = []

    def fake_post(url: str, data: dict, files: dict, timeout: float) -> httpx.Response:
        sent.append({"method": url.rsplit("/", 1)[-1], "data": data, "files": files})
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 9}})

    monkeypatch.setattr(telegram_api.httpx, "post", fake_post)

    send_document(telegram_settings(), 111, "apagados.xlsx", b"planilha", "x" * 2000)

    assert sent == [{
        "method": "sendDocument",
        "data": {"chat_id": "111", "caption": "x" * MAX_CAPTION_LENGTH},
        "files": {"document": ("apagados.xlsx", b"planilha")},
    }]


def test_a_document_with_an_html_caption_goes_whole_and_asks_for_html(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only the visible text counts against the limit, and a cut could split a tag: nothing is cut here."""
    sent: list[dict] = []

    def fake_post(url: str, data: dict, files: dict, timeout: float) -> httpx.Response:
        sent.append({"method": url.rsplit("/", 1)[-1], "data": data, "files": files})
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 9}})

    monkeypatch.setattr(telegram_api.httpx, "post", fake_post)
    caption_html = "Orçamento AG-1\n" + '<a href="https://exemplo.com/' + "a" * MAX_CAPTION_LENGTH + '">Abrir o e-mail</a>'

    send_document_with_html_caption(telegram_settings(), 111, "Proposta AG-1.pdf", b"%PDF", caption_html)

    assert sent == [{
        "method": "sendDocument",
        "data": {"chat_id": "111", "caption": caption_html, "parse_mode": "HTML"},
        "files": {"document": ("Proposta AG-1.pdf", b"%PDF")},
    }]


def test_several_documents_go_as_one_message_with_the_caption_on_the_last(monkeypatch: pytest.MonkeyPatch) -> None:
    """sendMediaGroup: each file is a part of the form, named in the media list, and the HTML caption goes whole on the last."""
    sent: list[dict] = []

    def fake_post(url: str, data: dict, files: dict, timeout: float) -> httpx.Response:
        sent.append({"method": url.rsplit("/", 1)[-1], "data": data, "files": files})
        return httpx.Response(200, json={"ok": True, "result": [{"message_id": 9}, {"message_id": 10}]})

    monkeypatch.setattr(telegram_api.httpx, "post", fake_post)
    documents = [("Proposta AG-1.pdf", b"%PDF"), ("Fontes AG-1.xlsx", b"PK")]

    send_documents_with_html_caption(telegram_settings(), 111, documents, '<a href="https://exemplo.com">Abrir o e-mail</a>')

    [request] = sent
    assert request["method"] == "sendMediaGroup"
    assert request["data"]["chat_id"] == "111"
    assert json.loads(request["data"]["media"]) == [
        {"type": "document", "media": "attach://document0"},
        {"type": "document", "media": "attach://document1", "caption": '<a href="https://exemplo.com">Abrir o e-mail</a>', "parse_mode": "HTML"},
    ]
    assert request["files"] == {"document0": ("Proposta AG-1.pdf", b"%PDF"), "document1": ("Fontes AG-1.xlsx", b"PK")}


def test_a_failed_upload_never_shows_the_token(monkeypatch: pytest.MonkeyPatch) -> None:
    """Like every other call, a failed upload names only the method."""

    def failing_post(url: str, data: dict, files: dict, timeout: float) -> httpx.Response:
        raise httpx.ConnectError(f"could not reach {url}")

    monkeypatch.setattr(telegram_api.httpx, "post", failing_post)

    with pytest.raises(TelegramRequestError, match="sendDocument") as raised:
        send_document(telegram_settings(), 111, "apagados.xlsx", b"planilha", "legenda")

    assert FAKE_BOT_TOKEN not in str(raised.value)
    assert raised.value.__cause__ is None


def test_a_photo_of_an_album_brings_the_album_id() -> None:
    """The photos of an album are separate messages; the shared id is what ties them."""
    photo = {"photo": [{"file_id": "small"}, {"file_id": "large", "file_size": 900}], "media_group_id": "album-7"}
    album_update = update_with(private_text(None) | photo)

    assert incoming_message_from(album_update).media_group_id == "album-7"
    assert belongs_to_album(album_update)
    assert incoming_message_from(update_with(private_text("oi"))).media_group_id is None


@pytest.mark.parametrize("odd_update", [{"update_id": 1}, {"update_id": 1, "message": None}, {"update_id": 1, "edited_message": {}}])
def test_an_update_of_any_other_shape_is_not_an_album(odd_update: dict) -> None:
    """The album check runs on every update before reading it, so it never fails."""
    assert not belongs_to_album(odd_update)


def test_a_brief_poll_asks_telegram_to_wait_only_that_long(monkeypatch: pytest.MonkeyPatch) -> None:
    """Waiting for the rest of an album must not hold the bot for a whole long poll."""
    fake_telegram = use_fake_telegram(monkeypatch, httpx.Response(200, json={"ok": True, "result": []}))

    get_updates(telegram_settings(), 8, 2)
    get_updates(telegram_settings(), 8)

    brief_payload, long_payload = (payload for _, payload in fake_telegram.requests)
    assert brief_payload["timeout"] == 2
    assert long_payload["timeout"] == telegram_api.POLL_TIMEOUT_SECONDS


class ScriptedPosts:
    """Stands in for httpx.post: hands out the prepared answers in order, raising the exceptions, and counts the posts."""

    def __init__(self, answers: list[httpx.Response | Exception]) -> None:
        self.answers = list(answers)
        self.post_count = 0

    def post(self, url: str, json: dict, timeout: float) -> httpx.Response:
        """Count the post, then answer it or fail it."""
        self.post_count += 1
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


SENT = httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})


def use_scripted_posts(monkeypatch: pytest.MonkeyPatch, answers: list[httpx.Response | Exception]) -> ScriptedPosts:
    """Send this test's calls to the prepared answers."""
    scripted_posts = ScriptedPosts(answers)
    monkeypatch.setattr(telegram_api.httpx, "post", scripted_posts.post)
    return scripted_posts


def test_a_connection_that_did_not_open_is_tried_again(monkeypatch: pytest.MonkeyPatch, pauses: list[float]) -> None:
    """A blip of the network: the second try goes through, and the answer reaches the person."""
    posts = use_scripted_posts(monkeypatch, [httpx.ConnectError("no route"), SENT])

    assert call(telegram_settings(), "sendMessage", {"chat_id": 1, "text": "oi"}) == {"message_id": 1}
    assert posts.post_count == 2
    assert pauses == [SECONDS_BETWEEN_CONNECTION_ATTEMPTS]


def test_after_the_last_attempt_the_failure_says_how_long_it_took_and_never_the_token(
    monkeypatch: pytest.MonkeyPatch, pauses: list[float]
) -> None:
    """Telegram stays out of reach: the error names the method and the time, enough to tell DNS from a refusal."""
    failures = [httpx.ConnectTimeout(f"timed out on https://api.telegram.org/bot{FAKE_BOT_TOKEN}/sendMessage")] * CONNECTION_ATTEMPTS
    posts = use_scripted_posts(monkeypatch, failures)

    with pytest.raises(TelegramConnectionError, match=r"sendMessage: ConnectTimeout after \d+\.\d s") as raised:
        call(telegram_settings(), "sendMessage", {"chat_id": 1, "text": "oi"})

    assert posts.post_count == CONNECTION_ATTEMPTS
    assert len(pauses) == CONNECTION_ATTEMPTS - 1
    assert FAKE_BOT_TOKEN not in str(raised.value)
    assert raised.value.__cause__ is None


def test_a_request_that_failed_after_connecting_is_not_sent_again(monkeypatch: pytest.MonkeyPatch, pauses: list[float]) -> None:
    """Telegram may have delivered the message already: trying again could send it twice."""
    posts = use_scripted_posts(monkeypatch, [httpx.ReadTimeout("no answer"), SENT])

    with pytest.raises(TelegramRequestError, match="ReadTimeout"):
        call(telegram_settings(), "sendMessage", {"chat_id": 1, "text": "oi"})

    assert posts.post_count == 1
    assert pauses == []


def test_a_download_is_tried_again_when_the_connection_did_not_open(monkeypatch: pytest.MonkeyPatch) -> None:
    """Reading a photo the person sent survives the same blips as sending."""
    use_fake_telegram(monkeypatch, httpx.Response(200, json={"ok": True, "result": {"file_path": "photos/file_1.jpg"}}))
    download_answers: list[httpx.Response | Exception] = [httpx.ConnectError("no route"), httpx.Response(200, content=b"foto")]

    def flaky_get(url: str, timeout: float) -> httpx.Response:
        answer = download_answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(telegram_api.httpx, "get", flaky_get)

    assert download_file(telegram_settings(), "file-1") == b"foto"
