"""Tests for what each chat remembers and how the oldest turns are dropped."""

from dimasagent.agent.memory import ConversationMemory, Turn, estimated_tokens


def turn(number: int, size: int = 10) -> Turn:
    """An invented turn: a question and an answer of about the given number of characters."""
    return [{"role": "user", "content": f"pergunta {number}"}, {"role": "assistant", "content": "x" * size}]


def test_messages_come_back_oldest_first_across_turns() -> None:
    """Turns are flattened into one list of messages, in the order they happened."""
    memory = ConversationMemory(token_limit=10_000)
    memory.add_turn(1, turn(1))
    memory.add_turn(1, turn(2))

    contents = [message["content"] for message in memory.messages(1)]

    assert contents[0] == "pergunta 1"
    assert contents[2] == "pergunta 2"


def test_over_the_limit_the_oldest_whole_turns_go_first() -> None:
    """A turn never loses half of its messages: it stays or goes as a whole."""
    one_turn_tokens = estimated_tokens(turn(0, size=1000))
    memory = ConversationMemory(token_limit=one_turn_tokens * 2 + 1)

    for number in range(1, 5):
        memory.add_turn(1, turn(number, size=1000))

    remembered_questions = [message["content"] for message in memory.messages(1) if message["role"] == "user"]
    assert remembered_questions == ["pergunta 3", "pergunta 4"]
    assert len(memory.messages(1)) == 4


def test_the_newest_turn_stays_even_when_it_alone_is_over_the_limit() -> None:
    """Dropping the turn that just happened would make the bot forget what it just said."""
    memory = ConversationMemory(token_limit=5)
    memory.add_turn(1, turn(1, size=1000))

    assert len(memory.messages(1)) == 2


def test_each_chat_has_its_own_memory() -> None:
    """One person's conversation never shows up in another's."""
    memory = ConversationMemory(token_limit=10_000)
    memory.add_turn(1, turn(1))

    assert memory.messages(2) == []


def test_forgetting_starts_a_new_conversation() -> None:
    """After /novo the chat remembers nothing."""
    memory = ConversationMemory(token_limit=10_000)
    memory.add_turn(1, turn(1))

    memory.forget(1)

    assert memory.messages(1) == []
