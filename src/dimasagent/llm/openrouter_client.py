"""Ask an LLM on OpenRouter for the next reply of a conversation, offering it tools.

The models in CHAT_LLM_MODELS are tried in order until one answers. Every
request demands a provider that keeps no data, runs the model at full or
near-full precision and supports every parameter sent, tools included. This
module knows nothing about the store: callers bring the messages and the tools.
"""

import logging

import httpx

from dimasagent.llm.chat_messages import ChatMessage
from dimasagent.llm.reply_schema import AssistantReply, ToolCall
from dimasagent.settings import LlmSettings

LOGGER = logging.getLogger(__name__)

OPENROUTER_CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"
# Measured: 2.4 s with 62k tokens of history and 11 s with 387k; this leaves room for a slow provider.
REQUEST_TIMEOUT_SECONDS = 90
# zdr: only providers that store nothing. Quantizations: never below fp8, which loses accuracy.
# require_parameters: only providers that accept every parameter sent, tools included.
PROVIDER_REQUIREMENTS = {"zdr": True, "quantizations": ["bf16", "fp8"], "require_parameters": True}
ERROR_BODY_PREVIEW_LENGTH = 300


class AllModelsFailedError(RuntimeError):
    """None of the configured models gave a reply."""


class ModelRequestError(RuntimeError):
    """One request to one model did not come back with a usable reply."""


def request_reply(settings: LlmSettings, messages: list[ChatMessage], tools: list[dict]) -> AssistantReply:
    """Return the reply of the first model that answers, trying them in order."""
    for model in settings.models:
        try:
            return ask_model(settings, model, messages, tools)
        except ModelRequestError as request_error:
            LOGGER.warning("model %s did not answer: %s", model, request_error)
    raise AllModelsFailedError(f"no reply from any of the models {settings.models}")


def ask_model(settings: LlmSettings, model: str, messages: list[ChatMessage], tools: list[dict]) -> AssistantReply:
    """Send the conversation to one model and read its reply."""
    request_body = {
        "model": model,
        "messages": messages,
        "tools": tools,
        "reasoning": {"effort": "max"},
        "provider": PROVIDER_REQUIREMENTS,
        "usage": {"include": True},
    }
    response_body = post_chat(settings, request_body)
    log_usage(model, response_body)
    return reply_from(response_body)


def post_chat(settings: LlmSettings, request_body: dict) -> dict:
    """POST one chat request to OpenRouter and return the decoded answer."""
    api_key = settings.api_key.get_secret_value()
    try:
        response = httpx.post(
            OPENROUTER_CHAT_URL,
            headers={"Authorization": f"Bearer {api_key}"},
            json=request_body,
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
    except httpx.HTTPError as connection_error:
        raise ModelRequestError(f"{type(connection_error).__name__}: {connection_error}") from connection_error
    if response.is_error:
        raise ModelRequestError(f"HTTP {response.status_code}: {response.text[:ERROR_BODY_PREVIEW_LENGTH]}")
    try:
        return response.json()
    except ValueError as decode_error:
        raise ModelRequestError("the response is not JSON") from decode_error


def reply_from(response_body: dict) -> AssistantReply:
    """Pull the model's text and tool calls out of an OpenRouter answer."""
    # OpenRouter can return status 200 with an error inside, when the provider fails midway.
    choices = response_body.get("choices")
    if not choices:
        raise ModelRequestError(f"no reply in the response: {response_body.get('error')}")
    message = choices[0]["message"]
    try:
        tool_calls = [tool_call_from(raw_call) for raw_call in message.get("tool_calls") or []]
    except (KeyError, TypeError) as shape_error:
        raise ModelRequestError(f"malformed tool call, missing {shape_error}") from shape_error
    text = (message.get("content") or "").strip()
    return AssistantReply(text=text, tool_calls=tool_calls)


def tool_call_from(raw_call: dict) -> ToolCall:
    """Read one tool call of the reply; a call without arguments gets an empty JSON object."""
    return ToolCall(
        call_id=raw_call["id"],
        tool_name=raw_call["function"]["name"],
        arguments_json=raw_call["function"]["arguments"] or "{}",
    )


def log_usage(model: str, response_body: dict) -> None:
    """Log the provider, the tokens and the cost of one request, to follow the spending."""
    usage = response_body.get("usage") or {}
    LOGGER.info(
        "model %s via %s: %s prompt tokens, %s completion tokens, US$ %s",
        model,
        response_body.get("provider"),
        usage.get("prompt_tokens"),
        usage.get("completion_tokens"),
        usage.get("cost"),
    )
