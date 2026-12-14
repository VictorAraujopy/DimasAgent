"""Tests for the LLM ⇄ tools loop of one message, with the LLM replaced by scripted replies."""

from pathlib import Path

import pytest
from pydantic import BaseModel

from dimasagent.agent import chat_agent
from dimasagent.agent.chat_agent import (
    EMPTY_ANSWER_TEXT,
    GAVE_UP_TEXT,
    IMAGE_NOT_KEPT_NOTE,
    IMAGES_NOT_KEPT_NOTE,
    TOOL_RESULT_NOT_KEPT_NOTE,
    ChatAgent,
)
from dimasagent.agent.memory import ConversationMemory
from dimasagent.agent.system_prompt import PERSON_SECTION_TITLE, SYSTEM_PROMPT
from dimasagent.llm.reply_schema import AssistantReply, ToolCall
from dimasagent.settings import MAX_LLM_ROUNDS_PER_MESSAGE
from dimasagent.tools.tool_schema import Requester, Tool, ToolError
from dimasagent.tools.toolbox import Toolbox
from fake_settings import llm_settings

CHAT_ID = 1
REQUESTER = Requester(user_id=111, name="Teste", chat_id=CHAT_ID, message_text="")


class NoArguments(BaseModel):
    """The invented tool takes no arguments."""


class StockTool(Tool):
    """An invented tool that always finds the same product."""

    name = "search_products"
    description = "Invented search."
    arguments_shape = NoArguments

    def run(self, arguments: NoArguments, requester: Requester) -> dict:
        """Return one invented product."""
        return {"products": [{"name": "FITA ISOLANTE", "price": "R$ 4,50"}]}


class ScriptedLlm:
    """Stands in for request_reply: hands out prepared replies and keeps the conversation each request carried."""

    def __init__(self, replies: list[AssistantReply]) -> None:
        self.replies = list(replies)
        self.conversations: list[list[dict]] = []

    def request_reply(self, settings: object, messages: list[dict], tools: list[dict]) -> AssistantReply:
        """Record the conversation and return the next prepared reply."""
        self.conversations.append(list(messages))
        return self.replies.pop(0)


def text_reply(text: str) -> AssistantReply:
    """A reply with only text."""
    return AssistantReply(text=text, tool_calls=[])


def search_reply() -> AssistantReply:
    """A reply asking for the invented search tool."""
    return AssistantReply(text="", tool_calls=[ToolCall(call_id="call-1", tool_name="search_products", arguments_json="{}")])


def agent_with(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    replies: list[AssistantReply],
    prompts_by_user_id: dict[int, str] | None = None,
) -> tuple[ChatAgent, ScriptedLlm]:
    """An agent with the invented tool whose LLM gives the prepared replies, the given person prompts, and a fresh memory file."""
    scripted_llm = ScriptedLlm(replies)
    monkeypatch.setattr(chat_agent, "request_reply", scripted_llm.request_reply)
    memory = ConversationMemory(tmp_path / "memory.db", token_limit=10_000)
    agent = ChatAgent(llm_settings(), Toolbox([StockTool()]), memory, prompts_by_user_id or {})
    return agent, scripted_llm


