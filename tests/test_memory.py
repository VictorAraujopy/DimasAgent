"""Tests for what each chat remembers: the current conversation, its token limit, history search and the file."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

from dimasagent.agent.memory import CONVERSATION_IDLE_LIMIT, KEEP_TURNS_FOR, ConversationMemory, Turn, estimated_tokens

CHAT_ID = 1
OTHER_CHAT_ID = 2


class FakeClock:
    """A clock that stays still until a test moves it."""

    def __init__(self) -> None:
        self.now = datetime(2026, 12, 13, 8, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        """Return the time the test set."""
        return self.now

    def move(self, period: timedelta) -> None:
        """Move the time forward."""
        self.now += period


def turn(question: str, answer: str = "resposta") -> Turn:
    """An invented turn: a question and its answer."""
    return [{"role": "user", "content": question}, {"role": "assistant", "content": answer}]


def memory_in(tmp_path: Path, clock: FakeClock, token_limit: int = 10_000) -> ConversationMemory:
    """A memory in a fresh file of the test, on the given clock."""
    return ConversationMemory(tmp_path / "memory" / "memory.db", token_limit, clock)


def questions_in(memory: ConversationMemory, chat_id: int) -> list[str]:
    """The questions the LLM would get as the chat's memory, oldest first."""
    return [message["content"] for message in memory.messages(chat_id) if message["role"] == "user"]


def test_messages_come_back_oldest_first_across_turns(tmp_path: Path) -> None:
    """Turns are flattened into one list of messages, in the order they happened."""
    memory = memory_in(tmp_path, FakeClock())
    memory.add_turn(CHAT_ID, turn("pergunta 1"))
    memory.add_turn(CHAT_ID, turn("pergunta 2"))

    contents = [message["content"] for message in memory.messages(CHAT_ID)]

    assert contents == ["pergunta 1", "resposta", "pergunta 2", "resposta"]


def test_over_the_limit_only_the_newest_whole_turns_go_to_the_llm(tmp_path: Path) -> None:
    """A turn never loses half of its messages: it goes to the LLM or stays out as a whole."""
    one_turn_tokens = estimated_tokens(turn("pergunta 0", "x" * 1000))
    memory = memory_in(tmp_path, FakeClock(), token_limit=one_turn_tokens * 2 + 1)

    for number in range(1, 5):
        memory.add_turn(CHAT_ID, turn(f"pergunta {number}", "x" * 1000))

    assert questions_in(memory, CHAT_ID) == ["pergunta 3", "pergunta 4"]
    assert len(memory.messages(CHAT_ID)) == 4


def test_the_newest_turn_stays_even_when_it_alone_is_over_the_limit(tmp_path: Path) -> None:
    """Leaving out the turn that just happened would make the bot forget what it just said."""
    memory = memory_in(tmp_path, FakeClock(), token_limit=5)
    memory.add_turn(CHAT_ID, turn("pergunta", "x" * 1000))

    assert len(memory.messages(CHAT_ID)) == 2


def test_each_chat_has_its_own_memory(tmp_path: Path) -> None:
    """One person's conversation never shows up in another's."""
    memory = memory_in(tmp_path, FakeClock())
    memory.add_turn(CHAT_ID, turn("pergunta"))

    assert memory.messages(OTHER_CHAT_ID) == []


def test_novo_starts_a_new_conversation(tmp_path: Path) -> None:
    """After /novo the LLM gets nothing of the conversation before."""
    memory = memory_in(tmp_path, FakeClock())
    memory.add_turn(CHAT_ID, turn("antes do novo"))

    memory.end_conversation(CHAT_ID)
    memory.add_turn(CHAT_ID, turn("depois do novo"))

    assert questions_in(memory, CHAT_ID) == ["depois do novo"]


def test_a_pause_shorter_than_the_idle_limit_keeps_the_conversation(tmp_path: Path) -> None:
    """Messages at 08:00 and 19:00 belong to the same conversation."""
    clock = FakeClock()
    memory = memory_in(tmp_path, clock)
    memory.add_turn(CHAT_ID, turn("de manhã"))

    clock.move(CONVERSATION_IDLE_LIMIT - timedelta(minutes=1))

    assert questions_in(memory, CHAT_ID) == ["de manhã"]


