"""The chat messages the OpenRouter API takes (OpenAI format), built in one place.

A conversation is a list of these, oldest first: the instructions (system), what
the person wrote (user), the model's replies (assistant, see reply_schema) and
what each tool answered (tool).
"""

from typing import Any

# Any: an assistant message carries nested tool calls, not just text.
type ChatMessage = dict[str, Any]


def system_message(instructions: str) -> ChatMessage:
    """Return the message with the standing instructions for the model."""
    return {"role": "system", "content": instructions}


def user_message(text: str) -> ChatMessage:
    """Return a message written by the person."""
    return {"role": "user", "content": text}


def tool_result_message(tool_call_id: str, result_text: str) -> ChatMessage:
    """Return a tool's answer, tied to the call that asked for it."""
    return {"role": "tool", "tool_call_id": tool_call_id, "content": result_text}
