"""The chat messages the OpenRouter API takes (OpenAI format), built in one place.

A conversation is a list of these, oldest first: the instructions (system), what
the person wrote, with the images they sent (user), the model's replies
(assistant, see reply_schema) and what each tool answered (tool).
"""

from typing import Any

# Any: an assistant message carries nested tool calls, not just text.
type ChatMessage = dict[str, Any]


def system_message(instructions: str) -> ChatMessage:
    """Return the message with the standing instructions for the model."""
    return {"role": "system", "content": instructions}


def user_message(text: str, image_data_urls: tuple[str, ...] = ()) -> ChatMessage:
    """Return a message written by the person; with images, its content is a list of text and image parts."""
    if not image_data_urls:
        return {"role": "user", "content": text}
    content_parts: list[dict] = []
    if text:
        content_parts.append({"type": "text", "text": text})
    for image_data_url in image_data_urls:
        content_parts.append({"type": "image_url", "image_url": {"url": image_data_url}})
    return {"role": "user", "content": content_parts}


def assistant_message(text: str) -> ChatMessage:
    """Return an answer of the model written by the code, for a turn no LLM call made (a delivered quote's note)."""
    return {"role": "assistant", "content": text}


def tool_result_message(tool_call_id: str, result_text: str) -> ChatMessage:
    """Return a tool's answer, tied to the call that asked for it."""
    return {"role": "tool", "tool_call_id": tool_call_id, "content": result_text}
