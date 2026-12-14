"""What each chat remembers, kept in a SQLite file so it survives a restart.

A chat talks in conversations. One ends after CONVERSATION_IDLE_LIMIT without a
turn, or when the person sends /novo; the next message starts another. The LLM
gets only the current conversation: its newest turns that fit the token limit,
oldest first. Every turn stays in the file, for the search_history tool, until
it is older than KEEP_TURNS_FOR.

A turn is everything one message started: the person's message, the tool calls
with a note in place of each result (see chat_agent), and the final answer.
Turns go whole: a tool result without the call that asked for it is refused by
the API, and a question without its answer only confuses the model.
"""

import json
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from dimasagent.bling.text_search import matches, words_of
from dimasagent.llm.chat_messages import ChatMessage

# Same relative path on the Mac and in the container, which mounts data/ at the same place.
MEMORY_FILE = Path("data/memory/memory.db")
# A pause this long ends the conversation: the next message starts a new one, without the old turns.
CONVERSATION_IDLE_LIMIT = timedelta(hours=12)
# Conversations carry what people said: none is kept longer than a year (LGPD).
KEEP_TURNS_FOR = timedelta(days=365)
# Measured on qwen4: product lists run ~1.6 characters per token (ids and numbers), Portuguese text ~4.
# 2 makes the estimate lean high: the real memory may end smaller than the limit, never bigger.
CHARACTERS_PER_TOKEN = 2

TABLES = """
CREATE TABLE IF NOT EXISTS conversations (
    conversation_id INTEGER PRIMARY KEY,
    chat_id INTEGER NOT NULL,
    started_at TEXT NOT NULL,
    last_turn_at TEXT NOT NULL,
    ended_by_person INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS conversations_of_chat ON conversations (chat_id);

CREATE TABLE IF NOT EXISTS turns (
    turn_id INTEGER PRIMARY KEY,
    conversation_id INTEGER NOT NULL REFERENCES conversations (conversation_id),
    created_at TEXT NOT NULL,
    messages_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS turns_of_conversation ON turns (conversation_id);
CREATE INDEX IF NOT EXISTS turns_by_age ON turns (created_at);
"""

type Turn = list[ChatMessage]


class FoundTurn(BaseModel):
    """A turn found by a history search: when it happened, what the person wrote and what Dimas answered."""

    model_config = ConfigDict(frozen=True)

    created_at: datetime
    person_message: str
    answer: str


def current_utc_time() -> datetime:
    """Return the time now, in UTC."""
    return datetime.now(UTC)