def test_a_pause_longer_than_the_idle_limit_starts_a_new_conversation(tmp_path: Path) -> None:
    """The next day's first message comes without yesterday's turns."""
    clock = FakeClock()
    memory = memory_in(tmp_path, clock)
    memory.add_turn(CHAT_ID, turn("ontem"))

    clock.move(CONVERSATION_IDLE_LIMIT + timedelta(minutes=1))
    assert memory.messages(CHAT_ID) == []
    memory.add_turn(CHAT_ID, turn("hoje"))

    assert questions_in(memory, CHAT_ID) == ["hoje"]


def test_the_memory_survives_a_restart(tmp_path: Path) -> None:
    """A new memory on the same file, as after restarting the container, still has the conversation."""
    clock = FakeClock()
    memory_in(tmp_path, clock).add_turn(CHAT_ID, turn("antes do restart"))

    memory_after_restart = memory_in(tmp_path, clock)

    assert questions_in(memory_after_restart, CHAT_ID) == ["antes do restart"]


def test_search_finds_turns_of_earlier_conversations_newest_first(tmp_path: Path) -> None:
    """Words of the question or of the answer find the turn, without accents or case mattering."""
    clock = FakeClock()
    memory = memory_in(tmp_path, clock)
    memory.add_turn(CHAT_ID, turn("orçamento da obra", "Fica R$ 100,00."))
    memory.end_conversation(CHAT_ID)
    memory.add_turn(CHAT_ID, turn("tem fita?", "Tem sim."))
    clock.move(timedelta(hours=1))
    memory.add_turn(CHAT_ID, turn("e o orcamento da obra de novo?", "Fica R$ 120,00."))

    found_turns = memory.search(CHAT_ID, "ORCAMENTO obra")

    assert [found_turn.answer for found_turn in found_turns] == ["Fica R$ 120,00.", "Fica R$ 100,00."]
    assert found_turns[0].created_at == clock.now


def test_search_never_finds_another_chat(tmp_path: Path) -> None:
    """A person never reads someone else's conversation."""
    memory = memory_in(tmp_path, FakeClock())
    memory.add_turn(OTHER_CHAT_ID, turn("orçamento da obra"))

    assert memory.search(CHAT_ID, "orçamento") == []


def test_turns_older_than_a_year_are_deleted(tmp_path: Path) -> None:
    """A new turn deletes the ones past KEEP_TURNS_FOR: search no longer finds them."""
    clock = FakeClock()
    memory = memory_in(tmp_path, clock)
    memory.add_turn(CHAT_ID, turn("orçamento antigo"))

    clock.move(KEEP_TURNS_FOR + timedelta(days=1))
    memory.add_turn(CHAT_ID, turn("orçamento novo"))

    assert [found_turn.person_message for found_turn in memory.search(CHAT_ID, "orçamento")] == ["orçamento novo"]


def test_the_last_turn_is_the_one_saved_last_in_the_current_conversation(tmp_path: Path) -> None:
    """The writing tools read here what Dimas did right before the person's "sim"."""
    memory = memory_in(tmp_path, FakeClock())
    memory.add_turn(CHAT_ID, turn("primeira"))
    memory.add_turn(CHAT_ID, turn("segunda"))
    memory.add_turn(OTHER_CHAT_ID, turn("de outro chat"))

    assert memory.last_turn(CHAT_ID) == turn("segunda")


def test_a_new_conversation_has_no_last_turn(tmp_path: Path) -> None:
    """A "sim" in a fresh conversation answers nothing: the list shown before belongs to the old one."""
    clock = FakeClock()
    memory = memory_in(tmp_path, clock)
    assert memory.last_turn(CHAT_ID) is None

    memory.add_turn(CHAT_ID, turn("pedido antigo"))
    memory.end_conversation(CHAT_ID)

    assert memory.last_turn(CHAT_ID) is None
