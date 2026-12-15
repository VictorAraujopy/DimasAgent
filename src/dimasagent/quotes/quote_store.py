"""Every quote BudgetAgent handed over, and each revision the owner asked for, kept in a SQLite file.

A quote is numbered when it arrives, AG-1, AG-2..., in a sequence that never
gives a number twice, even after old quotes are deleted: a number already sent
in a PDF always means the same quote. A quote answers a customer's e-mail, and
goes to the recipient's chat, or a request typed in a chat (build_quote), and
goes back to that chat: the request is recorded here when it is made, so a
quote for a request never made here is refused. The e-mail's Message-ID and
the request's id are unique, so the same request handed over twice is stored
once. Each change makes a new revision and keeps the old ones. The PDF is not kept: it is printed again from the quote
in under a second, and keeping both would be the same data in two places.
Quotes carry customer data, so the file is readable by this user only and a
quote older than KEEP_QUOTES_FOR is deleted, revisions and all.
"""

import sqlite3
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from dimasagent.agent.memory import current_utc_time, stored_time
from dimasagent.quotes.handoff_schema import EmailReference, QuoteHandoff
from dimasagent.quotes.quote_schema import Quote

# Same relative path on the Mac and in the container, which mounts data/ at the same place.
QUOTES_FILE = Path("data/quotes/quotes.db")
KEEP_QUOTES_FOR = timedelta(days=365)
FIRST_REVISION = 1
# Kept in the file's user_version. 1: a quote may answer a chat request, so its e-mail columns may be empty.
DATABASE_VERSION = 1

# AUTOINCREMENT: SQLite then never gives a deleted quote's number again.
QUOTES_TABLE_COLUMNS = """
    quote_number INTEGER PRIMARY KEY AUTOINCREMENT,
    -- An e-mail's quote fills the four e-mail columns; a chat request's quote fills chat_request_id instead.
    message_id TEXT UNIQUE,
    subject TEXT,
    sent_at TEXT,
    gmail_link TEXT,
    chat_request_id TEXT UNIQUE REFERENCES chat_requests (request_id),
    chat_id INTEGER NOT NULL,
    received_at TEXT NOT NULL,
    delivered_at TEXT,
    CHECK ((message_id IS NULL) <> (chat_request_id IS NULL))
"""
TABLES = f"""
CREATE TABLE IF NOT EXISTS chat_requests (
    request_id TEXT PRIMARY KEY,
    chat_id INTEGER NOT NULL,
    requested_at TEXT NOT NULL,
    -- When the chat was told the quote did not come; set once, so it is told once.
    told_failed_at TEXT
);

CREATE TABLE IF NOT EXISTS quotes ({QUOTES_TABLE_COLUMNS});

CREATE TABLE IF NOT EXISTS revisions (
    quote_number INTEGER NOT NULL REFERENCES quotes (quote_number),
    revision INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    quote_json TEXT NOT NULL,
    changes_text TEXT NOT NULL,
    PRIMARY KEY (quote_number, revision)
);
"""
# SQLite cannot make a column optional in place: the table from before chat requests is copied into a new one,
# numbers and all, and the sequence of numbers is carried over, so a deleted quote's number is still never reused.
REBUILD_OLD_QUOTES_TABLE = f"""
BEGIN;
CREATE TEMP TABLE kept_sequence AS SELECT seq FROM sqlite_sequence WHERE name = 'quotes';
CREATE TABLE new_quotes ({QUOTES_TABLE_COLUMNS});
INSERT INTO new_quotes (quote_number, message_id, subject, sent_at, gmail_link, chat_id, received_at, delivered_at)
    SELECT quote_number, message_id, subject, sent_at, gmail_link, chat_id, received_at, delivered_at FROM quotes;
DROP TABLE quotes;
ALTER TABLE new_quotes RENAME TO quotes;
DELETE FROM sqlite_sequence WHERE name = 'quotes';
INSERT INTO sqlite_sequence (name, seq) SELECT 'quotes', seq FROM kept_sequence;
DROP TABLE kept_sequence;
COMMIT;
"""
SELECT_STORED_QUOTES = """
SELECT quotes.quote_number, quotes.message_id, quotes.subject, quotes.sent_at, quotes.gmail_link,
       quotes.chat_request_id, chat_requests.requested_at, quotes.chat_id, revisions.revision, revisions.quote_json
FROM quotes JOIN revisions ON revisions.quote_number = quotes.quote_number
LEFT JOIN chat_requests ON chat_requests.request_id = quotes.chat_request_id
"""
LATEST_REVISION_ONLY = (
    "revisions.revision = (SELECT MAX(revision) FROM revisions AS newer WHERE newer.quote_number = quotes.quote_number)"
)


