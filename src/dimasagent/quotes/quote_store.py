"""Every quote BudgetAgent handed over, and each revision the owner asked for, kept in a SQLite file.

A quote is numbered when it arrives, AG-1, AG-2..., in a sequence that never
gives a number twice, even after old quotes are deleted: a number already sent
in a PDF always means the same quote. Its e-mail's Message-ID is unique, so the
same e-mail handed over twice is stored once. Each change makes a new revision
and keeps the old ones. The PDF is not kept: it is printed again from the quote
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

# AUTOINCREMENT: SQLite then never gives a deleted quote's number again.
TABLES = """
CREATE TABLE IF NOT EXISTS quotes (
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

CREATE TABLE IF NOT EXISTS revisions (
    quote_number INTEGER NOT NULL REFERENCES quotes (quote_number),
    revision INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    quote_json TEXT NOT NULL,
    changes_text TEXT NOT NULL,
    PRIMARY KEY (quote_number, revision)
);
"""
SELECT_STORED_QUOTES = """
SELECT quotes.quote_number, quotes.message_id, quotes.subject, quotes.sent_at, quotes.gmail_link, quotes.chat_id,
       quotes.delivered_at IS NOT NULL, revisions.revision, revisions.quote_json
FROM quotes JOIN revisions ON revisions.quote_number = quotes.quote_number
"""
LATEST_REVISION_ONLY = (
    "revisions.revision = (SELECT MAX(revision) FROM revisions AS newer WHERE newer.quote_number = quotes.quote_number)"
)


class StoredQuote(BaseModel):
    """One revision of a stored quote, with its number, the e-mail it answers, the chat it goes to and whether its PDF reached that chat."""

    model_config = ConfigDict(frozen=True)

    number: int
    email: EmailReference
    chat_id: int
    delivered: bool
    revision: int
    quote: Quote


class QuoteStore:
    """Every quote and its revisions, in one SQLite file."""

    def __init__(self, quotes_file: Path, clock: Callable[[], datetime] = current_utc_time) -> None:
        """Open the file, created with its tables the first time, readable by this user only."""
        quotes_file.parent.mkdir(parents=True, exist_ok=True)
        quotes_file.touch(mode=0o600, exist_ok=True)
        self.connection = sqlite3.connect(quotes_file)
        self.connection.executescript(TABLES)
        self.clock = clock

    def add(self, handoff: QuoteHandoff, chat_id: int) -> int | None:
        """Store a handed-over quote as its first revision, for this chat; return its number, or None when its e-mail was stored before."""
        if self.has_email(handoff.email.message_id):
            return None
        now = stored_time(self.clock())
        with self.connection:
            cursor = self.connection.execute(
                "INSERT INTO quotes (message_id, subject, sent_at, gmail_link, chat_id, received_at) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    handoff.email.message_id,
                    handoff.email.subject,
                    handoff.email.sent_at.isoformat(),
                    handoff.email.gmail_link,
                    chat_id,
                    now,
                ),
            )
            quote_number = cursor.lastrowid
            self.insert_revision(quote_number, FIRST_REVISION, handoff.quote, changes_text="", created_at=now)
            self.delete_quotes_older_than_kept()
        return quote_number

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
        """Return the quotes with something not sent yet, the PDF or the sources, oldest first, each in its latest revision."""
        return self.stored_quotes(f"WHERE {LATEST_REVISION_ONLY} AND quotes.sources_sent_at IS NULL ORDER BY quotes.quote_number")

    def mark_delivered(self, quote_number: int) -> None:
        """Record that the quote's PDF reached its chat: the quote is delivered, and its PDF never goes again on its own."""
        with self.connection:
            self.connection.execute(
                "UPDATE quotes SET delivered_at = ? WHERE quote_number = ?", (stored_time(self.clock()), quote_number)
            )

    def mark_sources_sent(self, quote_number: int) -> None:
        """Record that the message with the sources reached the chat, which finishes the quote's delivery."""
        with self.connection:
            self.connection.execute(
                "UPDATE quotes SET sources_sent_at = ? WHERE quote_number = ?", (stored_time(self.clock()), quote_number)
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


def stored_quote_from(row: tuple) -> StoredQuote:
    """Read one row of the shared SELECT, in its column order, as a stored quote."""
    quote_number, message_id, subject, sent_at, gmail_link, chat_id, delivered, revision, quote_json = row
    email = EmailReference(
        message_id=message_id, subject=subject, sent_at=datetime.fromisoformat(sent_at), gmail_link=gmail_link
    )
    return StoredQuote(
        number=quote_number,
        email=email,
        chat_id=chat_id,
        # SQLite gives the IS NOT NULL test back as 0 or 1.
        delivered=bool(delivered),
        revision=revision,
        quote=Quote.model_validate_json(quote_json),
    )
