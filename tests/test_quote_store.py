"""Tests for keeping the handed-over quotes and their revisions, in a fresh file of each test."""

import sqlite3
import stat
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from dimasagent.quotes.quote_store import KEEP_QUOTES_FOR, QuoteStore, UnknownChatRequestError
from fake_quotes import (
    CHAT_REQUEST_ID,
    OTHER_CHAT_ID,
    RECIPIENT_CHAT_ID,
    bling_line,
    invented_chat_handoff,
    invented_handoff,
    invented_quote,
)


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


def test_a_delivered_quote_is_no_longer_to_send(tmp_path: Path) -> None:
    """Its message reached the chat: the next loop leaves it alone."""
    store = store_in(tmp_path)
    quote_number = store.add(invented_handoff(), RECIPIENT_CHAT_ID)
    assert [stored.number for stored in store.quotes_to_send()] == [quote_number]

    store.mark_delivered(quote_number)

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


# The table as it was before chat requests, unused column and all: a production file looks like this.
OLD_QUOTES_TABLE = """
CREATE TABLE quotes (
    quote_number INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id TEXT NOT NULL UNIQUE,
    subject TEXT NOT NULL,
    sent_at TEXT NOT NULL,
    gmail_link TEXT NOT NULL,
    chat_id INTEGER NOT NULL,
    received_at TEXT NOT NULL,
    delivered_at TEXT,
    sources_sent_at TEXT
);
CREATE TABLE revisions (
    quote_number INTEGER NOT NULL REFERENCES quotes (quote_number),
    revision INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    quote_json TEXT NOT NULL,
    changes_text TEXT NOT NULL,
    PRIMARY KEY (quote_number, revision)
);
"""


def old_file_with_quotes(quotes_file: Path, message_ids: list[str]) -> None:
    """Write a file from before chat requests, with one delivered quote per Message-ID, numbered from 1."""
    quotes_file.parent.mkdir(parents=True)
    connection = sqlite3.connect(quotes_file)
    connection.executescript(OLD_QUOTES_TABLE)
    quote_json = invented_quote().model_dump_json()
    with connection:
        for message_id in message_ids:
            cursor = connection.execute(
                "INSERT INTO quotes (message_id, subject, sent_at, gmail_link, chat_id, received_at, delivered_at) "
                "VALUES (?, 'Cotação', '2026-12-13T17:02:00+00:00', 'https://mail.google.com/x', ?, '2026-12-14T09:00:00+00:00', "
                "'2026-12-14T09:01:00+00:00')",
                (message_id, RECIPIENT_CHAT_ID),
            )
            connection.execute(
                "INSERT INTO revisions VALUES (?, 1, '2026-12-14T09:00:00+00:00', ?, '')", (cursor.lastrowid, quote_json)
            )
    connection.close()


def test_an_old_file_keeps_every_quote_and_never_gives_a_deleted_number_again(tmp_path: Path) -> None:
    """The upgrade rebuilds the table: AG-1 and AG-2 stay as they were, and AG-3, deleted, is never given again."""
    quotes_file = tmp_path / "quotes" / "quotes.db"
    old_file_with_quotes(quotes_file, ["<pedido-1@exemplo>", "<pedido-2@exemplo>", "<pedido-3@exemplo>"])
    connection = sqlite3.connect(quotes_file)
    with connection:
        connection.execute("DELETE FROM revisions WHERE quote_number = 3")
        connection.execute("DELETE FROM quotes WHERE quote_number = 3")
    connection.close()

    store = QuoteStore(quotes_file, FakeClock())

    kept = store.delivered_quotes(RECIPIENT_CHAT_ID)
    assert [(stored.number, stored.email.message_id, stored.quote) for stored in kept] == [
        (2, "<pedido-2@exemplo>", invented_quote()),
        (1, "<pedido-1@exemplo>", invented_quote()),
    ]
    assert store.add(invented_handoff("<pedido-4@exemplo>"), RECIPIENT_CHAT_ID) == 4
    store.add_chat_request(CHAT_REQUEST_ID, OTHER_CHAT_ID)
    assert store.add(invented_chat_handoff(), RECIPIENT_CHAT_ID) == 5
    assert QuoteStore(quotes_file, FakeClock()).add(invented_handoff("<pedido-6@exemplo>"), RECIPIENT_CHAT_ID) == 6


def test_a_chat_quote_goes_back_to_the_chat_that_asked(tmp_path: Path) -> None:
    """The e-mail recipient's chat is for e-mails; a request typed in a chat gets its quote there."""
    store = store_in(tmp_path)
    store.add_chat_request(CHAT_REQUEST_ID, OTHER_CHAT_ID)

    quote_number = store.add(invented_chat_handoff(), RECIPIENT_CHAT_ID)

    [stored] = store.quotes_to_send()
    assert (stored.number, stored.chat_id, stored.email) == (quote_number, OTHER_CHAT_ID, None)
    assert stored.chat_request.request_id == CHAT_REQUEST_ID
    assert stored.asked_at == FakeClock().now
    assert store.add(invented_chat_handoff(), RECIPIENT_CHAT_ID) is None


def test_a_quote_for_a_chat_request_never_made_here_is_refused(tmp_path: Path) -> None:
    """Only Dimas makes chat requests: a quote answering an unknown one goes to no chat."""
    store = store_in(tmp_path)

    with pytest.raises(UnknownChatRequestError):
        store.add(invented_chat_handoff(), RECIPIENT_CHAT_ID)
    assert store.quotes_to_send() == []


def test_a_chat_request_is_overdue_after_the_wait_until_its_quote_comes_or_the_chat_is_told(tmp_path: Path) -> None:
    """Overdue once the wait is over; never again after its quote came, or after the chat was told."""
    clock = FakeClock()
    store = store_in(tmp_path, clock)
    store.add_chat_request(CHAT_REQUEST_ID, OTHER_CHAT_ID)
    store.add_chat_request("f" * 32, RECIPIENT_CHAT_ID)
    longest_wait = timedelta(minutes=15)

    clock.now += timedelta(minutes=14)
    assert store.overdue_chat_requests(longest_wait) == []
    clock.now += timedelta(minutes=2)
    assert [request.request_id for request in store.overdue_chat_requests(longest_wait)] == [CHAT_REQUEST_ID, "f" * 32]

    store.add(invented_chat_handoff(), RECIPIENT_CHAT_ID)
    store.mark_told_failed("f" * 32)
    assert store.overdue_chat_requests(longest_wait) == []