class UnknownChatRequestError(LookupError):
    """A quote came for a chat request that was never made here."""


class ChatRequestRecord(BaseModel):
    """A quote request typed in a chat: its id, the chat that made it and when."""

    model_config = ConfigDict(frozen=True)

    request_id: str
    chat_id: int
    requested_at: datetime


class StoredQuote(BaseModel):
    """One revision of a stored quote, with its number, what it answers and the chat it goes to."""

    model_config = ConfigDict(frozen=True)

    number: int
    # Exactly one of the two: the e-mail the quote answers, or the request typed in a chat.
    email: EmailReference | None
    chat_request: ChatRequestRecord | None
    chat_id: int
    revision: int
    quote: Quote

    @property
    def asked_at(self) -> datetime:
        """Return when the quote was asked for: the e-mail's date, or the chat request's."""
        if self.email is not None:
            return self.email.sent_at
        return self.chat_request.requested_at


class QuoteStore:
    """Every quote and its revisions, in one SQLite file."""

    def __init__(self, quotes_file: Path, clock: Callable[[], datetime] = current_utc_time) -> None:
        """Open the file, created with its tables the first time, readable by this user only."""
        quotes_file.parent.mkdir(parents=True, exist_ok=True)
        quotes_file.touch(mode=0o600, exist_ok=True)
        self.connection = sqlite3.connect(quotes_file)
        upgrade_old_database(self.connection)
        self.connection.executescript(TABLES)
        self.clock = clock

    def add(self, handoff: QuoteHandoff, recipient_chat_id: int) -> int | None:
        """Store a handed-over quote as its first revision; return its number, or None when its request was stored before."""
        if handoff.email is not None:
            return self.add_email_quote(handoff.email, handoff.quote, recipient_chat_id)
        return self.add_chat_quote(handoff.chat_request_id, handoff.quote)

    def add_email_quote(self, email: EmailReference, quote: Quote, recipient_chat_id: int) -> int | None:
        """Store the quote of a customer's e-mail, for the recipient's chat; None when the e-mail has a quote already."""
        if self.has_email(email.message_id):
            return None
        now = stored_time(self.clock())
        with self.connection:
            cursor = self.connection.execute(
                "INSERT INTO quotes (message_id, subject, sent_at, gmail_link, chat_id, received_at) VALUES (?, ?, ?, ?, ?, ?)",
                (email.message_id, email.subject, email.sent_at.isoformat(), email.gmail_link, recipient_chat_id, now),
            )
            self.insert_first_revision(cursor.lastrowid, quote, now)
        return cursor.lastrowid

    def add_chat_quote(self, request_id: str, quote: Quote) -> int | None:
        """Store the quote of a request typed in a chat, for that chat; None when the request has a quote already."""
        chat_request = self.chat_request(request_id)
        if chat_request is None:
            raise UnknownChatRequestError(f"no chat request {request_id} was made here")
        if self.has_chat_quote(request_id):
            return None
        now = stored_time(self.clock())
        with self.connection:
            cursor = self.connection.execute(
                "INSERT INTO quotes (chat_request_id, chat_id, received_at) VALUES (?, ?, ?)",
                (request_id, chat_request.chat_id, now),
            )
            self.insert_first_revision(cursor.lastrowid, quote, now)
        return cursor.lastrowid

    def insert_first_revision(self, quote_number: int, quote: Quote, created_at: str) -> None:
        """Save a new quote as its first revision and delete the quotes kept too long, inside the caller's transaction."""
        self.insert_revision(quote_number, FIRST_REVISION, quote, changes_text="", created_at=created_at)
        self.delete_quotes_older_than_kept()

    def add_chat_request(self, request_id: str, chat_id: int) -> None:
        """Record a quote request made in this chat, so its quote goes back there when it arrives."""
        with self.connection:
            self.connection.execute(
                "INSERT INTO chat_requests (request_id, chat_id, requested_at) VALUES (?, ?, ?)",
                (request_id, chat_id, stored_time(self.clock())),
            )

    def chat_request(self, request_id: str) -> ChatRequestRecord | None:
        """Return the chat request with this id, or None when it was never made here."""
        row = self.connection.execute(
            "SELECT request_id, chat_id, requested_at FROM chat_requests WHERE request_id = ?", (request_id,)
        ).fetchone()
        return chat_request_from(row) if row else None

    def overdue_chat_requests(self, longest_wait: timedelta) -> list[ChatRequestRecord]:
        """Return the chat requests still without a quote after longest_wait and not told so yet, oldest first."""
        latest_on_time = stored_time(self.clock() - longest_wait)
        rows = self.connection.execute(
            "SELECT request_id, chat_id, requested_at FROM chat_requests "
            "WHERE told_failed_at IS NULL AND requested_at < ? "
            "AND request_id NOT IN (SELECT chat_request_id FROM quotes WHERE chat_request_id IS NOT NULL) "
            "ORDER BY requested_at",
            (latest_on_time,),
        ).fetchall()
        return [chat_request_from(row) for row in rows]

    def mark_told_failed(self, request_id: str) -> None:
        """Record that the chat was told this request's quote did not come, so it is told once."""
        with self.connection:
            self.connection.execute(
                "UPDATE chat_requests SET told_failed_at = ? WHERE request_id = ?", (stored_time(self.clock()), request_id)
            )

    def add_revision(self, quote_number: int, quote: Quote, changes_text: str) -> int:
        """Keep a changed quote as the quote's next revision, with the list of what changed, and return the revision's number."""
        with self.connection:
            (latest_revision,) = self.connection.execute(
                "SELECT MAX(revision) FROM revisions WHERE quote_number = ?", (quote_number,)
            ).fetchone()
            new_revision = latest_revision + 1
            self.insert_revision(quote_number, new_revision, quote, changes_text, created_at=stored_time(self.clock()))
        return new_revision

    def quotes_to_send(self) -> list[StoredQuote]:
        """Return the quotes not delivered yet, oldest first, each in its latest revision."""
        return self.stored_quotes(f"WHERE {LATEST_REVISION_ONLY} AND quotes.delivered_at IS NULL ORDER BY quotes.quote_number")

    def mark_delivered(self, quote_number: int) -> None:
        """Record that the quote reached its chat: it is delivered, and never goes again on its own."""
        with self.connection:
            self.connection.execute(
                "UPDATE quotes SET delivered_at = ? WHERE quote_number = ?", (stored_time(self.clock()), quote_number)
            )

    def delivered_quotes(self, chat_id: int) -> list[StoredQuote]:
        """Return the quotes delivered to this chat, newest first, each in its latest revision."""
        return self.stored_quotes(
            f"WHERE {LATEST_REVISION_ONLY} AND quotes.delivered_at IS NOT NULL AND quotes.chat_id = ? "
            "ORDER BY quotes.quote_number DESC",
            (chat_id,),
        )

    def delivered_quote(self, chat_id: int, quote_number: int, revision: int | None = None) -> StoredQuote | None:
        """Return one quote delivered to this chat, in the given revision or the latest; None when the chat has no such quote."""
        revision_condition = LATEST_REVISION_ONLY if revision is None else "revisions.revision = ?"
        revision_parameters = () if revision is None else (revision,)
        found = self.stored_quotes(
            f"WHERE {revision_condition} AND quotes.delivered_at IS NOT NULL AND quotes.chat_id = ? AND quotes.quote_number = ?",
            (*revision_parameters, chat_id, quote_number),
        )
        return found[0] if found else None

    def has_email(self, message_id: str) -> bool:
        """Tell whether a quote for this e-mail is stored."""
        row = self.connection.execute("SELECT 1 FROM quotes WHERE message_id = ?", (message_id,)).fetchone()
        return row is not None

    def has_chat_quote(self, request_id: str) -> bool:
        """Tell whether a quote for this chat request is stored."""
        row = self.connection.execute("SELECT 1 FROM quotes WHERE chat_request_id = ?", (request_id,)).fetchone()
        return row is not None

    def stored_quotes(self, conditions_sql: str, parameters: tuple = ()) -> list[StoredQuote]:
        """Run the shared SELECT with these conditions (written in this file, never from outside) and read each row."""
        rows = self.connection.execute(f"{SELECT_STORED_QUOTES} {conditions_sql}", parameters).fetchall()
        return [stored_quote_from(row) for row in rows]

    def insert_revision(self, quote_number: int, revision: int, quote: Quote, changes_text: str, created_at: str) -> None:
        """Save one revision of a quote, inside the caller's transaction."""
        self.connection.execute(
            "INSERT INTO revisions (quote_number, revision, created_at, quote_json, changes_text) VALUES (?, ?, ?, ?, ?)",
            (quote_number, revision, created_at, quote.model_dump_json(), changes_text),
        )

    def delete_quotes_older_than_kept(self) -> None:
        """Delete the quotes that arrived more than KEEP_QUOTES_FOR ago, their revisions first."""
        oldest_kept = stored_time(self.clock() - KEEP_QUOTES_FOR)
        self.connection.execute(
            "DELETE FROM revisions WHERE quote_number IN (SELECT quote_number FROM quotes WHERE received_at < ?)", (oldest_kept,)
        )
        self.connection.execute("DELETE FROM quotes WHERE received_at < ?", (oldest_kept,))
        self.connection.execute(
            "DELETE FROM chat_requests WHERE requested_at < ? AND request_id NOT IN "
            "(SELECT chat_request_id FROM quotes WHERE chat_request_id IS NOT NULL)",
            (oldest_kept,),
        )


