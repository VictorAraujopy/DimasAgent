"""What each chat remembers: its recent turns, the oldest dropped first when over the token limit.

A turn is everything one message started: the person's message, the tool calls
with their results, and the final answer. Turns are dropped whole: a tool
result without the call that asked for it is refused by the API, and a question
without its answer only confuses the model. The memory lives in RAM, so it is
gone when the agent restarts.
"""

import json
import logging

from dimasagent.llm.chat_messages import ChatMessage

LOGGER = logging.getLogger(__name__)

# Measured on qwen4: product lists run ~1.6 characters per token (ids and numbers), Portuguese text ~4.
# 2 makes the estimate lean high: the real memory may end smaller than the limit, never bigger.
CHARACTERS_PER_TOKEN = 2

type Turn = list[ChatMessage]


class ConversationMemory:
    """The remembered turns of every chat, each chat kept under the same token limit."""

    def __init__(self, token_limit: int) -> None:
        """Keep up to token_limit estimated tokens of turns per chat."""
        self.token_limit = token_limit
        self.turns_by_chat: dict[int, list[Turn]] = {}

    def messages(self, chat_id: int) -> list[ChatMessage]:
        """Return the remembered messages of a chat, oldest first."""
        turns = self.turns_by_chat.get(chat_id, [])
        return [message for turn in turns for message in turn]

    def add_turn(self, chat_id: int, turn: Turn) -> None:
        """Remember a finished turn, then drop the chat's oldest turns until it fits the limit."""
        turns = self.turns_by_chat.setdefault(chat_id, [])
        turns.append(turn)
        dropped_count = drop_oldest_turns(turns, self.token_limit)
        if dropped_count:
            LOGGER.info("chat %d: dropped its %d oldest turns to stay under %d tokens", chat_id, dropped_count, self.token_limit)

    def forget(self, chat_id: int) -> None:
        """Forget everything a chat said, to start a new conversation."""
        self.turns_by_chat.pop(chat_id, None)


def drop_oldest_turns(turns: list[Turn], token_limit: int) -> int:
    """Drop turns from the start until the rest fits the limit, always keeping the newest; return how many went."""
    dropped_count = 0
    while len(turns) > 1 and estimated_tokens_of(turns) > token_limit:
        turns.pop(0)
        dropped_count += 1
    return dropped_count


def estimated_tokens_of(turns: list[Turn]) -> int:
    """Estimate the tokens of some turns from the length of their messages written as JSON."""
    return sum(estimated_tokens(turn) for turn in turns)


def estimated_tokens(messages: list[ChatMessage]) -> int:
    """Estimate the tokens of messages from the length of their JSON text, the way they travel to the API."""
    return len(json.dumps(messages, ensure_ascii=False)) // CHARACTERS_PER_TOKEN
