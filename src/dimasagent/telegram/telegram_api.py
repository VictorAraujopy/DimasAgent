"""Talk to the Telegram Bot API: wait for updates (long polling), send messages and files, download what people send.

Long polling: getUpdates stays open until a message arrives or POLL_TIMEOUT_SECONDS
pass, so the bot hears messages within a second without opening any port.
The bot token goes inside every URL (/bot<token>/method, and /file/bot<token>/path
for downloads), so no URL is ever put in an error: errors name only what failed.
main.py silences the httpx logger, which prints URLs.
"""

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


class TelegramRequestError(RuntimeError):
    """Telegram did not do what was asked; the message never carries the bot token."""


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


def download_file(settings: TelegramSettings, file_id: str) -> bytes:
    """Download a file a person sent: ask Telegram where it is kept, then fetch it."""
    file_info = call(settings, "getFile", {"file_id": file_id})
    url = f"{TELEGRAM_FILE_URL}/bot{settings.bot_token.get_secret_value()}/{file_info['file_path']}"
    try:
        response = httpx.get(url, timeout=DOWNLOAD_TIMEOUT_SECONDS)
    except httpx.HTTPError as network_error:
        # from None: the original exception may carry the URL, and the URL carries the token.
        raise TelegramRequestError(f"Telegram unreachable on a file download: {type(network_error).__name__}") from None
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
    try:
        response = httpx.post(method_url(settings, method), json=payload, timeout=REQUEST_TIMEOUT_SECONDS)
    except httpx.HTTPError as network_error:
        # from None: the original exception may carry the URL, and the URL carries the token.
        raise TelegramRequestError(f"Telegram unreachable on {method}: {type(network_error).__name__}") from None
    return result_of(method, response)


def call_with_file(settings: TelegramSettings, method: str, form_fields: dict[str, str], files: dict[str, tuple[str, bytes]]) -> Any:
    """Call one Bot API method that uploads a file: the fields and the file go as a multipart form, not as JSON."""
    try:
        response = httpx.post(method_url(settings, method), data=form_fields, files=files, timeout=REQUEST_TIMEOUT_SECONDS)
    except httpx.HTTPError as network_error:
        # from None: the original exception may carry the URL, and the URL carries the token.
        raise TelegramRequestError(f"Telegram unreachable on {method}: {type(network_error).__name__}") from None
    return result_of(method, response)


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