def upgrade_old_database(connection: sqlite3.Connection) -> None:
    """Bring a file from before chat requests to DATABASE_VERSION, keeping every quote; a new file only gets the version."""
    (database_version,) = connection.execute("PRAGMA user_version").fetchone()
    if database_version >= DATABASE_VERSION:
        return
    has_quotes_table = connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'quotes'").fetchone()
    if has_quotes_table:
        connection.executescript(REBUILD_OLD_QUOTES_TABLE)
    connection.execute(f"PRAGMA user_version = {DATABASE_VERSION}")


def stored_quote_from(row: tuple) -> StoredQuote:
    """Read one row of the shared SELECT, in its column order, as a stored quote."""
    quote_number, message_id, subject, sent_at, gmail_link, chat_request_id, requested_at, chat_id, revision, quote_json = row
    email = None
    if message_id is not None:
        email = EmailReference(message_id=message_id, subject=subject, sent_at=datetime.fromisoformat(sent_at), gmail_link=gmail_link)
    chat_request = None
    if chat_request_id is not None:
        chat_request = chat_request_from((chat_request_id, chat_id, requested_at))
    return StoredQuote(
        number=quote_number,
        email=email,
        chat_request=chat_request,
        chat_id=chat_id,
        revision=revision,
        quote=Quote.model_validate_json(quote_json),
    )


def chat_request_from(row: tuple) -> ChatRequestRecord:
    """Read a chat request's id, chat and time, in that order, as a record."""
    request_id, chat_id, requested_at = row
    return ChatRequestRecord(request_id=request_id, chat_id=chat_id, requested_at=datetime.fromisoformat(requested_at))
