"""Tests for keeping the handed-over quotes and their revisions, in a fresh file of each test."""

import stat
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from dimasagent.quotes.quote_store import KEEP_QUOTES_FOR, QuoteStore
from fake_quotes import OTHER_CHAT_ID, RECIPIENT_CHAT_ID, bling_line, invented_handoff, invented_quote


class FakeClock:
    """A clock that stays still until a test moves it."""

    def __init__(self) -> None:
        self.now = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        """Return the time the test set."""
        return self.now


def store_in(tmp_path: Path, clock: FakeClock | None = None) -> QuoteStore:
    """A store in a fresh file of the test."""
    return QuoteStore(tmp_path / "quotes" / "quotes.db", clock or FakeClock())


def test_quotes_are_numbered_in_order_of_arrival_as_their_first_revision(tmp_path: Path) -> None:
    """Each e-mail's quote gets the next number and waits to be delivered."""
    store = store_in(tmp_path)

    first_number = store.add(invented_handoff("<pedido-1@exemplo>"), RECIPIENT_CHAT_ID)
    second_number = store.add(invented_handoff("<pedido-2@exemplo>"), RECIPIENT_CHAT_ID)

    waiting = store.quotes_to_send()
    assert (first_number, second_number) == (1, 2)
    assert [(stored.number, stored.revision, stored.chat_id) for stored in waiting] == [(1, 1, 111), (2, 1, 111)]
    assert waiting[0].quote == invented_quote()
    assert waiting[0].email.message_id == "<pedido-1@exemplo>"


def test_the_same_email_is_stored_once(tmp_path: Path) -> None:
    """A file handed over twice (BudgetAgent ran again, or Dimas stopped before deleting it) makes no second quote."""
    store = store_in(tmp_path)
    store.add(invented_handoff("<pedido-1@exemplo>"), RECIPIENT_CHAT_ID)

    assert store.add(invented_handoff("<pedido-1@exemplo>"), RECIPIENT_CHAT_ID) is None
    assert len(store.quotes_to_send()) == 1


def test_a_quote_is_read_only_after_delivery_and_only_in_its_chat(tmp_path: Path) -> None:
    """The tools must not see a quote the person never got, nor another chat's quote."""
    store = store_in(tmp_path)
    quote_number = store.add(invented_handoff(), RECIPIENT_CHAT_ID)
    assert store.delivered_quote(RECIPIENT_CHAT_ID, quote_number) is None

    store.mark_delivered(quote_number)

    assert store.delivered_quote(RECIPIENT_CHAT_ID, quote_number).number == quote_number
    assert store.delivered_quote(OTHER_CHAT_ID, quote_number) is None
    assert store.delivered_quotes(OTHER_CHAT_ID) == []


def test_a_delivered_quote_is_still_to_send_until_its_sources_go(tmp_path: Path) -> None:
    """Delivered once the PDF went, so the tools see it; the sources may still be missing."""
    store = store_in(tmp_path)
    quote_number = store.add(invented_handoff(), RECIPIENT_CHAT_ID)
    assert [stored.delivered for stored in store.quotes_to_send()] == [False]

    store.mark_delivered(quote_number)
    assert [stored.delivered for stored in store.quotes_to_send()] == [True]

    store.mark_sources_sent(quote_number)
    assert store.quotes_to_send() == []


def test_delivered_quotes_come_newest_first(tmp_path: Path) -> None:
    """The newest quote is the one meant when the person says "o orçamento"."""
    store = store_in(tmp_path)
    for message_id in ["<pedido-1@exemplo>", "<pedido-2@exemplo>"]:
        store.mark_delivered(store.add(invented_handoff(message_id), RECIPIENT_CHAT_ID))

    assert [stored.number for stored in store.delivered_quotes(RECIPIENT_CHAT_ID)] == [2, 1]


def test_a_revision_becomes_the_current_one_and_the_older_ones_stay(tmp_path: Path) -> None:
    """A change never loses what the quote was before."""
    store = store_in(tmp_path)
    quote_number = store.add(invented_handoff(), RECIPIENT_CHAT_ID)
    store.mark_delivered(quote_number)
    changed_quote = invented_quote(lines=[bling_line()])

    new_revision = store.add_revision(quote_number, changed_quote, "- linha 2: tirada do orçamento")

    current = store.delivered_quote(RECIPIENT_CHAT_ID, quote_number)
    original = store.delivered_quote(RECIPIENT_CHAT_ID, quote_number, revision=1)
    assert new_revision == 2
    assert (current.revision, current.quote.items_total) == (2, Decimal("189.00"))
    assert (original.revision, original.quote.items_total) == (1, Decimal("260.70"))
    assert store.delivered_quote(RECIPIENT_CHAT_ID, quote_number, revision=3) is None


def test_quotes_older_than_kept_are_deleted_with_their_revisions(tmp_path: Path) -> None:
    """Quotes carry customer data: none is kept longer than a year."""
    clock = FakeClock()
    store = store_in(tmp_path, clock)
    old_number = store.add(invented_handoff("<pedido-antigo@exemplo>"), RECIPIENT_CHAT_ID)
    store.add_revision(old_number, invented_quote(), "- nada")
    clock.now += KEEP_QUOTES_FOR + timedelta(days=1)

    new_number = store.add(invented_handoff("<pedido-novo@exemplo>"), RECIPIENT_CHAT_ID)

    assert [stored.number for stored in store.quotes_to_send()] == [new_number]
    (old_revision_count,) = store.connection.execute(
        "SELECT COUNT(*) FROM revisions WHERE quote_number = ?", (old_number,)
    ).fetchone()
    assert old_revision_count == 0


def test_the_file_is_readable_by_its_owner_only(tmp_path: Path) -> None:
    """The quotes carry the customer's e-mail, CNPJ and address."""
    store_in(tmp_path)

    assert stat.S_IMODE((tmp_path / "quotes" / "quotes.db").stat().st_mode) == 0o600
