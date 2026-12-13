"""Answer one message: the LLM may call tools first, then writes the answer.

Each round sends the instructions, the chat's memory and the turn so far to the
LLM. When it asks for tools, they run and their results join the turn for the
next round; when it answers with text, the whole turn is remembered. A turn that
fails halfway is not remembered, so the memory never holds half a conversation.
"""

import logging

from dimasagent.agent.memory import ConversationMemory, Turn
from dimasagent.agent.system_prompt import system_prompt_for
from dimasagent.llm.chat_messages import ChatMessage, system_message, tool_result_message, user_message
from dimasagent.llm.openrouter_client import request_reply
from dimasagent.llm.reply_schema import ToolCall
from dimasagent.settings import MAX_LLM_ROUNDS_PER_MESSAGE, LlmSettings
from dimasagent.tools.tool_schema import Requester
from dimasagent.tools.toolbox import Toolbox

LOGGER = logging.getLogger(__name__)

GAVE_UP_TEXT = "Não consegui terminar essa consulta. Pode reformular ou dividir em perguntas menores?"
EMPTY_ANSWER_TEXT = "Não consegui formular uma resposta agora. Pode perguntar de novo?"


class ChatAgent:
    """The LLM, the tools it may call, what each chat remembers, and the prompt written for each person."""

    def __init__(
        self, llm_settings: LlmSettings, toolbox: Toolbox, memory: ConversationMemory, prompts_by_user_id: dict[int, str]
    ) -> None:
        """Answer with these models and tools, remembering in this memory, talking to each person as written."""
        self.llm_settings = llm_settings
        self.toolbox = toolbox
        self.memory = memory
        self.prompts_by_user_id = prompts_by_user_id

    def answer(self, chat_id: int, requester: Requester, text: str) -> str:
        """Answer one message of a chat, running the tools the LLM asks for, and remember the turn."""
        turn: Turn = [user_message(text)]
        for _ in range(MAX_LLM_ROUNDS_PER_MESSAGE):
            conversation = self.conversation_with(chat_id, requester, turn)
            reply = request_reply(self.llm_settings, conversation, self.toolbox.definitions())
            if reply.tool_calls:
                turn.append(reply.as_message())
                turn.extend(self.run_tools(reply.tool_calls, requester))
                continue
            if not reply.text:
                return EMPTY_ANSWER_TEXT
            turn.append(reply.as_message())
            self.memory.add_turn(chat_id, turn)
            return reply.text
        LOGGER.warning("chat %d: no answer after %d LLM rounds", chat_id, MAX_LLM_ROUNDS_PER_MESSAGE)
        return GAVE_UP_TEXT

    def conversation_with(self, chat_id: int, requester: Requester, turn: Turn) -> list[ChatMessage]:
        """Return the instructions for this person, then the chat's memory, then the turn so far."""
        instructions = system_prompt_for(requester.user_id, self.prompts_by_user_id)
        return [system_message(instructions), *self.memory.messages(chat_id), *turn]

    def run_tools(self, tool_calls: list[ToolCall], requester: Requester) -> list[ChatMessage]:
        """Run every tool call of a reply, in order, and return their results as tool messages."""
        tool_results: list[ChatMessage] = []
        for tool_call in tool_calls:
            result_text = self.toolbox.run(tool_call, requester)
            tool_results.append(tool_result_message(tool_call.call_id, result_text))
        return tool_results

    def forget(self, chat_id: int) -> None:
        """Start a new conversation in this chat."""
        self.memory.forget(chat_id)
