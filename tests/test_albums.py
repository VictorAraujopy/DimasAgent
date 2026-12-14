"""Tests for putting the photos of an album together, with Telegram's polls replaced by scripted answers."""

import pytest

from dimasagent.bot import albums
from dimasagent.bot.albums import ALBUM_WAIT_SECONDS, MAX_ALBUM_POLLS, grouped_by_album, with_rest_of_albums
from dimasagent.telegram.telegram_api import TelegramRequestError
from dimasagent.telegram.update_schema import IncomingMessage
from fake_settings import telegram_settings

ANA_CHAT = 111
BIA_CHAT = 222


def update(update_id: int, chat_id: int = ANA_CHAT, album_id: str | None = None) -> dict:
    """An update with a photo from a private chat, part of an album when album_id is given."""
    message: dict = {
        "chat": {"id": chat_id, "type": "private"},
        "from": {"id": chat_id, "first_name": "Ana"},
        "photo": [{"file_id": f"photo-{update_id}", "file_size": 1000}],
    }
    if album_id is not None:
        message["media_group_id"] = album_id
    return {"update_id": update_id, "message": message}


class ScriptedPolls:
    """Stands in for get_updates: hands out the prepared polls in order (empty when they run out) and keeps each request."""

    def __init__(self, polls: list[list[dict] | Exception]) -> None:
        self.polls = list(polls)
        self.requests: list[tuple[int | None, int]] = []

    def get_updates(self, settings: object, offset: int | None, wait_seconds: int) -> list[dict]:
        """Record the offset and the wait, then return the next prepared poll, or raise it."""
        self.requests.append((offset, wait_seconds))
        poll = self.polls.pop(0) if self.polls else []
        if isinstance(poll, Exception):
            raise poll
        return poll


def use_polls(monkeypatch: pytest.MonkeyPatch, polls: list[list[dict] | Exception]) -> ScriptedPolls:
    """Send this test's brief polls to the prepared answers."""
    scripted_polls = ScriptedPolls(polls)
    monkeypatch.setattr(albums, "get_updates", scripted_polls.get_updates)
    return scripted_polls


def test_a_message_outside_an_album_costs_no_extra_poll(monkeypatch: pytest.MonkeyPatch) -> None:
    """Text and single photos are answered at once, without waiting."""
    polls = use_polls(monkeypatch, [])

    received = with_rest_of_albums(telegram_settings(), [update(1)])

    assert [item["update_id"] for item in received] == [1]
    assert polls.requests == []


def test_an_album_split_across_polls_is_received_whole(monkeypatch: pytest.MonkeyPatch) -> None:
    """The long poll returned with the first photo; brief polls bring the rest, until one brings nothing."""
    polls = use_polls(monkeypatch, [[update(2, album_id="a"), update(3, album_id="a")], []])

    received = with_rest_of_albums(telegram_settings(), [update(1, album_id="a")])

    assert [item["update_id"] for item in received] == [1, 2, 3]
    assert polls.requests == [(2, ALBUM_WAIT_SECONDS), (4, ALBUM_WAIT_SECONDS)]


def test_a_whole_album_in_one_poll_still_waits_once_for_more(monkeypatch: pytest.MonkeyPatch) -> None:
    """Telegram never says how many photos an album has: one brief poll shows none is left."""
    polls = use_polls(monkeypatch, [[]])

    received = with_rest_of_albums(telegram_settings(), [update(1, album_id="a"), update(2, album_id="a")])

    assert len(received) == 2
    assert polls.requests == [(3, ALBUM_WAIT_SECONDS)]


def test_telegram_down_while_waiting_keeps_what_came(monkeypatch: pytest.MonkeyPatch) -> None:
    """The photos already received are answered; the rest, if any, come with the next long poll."""
    use_polls(monkeypatch, [TelegramRequestError("Telegram unreachable on getUpdates: ConnectError")])

    received = with_rest_of_albums(telegram_settings(), [update(1, album_id="a")])

    assert [item["update_id"] for item in received] == [1]


def test_the_waiting_ends_even_if_albums_keep_coming(monkeypatch: pytest.MonkeyPatch) -> None:
    """At most MAX_ALBUM_POLLS brief polls: an endless stream of albums cannot hold the bot."""
    polls = use_polls(monkeypatch, [[update(number, album_id=f"album-{number}")] for number in range(2, 30)])

    with_rest_of_albums(telegram_settings(), [update(1, album_id="album-1")])

    assert len(polls.requests) == MAX_ALBUM_POLLS


def message(chat_id: int, album_id: str | None, text: str) -> IncomingMessage:
    """A message read from an update, identified here by its text."""
    return IncomingMessage(chat_id=chat_id, is_private_chat=True, user_id=chat_id, user_name="", text=text, media_group_id=album_id)


def texts_of(groups: list[list[IncomingMessage]]) -> list[list[str]]:
    """The texts of each group, to compare groups at a glance."""
    return [[grouped_message.text for grouped_message in group] for group in groups]


def test_the_photos_of_an_album_go_together_and_other_messages_stay_alone() -> None:
    """Each group keeps the place of its first message; two albums of two chats never mix."""
    messages = [
        message(ANA_CHAT, None, "oi"),
        message(ANA_CHAT, "a", "foto 1"),
        message(BIA_CHAT, "b", "foto da Bia 1"),
        message(ANA_CHAT, "a", "foto 2"),
        message(BIA_CHAT, None, "texto da Bia"),
        message(BIA_CHAT, "b", "foto da Bia 2"),
    ]

    groups = grouped_by_album(messages)

    assert texts_of(groups) == [["oi"], ["foto 1", "foto 2"], ["foto da Bia 1", "foto da Bia 2"], ["texto da Bia"]]


def test_photos_and_files_sent_at_once_go_together_though_telegram_splits_them_in_two_albums() -> None:
    """Telegram never mixes photos and files in one album; the person still sent one thing, with one caption."""
    messages = [
        message(ANA_CHAT, "photos", "confere esses produtos e esses orçamentos"),
        message(ANA_CHAT, "photos", "foto 2"),
        message(ANA_CHAT, "files", "orcamento.pdf"),
        message(ANA_CHAT, "files", "pedido.pdf"),
    ]

    groups = grouped_by_album(messages)

    assert len(groups) == 1
    assert len(groups[0]) == 4


def test_two_quick_texts_are_still_answered_one_by_one() -> None:
    """Only albums are put together: two texts outside an album are two answers, as before."""
    groups = grouped_by_album([message(ANA_CHAT, None, "tem fita?"), message(ANA_CHAT, None, "e cabo?")])

    assert texts_of(groups) == [["tem fita?"], ["e cabo?"]]
