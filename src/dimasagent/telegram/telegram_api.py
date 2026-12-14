"""Talk to the Telegram Bot API: wait for updates (long polling), send messages and files, download what people send.

Long polling: getUpdates stays open until a message arrives or POLL_TIMEOUT_SECONDS
pass, so the bot hears messages within a second without opening any port.
The bot token goes inside every URL (/bot<token>/method, and /file/bot<token>/path
for downloads), so no URL is ever put in an error: errors name only what failed.
main.py silences the httpx logger, which prints URLs.

A request whose connection never opened is tried again a few times: nothing
reached Telegram, so nothing is ever sent twice. A request that failed after
connecting is not, since Telegram may have done it already.
"""

import json
import logging
import time
from collections.abc import Callable
from typing import Any

import httpx

from dimasagent.settings import TelegramSettings

TELEGRAM_API_URL = "https://api.telegram.org"
TELEGRAM_FILE_URL = "https://api.telegram.org/file"
POLL_TIMEOUT_SECONDS = 50
# The HTTP timeout must outlast the long poll, or every quiet poll would end as an error.
REQUEST_TIMEOUT_SECONDS = POLL_TIMEOUT_SECONDS + 10
# Telegram refuses longer messages.
MAX_MESSAGE_LENGTH = 4096
ERROR_DESCRIPTION_PREVIEW_LENGTH = 200
# A file of a few MB downloads in seconds; this only ends a download that got stuck.
DOWNLOAD_TIMEOUT_SECONDS = 60
# Telegram refuses longer captions under a file.
MAX_CAPTION_LENGTH = 1024
# Covers a blip of the network or of the API (about 10 s plus the time each try takes to fail).
CONNECTION_ATTEMPTS = 3
SECONDS_BETWEEN_CONNECTION_ATTEMPTS = 5

LOGGER = logging.getLogger(__name__)


class TelegramRequestError(RuntimeError):
    """Telegram did not do what was asked; the message never carries the bot token."""


class TelegramConnectionError(TelegramRequestError):
    """The connection to Telegram never opened, so the request did not reach it."""


def get_bot_username(settings: TelegramSettings) -> str:
    """Return the bot's @username, which also proves the token works."""
    bot = call(settings, "getMe", {})
    return bot["username"]


def get_updates(settings: TelegramSettings, offset: int | None, wait_seconds: int = POLL_TIMEOUT_SECONDS) -> list[dict]:
    """Wait up to wait_seconds for new messages; passing an offset confirms every update before it, so they never come again."""
    payload: dict = {"timeout": wait_seconds, "allowed_updates": ["message"]}
    if offset is not None:
        payload["offset"] = offset
    return call(settings, "getUpdates", payload)


def send_message(settings: TelegramSettings, chat_id: int, text: str) -> None:
    """Send a text, in several messages when it is longer than Telegram allows."""
    for piece in split_text(text, MAX_MESSAGE_LENGTH):
        call(settings, "sendMessage", {"chat_id": chat_id, "text": piece})


def send_typing(settings: TelegramSettings, chat_id: int) -> None:
    """Show "typing..." in the chat while the answer is being prepared."""
    call(settings, "sendChatAction", {"chat_id": chat_id, "action": "typing"})


def send_document(settings: TelegramSettings, chat_id: int, file_name: str, file_content: bytes, caption: str) -> None:
    """Send a file to the chat, with a short caption under it."""
    form_fields = {"chat_id": str(chat_id), "caption": caption[:MAX_CAPTION_LENGTH]}
    call_with_file(settings, "sendDocument", form_fields, {"document": (file_name, file_content)})


def send_document_with_html_caption(
    settings: TelegramSettings, chat_id: int, file_name: str, file_content: bytes, caption_html: str
) -> None:
    """Send a file under a caption with HTML formatting (links behind words); the caller escapes outside text and keeps it short."""
    # Never cut here: a cut could split a tag, and Telegram refuses broken HTML.
    form_fields = {"chat_id": str(chat_id), "caption": caption_html, "parse_mode": "HTML"}
    call_with_file(settings, "sendDocument", form_fields, {"document": (file_name, file_content)})


def send_documents_with_html_caption(
    settings: TelegramSettings, chat_id: int, documents: list[tuple[str, bytes]], caption_html: str
) -> None:
    """Send 2 to 10 files, each a (name, content) pair, as one message, under one caption with HTML formatting."""
    attach_names = [f"document{index}" for index in range(len(documents))]
    media = [{"type": "document", "media": f"attach://{attach_name}"} for attach_name in attach_names]
    # On the last file the caption shows under the whole group, as Telegram's apps place a comment sent with files.
    # Never cut here: a cut could split a tag, and Telegram refuses broken HTML.
    media[-1].update({"caption": caption_html, "parse_mode": "HTML"})
    form_fields = {"chat_id": str(chat_id), "media": json.dumps(media)}
    files = dict(zip(attach_names, documents, strict=True))
    call_with_file(settings, "sendMediaGroup", form_fields, files)