def test_a_tool_call_runs_and_its_result_reaches_the_next_round(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The LLM asks for the search, gets the result as a tool message, then answers."""
    agent, scripted_llm = agent_with(monkeypatch, tmp_path, [search_reply(), text_reply("Tem sim, R$ 4,50.")])

    answer = agent.answer(CHAT_ID, REQUESTER, "tem fita isolante?")

    assert answer == "Tem sim, R$ 4,50."
    second_conversation = scripted_llm.conversations[1]
    assert second_conversation[0]["role"] == "system"
    assert second_conversation[-1]["role"] == "tool"
    assert "FITA ISOLANTE" in second_conversation[-1]["content"]


def test_the_whole_turn_is_remembered_for_the_next_message(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The next message carries the question, the tool call, a note for its result and the answer."""
    agent, scripted_llm = agent_with(monkeypatch, tmp_path, [search_reply(), text_reply("Tem sim."), text_reply("De nada!")])
    agent.answer(CHAT_ID, REQUESTER, "tem fita isolante?")

    agent.answer(CHAT_ID, REQUESTER, "valeu")

    roles = [message["role"] for message in scripted_llm.conversations[2]]
    assert roles == ["system", "user", "assistant", "tool", "assistant", "user"]


def test_an_old_tool_result_is_remembered_as_a_note(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The call stays, tied to a note instead of its result: later messages must read prices and stock again."""
    agent, scripted_llm = agent_with(monkeypatch, tmp_path, [search_reply(), text_reply("Tem sim."), text_reply("De nada!")])
    agent.answer(CHAT_ID, REQUESTER, "tem fita isolante?")

    agent.answer(CHAT_ID, REQUESTER, "valeu")

    remembered_result = scripted_llm.conversations[2][3]
    assert remembered_result == {"role": "tool", "tool_call_id": "call-1", "content": TOOL_RESULT_NOT_KEPT_NOTE}


def test_an_empty_answer_is_replaced_and_not_remembered(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The person gets a short apology, and the memory stays clean."""
    agent, _ = agent_with(monkeypatch, tmp_path, [text_reply("")])

    assert agent.answer(CHAT_ID, REQUESTER, "oi") == EMPTY_ANSWER_TEXT
    assert agent.memory.messages(CHAT_ID) == []


def test_a_model_that_keeps_calling_tools_is_stopped(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """After MAX_LLM_ROUNDS_PER_MESSAGE rounds the agent gives up instead of spending forever."""
    agent, scripted_llm = agent_with(monkeypatch, tmp_path, [search_reply() for _ in range(MAX_LLM_ROUNDS_PER_MESSAGE)])

    assert agent.answer(CHAT_ID, REQUESTER, "tem fita?") == GAVE_UP_TEXT
    assert len(scripted_llm.conversations) == MAX_LLM_ROUNDS_PER_MESSAGE
    assert agent.memory.messages(CHAT_ID) == []


def test_the_instructions_carry_the_part_written_for_the_person_who_wrote(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The person with a prompt gets it after the shared instructions; anyone else gets only the shared ones."""
    prompts_by_user_id = {REQUESTER.user_id: "The person in this chat is the developer."}
    agent, scripted_llm = agent_with(monkeypatch, tmp_path, [text_reply("Oi!"), text_reply("Oi!")], prompts_by_user_id)

    agent.answer(CHAT_ID, REQUESTER, "oi")
    agent.answer(2, Requester(user_id=222, name="Outra", chat_id=2, message_text=""), "oi")

    first_person_instructions = scripted_llm.conversations[0][0]["content"]
    other_person_instructions = scripted_llm.conversations[1][0]["content"]
    assert first_person_instructions == f"{SYSTEM_PROMPT}\n\n{PERSON_SECTION_TITLE}\nThe person in this chat is the developer."
    assert other_person_instructions == SYSTEM_PROMPT


def test_an_image_is_seen_in_its_turn_but_memory_keeps_only_a_note(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Sent again with every later message, the image would cost its tokens every time."""
    agent, scripted_llm = agent_with(monkeypatch, tmp_path, [text_reply("É um disjuntor 2P."), text_reply("De nada!")])

    agent.answer(CHAT_ID, REQUESTER, "que peca e essa?", ("data:image/jpeg;base64,AAAA",))
    agent.answer(CHAT_ID, REQUESTER, "valeu")

    question_with_image = scripted_llm.conversations[0][-1]["content"]
    remembered_question = scripted_llm.conversations[1][1]["content"]
    assert question_with_image == [
        {"type": "text", "text": "que peca e essa?"},
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AAAA"}},
    ]
    assert remembered_question == f"que peca e essa?\n{IMAGE_NOT_KEPT_NOTE}"


class FailingTool(Tool):
    """An invented tool that always fails, the way a tool reports an error to the LLM."""

    name = "search_products"
    description = "Invented failing search."
    arguments_shape = NoArguments

    def run(self, arguments: NoArguments, requester: Requester) -> dict:
        """Fail like Bling down."""
        raise ToolError("the store system is not answering")


def test_an_old_tool_error_is_remembered_as_it_was(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """An error is short and never gets old: it stays, so the writing tools can tell a list from an error."""
    agent, scripted_llm = agent_with(monkeypatch, tmp_path, [search_reply(), text_reply("Deu erro."), text_reply("Ok.")])
    agent.toolbox = Toolbox([FailingTool()])
    agent.answer(CHAT_ID, REQUESTER, "tem fita isolante?")

    agent.answer(CHAT_ID, REQUESTER, "e agora?")

    remembered_result = scripted_llm.conversations[2][3]
    assert remembered_result == {"role": "tool", "tool_call_id": "call-1", "content": '{"error": "the store system is not answering"}'}


def test_the_photos_of_an_album_are_remembered_as_one_note_with_their_count(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Later messages know how many photos were sent together, without carrying them again."""
    agent, scripted_llm = agent_with(monkeypatch, tmp_path, [text_reply("São 3 disjuntores."), text_reply("De nada!")])

    agent.answer(CHAT_ID, REQUESTER, "quais sao?", ("data:image/jpeg;base64,A", "data:image/jpeg;base64,B", "data:image/jpeg;base64,C"))
    agent.answer(CHAT_ID, REQUESTER, "valeu")

    remembered_question = scripted_llm.conversations[1][1]["content"]
    assert remembered_question == "quais sao?\n" + IMAGES_NOT_KEPT_NOTE.format(image_count=3)
