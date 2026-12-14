"""Albums: the photos and files a person sends together arrive as separate messages; here they become one thing to answer.

Telegram delivers each photo or file of an album as its own message, all with
the same media_group_id, and never says how many there are. It also never
mixes photos and files in one album: 2 photos and 2 PDFs sent at once become
two albums. Long polling returns as soon as the first message exists, so the
rest may come in the next poll. When a poll brings a message of an album, the
bot polls again, waiting at most ALBUM_WAIT_SECONDS, until a poll brings no
album message; then every album message of the same chat received in that
wait is put together, to be answered once. Nothing is kept from one turn of
the bot's loop to the next.
"""

import logging
import time

from dimasagent.settings import TelegramSettings
from dimasagent.telegram.telegram_api import TelegramRequestError, get_updates
from dimasagent.telegram.update_schema import IncomingMessage, belongs_to_album

LOGGER = logging.getLogger(__name__)

# The app sends an album in one go, so its messages exist at once; the wait only covers the long poll
# returning with the first one. Telegram takes whole seconds here.
ALBUM_WAIT_SECONDS = 2
# An album holds at most 10 messages, and each poll that goes on brings at least one.
MAX_ALBUM_POLLS = 10


def with_rest_of_albums(settings: TelegramSettings, updates: list[dict]) -> list[dict]:
    """Return the updates plus the rest of the albums they started, polling briefly until no album message comes."""
    received_updates = list(updates)
    last_poll = updates
    album_polls = 0
    started_at = time.monotonic()
    while any(belongs_to_album(update) for update in last_poll) and album_polls < MAX_ALBUM_POLLS:
        next_offset = received_updates[-1]["update_id"] + 1
        last_poll = poll_briefly(settings, next_offset)
        received_updates += last_poll
        album_polls += 1
    if album_polls:
        LOGGER.info("waited for the rest of an album: %d more polls, %.1f s", album_polls, time.monotonic() - started_at)
    return received_updates


def poll_briefly(settings: TelegramSettings, offset: int) -> list[dict]:
    """Ask for new updates, waiting at most ALBUM_WAIT_SECONDS; when Telegram fails, stop waiting with none."""
    try:
        return get_updates(settings, offset, ALBUM_WAIT_SECONDS)
    except TelegramRequestError as telegram_error:
        LOGGER.warning("could not poll for the rest of an album: %s", telegram_error)
        return []


def grouped_by_album(messages: list[IncomingMessage]) -> list[list[IncomingMessage]]:
    """Put together the album messages of each chat, in arrival order; a message outside an album stays alone."""
    groups: dict[tuple, list[IncomingMessage]] = {}
    for position, message in enumerate(messages):
        groups.setdefault(group_key(message, position), []).append(message)
    return list(groups.values())


def group_key(message: IncomingMessage, position: int) -> tuple:
    """Album messages of the same chat share a key, whatever their album; any other message gets one of its own."""
    if message.media_group_id is None:
        return ("alone", position)
    # Not the media_group_id: photos and files sent at once come as two albums, and the person sent one thing.
    return ("albums of chat", message.chat_id)