def download_file(settings: TelegramSettings, file_id: str) -> bytes:
    """Download a file a person sent: ask Telegram where it is kept, then fetch it."""
    file_info = call(settings, "getFile", {"file_id": file_id})
    url = f"{TELEGRAM_FILE_URL}/bot{settings.bot_token.get_secret_value()}/{file_info['file_path']}"
    response = with_connection_retries("a file download", lambda: httpx.get(url, timeout=DOWNLOAD_TIMEOUT_SECONDS))
    if response.is_error:
        raise TelegramRequestError(f"Telegram answered a file download with {response.status_code}")
    return response.content


def split_text(text: str, max_length: int) -> list[str]:
    """Cut a text into pieces no longer than max_length, at a line break when there is one."""
    pieces: list[str] = []
    remaining_text = text
    while len(remaining_text) > max_length:
        cut_at = remaining_text.rfind("\n", 0, max_length)
        if cut_at <= 0:
            cut_at = max_length
        pieces.append(remaining_text[:cut_at])
        remaining_text = remaining_text[cut_at:].lstrip("\n")
    pieces.append(remaining_text)
    return pieces


def call(settings: TelegramSettings, method: str, payload: dict) -> Any:
    """Call one Bot API method with a JSON payload and return its result, whose shape depends on the method."""
    url = method_url(settings, method)
    response = with_connection_retries(method, lambda: httpx.post(url, json=payload, timeout=REQUEST_TIMEOUT_SECONDS))
    return result_of(method, response)


def call_with_file(settings: TelegramSettings, method: str, form_fields: dict[str, str], files: dict[str, tuple[str, bytes]]) -> Any:
    """Call one Bot API method that uploads a file: the fields and the file go as a multipart form, not as JSON."""
    url = method_url(settings, method)
    response = with_connection_retries(
        method, lambda: httpx.post(url, data=form_fields, files=files, timeout=REQUEST_TIMEOUT_SECONDS)
    )
    return result_of(method, response)


def with_connection_retries(request_name: str, send_request: Callable[[], httpx.Response]) -> httpx.Response:
    """Send a request, trying again while the connection does not open; the last failure is raised."""
    for attempt in range(1, CONNECTION_ATTEMPTS):
        try:
            return send_once(request_name, send_request)
        except TelegramConnectionError as connection_error:
            LOGGER.warning(
                "%s (attempt %d of %d); trying again in %d s",
                connection_error, attempt, CONNECTION_ATTEMPTS, SECONDS_BETWEEN_CONNECTION_ATTEMPTS,
            )
            time.sleep(SECONDS_BETWEEN_CONNECTION_ATTEMPTS)
    return send_once(request_name, send_request)


def send_once(request_name: str, send_request: Callable[[], httpx.Response]) -> httpx.Response:
    """Send the request once, turning a network failure into an error that names only the request and how long it took."""
    started_at = time.monotonic()
    try:
        return send_request()
    # from None in both: the original exception may carry the URL, and the URL carries the token.
    except (httpx.ConnectError, httpx.ConnectTimeout) as connection_error:
        seconds_taken = time.monotonic() - started_at
        failure = f"Telegram unreachable on {request_name}: {type(connection_error).__name__} after {seconds_taken:.1f} s"
        raise TelegramConnectionError(failure) from None
    except httpx.HTTPError as network_error:
        raise TelegramRequestError(f"Telegram unreachable on {request_name}: {type(network_error).__name__}") from None


def method_url(settings: TelegramSettings, method: str) -> str:
    """Return the URL of one Bot API method; it carries the bot token, so it never goes into a log or an error."""
    return f"{TELEGRAM_API_URL}/bot{settings.bot_token.get_secret_value()}/{method}"


def result_of(method: str, response: httpx.Response) -> Any:
    """Return the result of a Bot API answer, or raise when Telegram refused the call."""
    try:
        answer = response.json()
    except ValueError:
        raise TelegramRequestError(f"Telegram answered {method} with {response.status_code} and no JSON") from None
    if not answer.get("ok"):
        description = str(answer.get("description", ""))[:ERROR_DESCRIPTION_PREVIEW_LENGTH]
        raise TelegramRequestError(f"Telegram refused {method} ({response.status_code}): {description}")
    return answer["result"]
