"""Tests for delivering the handed-over quotes: inbox file in, one message out, note in memory, marked delivered."""

import logging
from datetime import timedelta
from pathlib import Path

import pytest

from dimasagent.agent.memory import ConversationMemory, current_utc_time
from dimasagent.quotes import quote_delivery
from dimasagent.quotes.quote_delivery import QuoteDelivery
from dimasagent.quotes.quote_messages import DELIVERY_NOTE, OVERDUE_REQUEST_NOTE
from dimasagent.quotes.quote_store import QuoteStore
from dimasagent.telegram.telegram_api import TelegramRequestError
from fake_quotes import CHAT_REQUEST_ID, OTHER_CHAT_ID, RECIPIENT_CHAT_ID, FakeSender, invented_chat_handoff, invented_handoff


class DeliveryParts:
    """A delivery in the test's own folder, with its inbox, store, memory and recording sender at hand."""

    def __init__(self, tmp_path: Path, sender: FakeSender) -> None:
        self.inbox_folder = tmp_path / "quote_inbox"
        self.store = QuoteStore(tmp_path / "quotes.db")
        self.memory = ConversationMemory(tmp_path / "memory.db", token_limit=10_000)
        self.sender = sender
        self.delivery = QuoteDelivery(self.store, sender, self.memory, RECIPIENT_CHAT_ID, self.inbox_folder)

    def drop(self, message_id: str) -> None:
        """Drop a quote file in the inbox, the way BudgetAgent does."""
        (self.inbox_folder / f"{message_id.strip('<>')}.json").write_text(invented_handoff(message_id).model_dump_json())


def test_a_dropped_quote_reaches_the_chat_and_its_memory_once(tmp_path: Path) -> None:
    """One message for the quote; a note in memory; delivered, so the next loop sends nothing."""
    parts = DeliveryParts(tmp_path, FakeSender())
    parts.drop("<pedido-1@exemplo>")

    parts.delivery.deliver_waiting_quotes()
    parts.delivery.deliver_waiting_quotes()

    assert parts.sender.sent == [("delivery", RECIPIENT_CHAT_ID, "AG-1")]
    assert parts.memory.messages(RECIPIENT_CHAT_ID)[0] == {"role": "user", "content": DELIVERY_NOTE}
    assert parts.store.quotes_to_send() == []
    assert list(parts.inbox_folder.iterdir()) == []


def test_the_note_is_found_by_the_history_search(tmp_path: Path) -> None:
    """Days later, "o orçamento AG-1" is still found in the chat's history."""
    parts = DeliveryParts(tmp_path, FakeSender())
    parts.drop("<pedido-1@exemplo>")

    parts.delivery.deliver_waiting_quotes()

    [found_turn] = parts.memory.search(RECIPIENT_CHAT_ID, "orçamento AG-1")
    assert found_turn.answer.startswith("Te mandei o orçamento AG-1")


def test_when_telegram_fails_the_quote_waits_for_the_next_loop(tmp_path: Path) -> None:
    """Nothing is marked or remembered until the message really went out; then it goes whole."""
    parts = DeliveryParts(tmp_path, FakeSender(delivery_failures=[TelegramRequestError("Telegram unreachable")]))
    parts.drop("<pedido-1@exemplo>")

    parts.delivery.deliver_waiting_quotes()
    assert parts.store.quotes_to_send() != []
    assert parts.memory.messages(RECIPIENT_CHAT_ID) == []

    parts.delivery.deliver_waiting_quotes()
    assert parts.store.quotes_to_send() == []
    assert parts.sender.sent == [("delivery", RECIPIENT_CHAT_ID, "AG-1")]


def test_a_quote_that_breaks_is_logged_and_the_next_one_still_goes(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A bug in one quote must not hold back the others."""
    caplog.set_level(logging.ERROR, logger=quote_delivery.__name__)
    parts = DeliveryParts(tmp_path, FakeSender(delivery_failures=[ValueError("bug")]))
    parts.drop("<pedido-1@exemplo>")
    parts.drop("<pedido-2@exemplo>")

    parts.delivery.deliver_waiting_quotes()

    assert "failed to deliver quote AG-1" in caplog.text
    assert [stored.number for stored in parts.store.quotes_to_send()] == [1]
    assert parts.sender.sent == [("delivery", RECIPIENT_CHAT_ID, "AG-2")]


def test_a_chat_request_without_a_quote_in_time_is_told_once_and_a_late_quote_still_goes(tmp_path: Path) -> None:
    """BudgetAgent failed or is down: the chat hears it once, and its memory knows; a quote that comes later is delivered."""
    parts = DeliveryParts(tmp_path, FakeSender())
    parts.store.add_chat_request(CHAT_REQUEST_ID, OTHER_CHAT_ID)
    parts.store.clock = lambda: current_utc_time() + quote_delivery.CHAT_REQUEST_LONGEST_WAIT + timedelta(minutes=1)

    parts.delivery.deliver_waiting_quotes()
    parts.delivery.deliver_waiting_quotes()

    [(kind, chat_id, text)] = parts.sender.sent
    assert (kind, chat_id) == ("text", OTHER_CHAT_ID)
    assert text.startswith("O orçamento que você pediu em")
    assert parts.memory.messages(OTHER_CHAT_ID)[0] == {"role": "user", "content": OVERDUE_REQUEST_NOTE}
    (parts.inbox_folder / "quote-chat.json").write_text(invented_chat_handoff().model_dump_json())
    parts.delivery.deliver_waiting_quotes()
    assert parts.sender.sent[-1] == ("delivery", OTHER_CHAT_ID, "AG-1")