class ConversationMemory:
    """Every chat's conversations, in one SQLite file."""

    def __init__(self, memory_file: Path, token_limit: int, clock: Callable[[], datetime] = current_utc_time) -> None:
        """Open the file (created with its tables the first time) and give the LLM up to token_limit tokens of turns."""
        memory_file.parent.mkdir(parents=True, exist_ok=True)
        # What people said is readable by this user only, like the Bling token; SQLite's journal copies the mode.
        memory_file.touch(mode=0o600, exist_ok=True)
        self.connection = sqlite3.connect(memory_file)
        self.connection.executescript(TABLES)
        self.token_limit = token_limit
        self.clock = clock

    def messages(self, chat_id: int) -> list[ChatMessage]:
        """Return the newest turns of the chat's current conversation that fit the token limit, oldest first."""
        conversation_id = self.current_conversation_id(chat_id)
        if conversation_id is None:
            return []
        rows = self.connection.execute(
            "SELECT messages_json FROM turns WHERE conversation_id = ? ORDER BY turn_id DESC", (conversation_id,)
        ).fetchall()
        turns_newest_first = [json.loads(messages_json) for (messages_json,) in rows]
        kept_turns = newest_turns_within(turns_newest_first, self.token_limit)
        return [message for turn in reversed(kept_turns) for message in turn]

    def last_turn(self, chat_id: int) -> Turn | None:
        """Return the newest turn of the chat's current conversation, or None when it has none (new, /novo, idle)."""
        conversation_id = self.current_conversation_id(chat_id)
        if conversation_id is None:
            return None
        row = self.connection.execute(
            "SELECT messages_json FROM turns WHERE conversation_id = ? ORDER BY turn_id DESC LIMIT 1", (conversation_id,)
        ).fetchone()
        if row is None:
            return None
        return json.loads(row[0])

    def add_turn(self, chat_id: int, turn: Turn) -> None:
        """Save a finished turn in the chat's current conversation, starting one when there is none."""
        now = stored_time(self.clock())
        with self.connection:
            conversation_id = self.current_conversation_id(chat_id)
            if conversation_id is None:
                conversation_id = self.start_conversation(chat_id, now)
            self.connection.execute(
                "INSERT INTO turns (conversation_id, created_at, messages_json) VALUES (?, ?, ?)",
                (conversation_id, now, json.dumps(turn, ensure_ascii=False)),
            )
            self.connection.execute("UPDATE conversations SET last_turn_at = ? WHERE conversation_id = ?", (now, conversation_id))
            self.delete_turns_older_than_kept()

    def end_conversation(self, chat_id: int) -> None:
        """End the chat's current conversation (/novo): the next message starts a new one; the old turns stay searchable."""
        with self.connection:
            self.connection.execute(
                "UPDATE conversations SET ended_by_person = 1 WHERE chat_id = ? AND ended_by_person = 0", (chat_id,)
            )

    def search(self, chat_id: int, query: str) -> list[FoundTurn]:
        """Return the chat's turns, of any conversation, whose message or answer has every word of the query, newest first."""
        typed_words = words_of(query)
        if not typed_words:
            return []
        rows = self.connection.execute(
            "SELECT turns.created_at, turns.messages_json FROM turns "
            "JOIN conversations ON conversations.conversation_id = turns.conversation_id "
            "WHERE conversations.chat_id = ? ORDER BY turns.turn_id DESC",
            (chat_id,),
        ).fetchall()
        found_turns = [found_turn_from(created_at, messages_json) for created_at, messages_json in rows]
        return [
            found_turn
            for found_turn in found_turns
            if matches(typed_words, words_of(f"{found_turn.person_message} {found_turn.answer}"))
        ]

    def current_conversation_id(self, chat_id: int) -> int | None:
        """Return the chat's conversation still going (not ended by /novo, last turn within the idle limit), or None."""
        idle_since = stored_time(self.clock() - CONVERSATION_IDLE_LIMIT)
        row = self.connection.execute(
            "SELECT conversation_id FROM conversations "
            "WHERE chat_id = ? AND ended_by_person = 0 AND last_turn_at >= ? "
            "ORDER BY conversation_id DESC LIMIT 1",
            (chat_id, idle_since),
        ).fetchone()
        if row is None:
            return None
        return row[0]

    def start_conversation(self, chat_id: int, now: str) -> int:
        """Open a new conversation for the chat and return its id."""
        cursor = self.connection.execute(
            "INSERT INTO conversations (chat_id, started_at, last_turn_at) VALUES (?, ?, ?)", (chat_id, now, now)
        )
        return cursor.lastrowid

    def delete_turns_older_than_kept(self) -> None:
        """Delete the turns older than KEEP_TURNS_FOR, then the conversations left with none."""
        oldest_kept = stored_time(self.clock() - KEEP_TURNS_FOR)
        self.connection.execute("DELETE FROM turns WHERE created_at < ?", (oldest_kept,))
        # No turn of a conversation is newer than its last one, so these have no turns left.
        self.connection.execute("DELETE FROM conversations WHERE last_turn_at < ?", (oldest_kept,))


def stored_time(moment: datetime) -> str:
    """Write a moment the way the file keeps it: UTC, to the second, so comparing the texts compares the times."""
    return moment.astimezone(UTC).isoformat(timespec="seconds")


def found_turn_from(created_at: str, messages_json: str) -> FoundTurn:
    """Read a saved turn as a search finds it: when, the person's message and the answer."""
    turn = json.loads(messages_json)
    # A saved turn starts with the person's message (an image became a note) and ends with the answer.
    return FoundTurn(created_at=datetime.fromisoformat(created_at), person_message=turn[0]["content"], answer=turn[-1]["content"])


def newest_turns_within(turns_newest_first: list[Turn], token_limit: int) -> list[Turn]:
    """Keep turns from the newest back while they fit the limit; the newest always stays, even alone over it."""
    kept_turns = turns_newest_first[:1]
    used_tokens = estimated_tokens_of(kept_turns)
    for older_turn in turns_newest_first[1:]:
        used_tokens += estimated_tokens(older_turn)
        if used_tokens > token_limit:
            break
        kept_turns.append(older_turn)
    return kept_turns


def estimated_tokens_of(turns: list[Turn]) -> int:
    """Estimate the tokens of some turns from the length of their messages written as JSON."""
    return sum(estimated_tokens(turn) for turn in turns)


def estimated_tokens(messages: list[ChatMessage]) -> int:
    """Estimate the tokens of messages from the length of their JSON text, the way they travel to the API."""
    return len(json.dumps(messages, ensure_ascii=False)) // CHARACTERS_PER_TOKEN
