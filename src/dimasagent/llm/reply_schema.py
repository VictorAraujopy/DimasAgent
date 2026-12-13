"""Shape of one reply of the LLM: text for the person, or the tools it wants to run first."""

from pydantic import BaseModel, ConfigDict

from dimasagent.llm.chat_messages import ChatMessage


class ToolCall(BaseModel):
    """One tool the LLM asked for, with the arguments still as the JSON text it wrote."""

    model_config = ConfigDict(frozen=True)

    call_id: str
    tool_name: str
    arguments_json: str


class AssistantReply(BaseModel):
    """What the LLM answered: text, tool calls, or both (a short "let me check" plus the calls)."""

    model_config = ConfigDict(frozen=True)

    text: str
    tool_calls: list[ToolCall]

    def as_message(self) -> ChatMessage:
        """Write the reply back as an assistant message, so the conversation can go on from it."""
        # With tool calls and no text, the API expects null content, not an empty string.
        message: ChatMessage = {"role": "assistant", "content": self.text or None}
        if self.tool_calls:
            message["tool_calls"] = [tool_call_entry(tool_call) for tool_call in self.tool_calls]
        return message


def tool_call_entry(tool_call: ToolCall) -> dict:
    """Write one tool call the way the API sent it."""
    return {
        "id": tool_call.call_id,
        "type": "function",
        "function": {"name": tool_call.tool_name, "arguments": tool_call.arguments_json},
    }
