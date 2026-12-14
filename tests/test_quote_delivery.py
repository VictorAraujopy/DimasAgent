"""Tests for delivering the handed-over quotes: inbox file in, PDF and sources out, note in memory, marked delivered."""

import logging
from pathlib import Path

import pytest

from dimasagent.agent.memory import ConversationMemory
from dimasagent.quotes import quote_delivery
from dimasagent.quotes.quote_delivery import QuoteDelivery
from dimasagent.quotes.quote_messages import DELIVERY_NOTE
from dimasagent.quotes.quote_store import QuoteStore
from dimasagent.telegram.telegram_api import TelegramRequestError
from fake_quotes import RECIPIENT_CHAT_ID, FakeSender, invented_handoff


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
    """PDF with the delivery caption, then the sources; a note in memory; delivered, so the next loop sends nothing."""
    parts = DeliveryParts(tmp_path, FakeSender())
    parts.drop("<pedido-1@exemplo>")

    parts.delivery.deliver_waiting_quotes()
    parts.delivery.deliver_waiting_quotes()

    pdf_entry, sources_entry = parts.sender.sent
    assert pdf_entry[:2] == ("pdf", RECIPIENT_CHAT_ID)
    assert pdf_entry[2].startswith("AG-1 | Orçamento AG-1 · 2 itens · R$ 260,70\nPedido de ")
    assert sources_entry == ("sources", RECIPIENT_CHAT_ID, "AG-1")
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
    """Nothing is marked or remembered until the PDF really went out."""
    parts = DeliveryParts(tmp_path, FakeSender(pdf_failures=[TelegramRequestError("Telegram unreachable")]))
    parts.drop("<pedido-1@exemplo>")

    parts.delivery.deliver_waiting_quotes()
    assert parts.store.quotes_to_send() != []
    assert parts.memory.messages(RECIPIENT_CHAT_ID) == []

    parts.delivery.deliver_waiting_quotes()
    assert parts.store.quotes_to_send() == []
    assert [kind for kind, _, _ in parts.sender.sent] == ["pdf", "sources"]


def test_when_the_sources_fail_the_next_loop_sends_only_the_sources(tmp_path: Path) -> None:
    """A PDF already in the chat never comes again, and its note is kept once."""
    too_many_requests = TelegramRequestError("Telegram refused sendMessage (429): Too Many Requests")
    parts = DeliveryParts(tmp_path, FakeSender(sources_failures=[too_many_requests]))
    parts.drop("<pedido-1@exemplo>")

    parts.delivery.deliver_waiting_quotes()
    assert parts.store.delivered_quote(RECIPIENT_CHAT_ID, 1) is not None
    assert parts.store.quotes_to_send() != []

    parts.delivery.deliver_waiting_quotes()
    assert [kind for kind, _, _ in parts.sender.sent] == ["pdf", "sources"]
    assert parts.store.quotes_to_send() == []
    assert len(parts.memory.messages(RECIPIENT_CHAT_ID)) == 2


def test_a_quote_that_breaks_is_logged_and_the_next_one_still_goes(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A bug in one quote must not hold back the others."""
    caplog.set_level(logging.ERROR, logger=quote_delivery.__name__)
    parts = DeliveryParts(tmp_path, FakeSender(pdf_failures=[ValueError("bug")]))
    parts.drop("<pedido-1@exemplo>")
    parts.drop("<pedido-2@exemplo>")

    parts.delivery.deliver_waiting_quotes()

    assert "failed to deliver quote AG-1" in caplog.text
    assert [stored.number for stored in parts.store.quotes_to_send()] == [1]
    assert parts.sender.sent[0][2].startswith("AG-2 |")
