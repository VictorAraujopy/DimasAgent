"""Tests for search_history: only the asker's chat, the newest first, and long texts cut."""

from pathlib import Path

from dimasagent.agent.memory import ConversationMemory, Turn
from dimasagent.tools.history_tool import (
    HISTORY_RESULTS_PER_SEARCH,
    MAX_HISTORY_TEXT_CHARACTERS,
    SearchHistoryArguments,
    SearchHistoryTool,
)
from dimasagent.tools.tool_schema import Requester

REQUESTER = Requester(user_id=111, name="Teste", chat_id=111, message_text="")
OTHER_CHAT_ID = 222


def turn(question: str, answer: str = "resposta") -> Turn:
    """An invented turn: a question and its answer."""
    return [{"role": "user", "content": question}, {"role": "assistant", "content": answer}]


def tool_with_turns(tmp_path: Path, turns_by_chat: dict[int, list[Turn]]) -> SearchHistoryTool:
    """The tool over a fresh memory file holding the given turns of each chat."""
    memory = ConversationMemory(tmp_path / "memory.db", token_limit=10_000)
    for chat_id, turns in turns_by_chat.items():
        for saved_turn in turns:
            memory.add_turn(chat_id, saved_turn)
    return SearchHistoryTool(memory)


def test_it_finds_only_the_chat_of_who_asks(tmp_path: Path) -> None:
    """The other chat's quote never comes back."""
    tool = tool_with_turns(
        tmp_path,
        {REQUESTER.chat_id: [turn("orçamento da obra", "Fica R$ 100,00.")], OTHER_CHAT_ID: [turn("orçamento do vizinho")]},
    )

    result = tool.run(SearchHistoryArguments(words="orçamento"), REQUESTER)

    assert result["total_found"] == 1
    assert result["turns"][0]["person_said"] == "orçamento da obra"
    assert result["turns"][0]["you_answered"] == "Fica R$ 100,00."


def test_it_returns_only_the_newest_and_says_there_are_more(tmp_path: Path) -> None:
    """Past HISTORY_RESULTS_PER_SEARCH, the note tells the LLM to search with more words."""
    questions = [f"cabo número {number}" for number in range(HISTORY_RESULTS_PER_SEARCH + 2)]
    tool = tool_with_turns(tmp_path, {REQUESTER.chat_id: [turn(question) for question in questions]})

    result = tool.run(SearchHistoryArguments(words="cabo"), REQUESTER)

    assert result["total_found"] == HISTORY_RESULTS_PER_SEARCH + 2
    assert len(result["turns"]) == HISTORY_RESULTS_PER_SEARCH
    assert result["turns"][0]["person_said"] == questions[-1]
    assert "note" in result


def test_a_long_message_comes_back_cut(tmp_path: Path) -> None:
    """A message with a PDF's whole text must not fill the conversation."""
    long_question = "pdf " + "x" * (MAX_HISTORY_TEXT_CHARACTERS * 2)
    tool = tool_with_turns(tmp_path, {REQUESTER.chat_id: [turn(long_question)]})

    result = tool.run(SearchHistoryArguments(words="pdf"), REQUESTER)

    assert len(result["turns"][0]["person_said"]) == MAX_HISTORY_TEXT_CHARACTERS + 1
    assert result["turns"][0]["person_said"].endswith("…")
