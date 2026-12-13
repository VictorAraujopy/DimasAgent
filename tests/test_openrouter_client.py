"""Tests for asking OpenRouter for the next reply, with the network replaced by scripted answers."""

import httpx
import pytest

from dimasagent.llm import openrouter_client
from dimasagent.llm.openrouter_client import AllModelsFailedError, request_reply
from dimasagent.llm.reply_schema import ToolCall
from fake_settings import FIRST_MODEL, SECOND_MODEL, llm_settings

MESSAGES = [{"role": "user", "content": "tem fita isolante?"}]
TOOLS = [{"type": "function", "function": {"name": "search_products", "description": "...", "parameters": {}}}]


class ScriptedOpenRouter:
    """Stands in for httpx.post: hands out prepared answers in order and keeps every request body."""

    def __init__(self, scripted_answers: list[httpx.Response | Exception]) -> None:
        self.scripted_answers = list(scripted_answers)
        self.sent_bodies: list[dict] = []

    def post(self, url: str, headers: dict[str, str], json: dict, timeout: float) -> httpx.Response:
        """Record the request and return (or raise) the next scripted answer."""
        self.sent_bodies.append(json)
        next_answer = self.scripted_answers.pop(0)
        if isinstance(next_answer, Exception):
            raise next_answer
        return next_answer


def answer_with(message: dict) -> httpx.Response:
    """An OpenRouter answer carrying the given assistant message."""
    return httpx.Response(200, json={"choices": [{"message": message}], "usage": {"prompt_tokens": 10, "cost": 0.0001}})


def tool_call(call_id: str, arguments: str | None) -> dict:
    """A raw tool call for search_products, the way the API sends it."""
    return {"id": call_id, "type": "function", "function": {"name": "search_products", "arguments": arguments}}


def use_scripted_answers(monkeypatch: pytest.MonkeyPatch, answers: list[httpx.Response | Exception]) -> ScriptedOpenRouter:
    """Send this test's requests to the scripted answers."""
    scripted = ScriptedOpenRouter(answers)
    monkeypatch.setattr(openrouter_client.httpx, "post", scripted.post)
    return scripted


def test_every_request_offers_the_tools_and_demands_a_private_provider_that_takes_them(monkeypatch: pytest.MonkeyPatch) -> None:
    """ZDR, no quantization below fp8, and only providers that accept tools."""
    scripted = use_scripted_answers(monkeypatch, [answer_with({"role": "assistant", "content": "oi"})])

    request_reply(llm_settings(), MESSAGES, TOOLS)

    sent_body = scripted.sent_bodies[0]
    assert sent_body["model"] == FIRST_MODEL
    assert sent_body["tools"] == TOOLS
    assert sent_body["provider"] == {"zdr": True, "quantizations": ["bf16", "fp8"], "require_parameters": True}


def test_a_text_reply_has_no_tool_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    """Text comes back without the spaces around it."""
    use_scripted_answers(monkeypatch, [answer_with({"role": "assistant", "content": "  Tem sim!\n"})])

    reply = request_reply(llm_settings(), MESSAGES, TOOLS)

    assert reply.text == "Tem sim!"
    assert reply.tool_calls == []


def test_tool_calls_are_read_and_missing_arguments_become_an_empty_object(monkeypatch: pytest.MonkeyPatch) -> None:
    """A call without arguments still gets valid JSON, so the toolbox can validate it."""
    raw_calls = [tool_call("call-1", '{"query": "fita"}'), tool_call("call-2", None)]
    use_scripted_answers(monkeypatch, [answer_with({"role": "assistant", "content": None, "tool_calls": raw_calls})])

    reply = request_reply(llm_settings(), MESSAGES, TOOLS)

    assert reply.text == ""
    assert reply.tool_calls == [
        ToolCall(call_id="call-1", tool_name="search_products", arguments_json='{"query": "fita"}'),
        ToolCall(call_id="call-2", tool_name="search_products", arguments_json="{}"),
    ]


@pytest.mark.parametrize(
    "first_answer",
    [
        httpx.Response(503, text="no provider"),
        httpx.Response(200, json={"error": {"message": "provider failed midway"}}),
        answer_with({"role": "assistant", "content": None, "tool_calls": [{"type": "function"}]}),
        httpx.ConnectError("unreachable"),
    ],
    ids=["http-error", "error-inside-200", "malformed-tool-call", "network-error"],
)
def test_a_failing_model_hands_over_to_the_next_one(monkeypatch: pytest.MonkeyPatch, first_answer: httpx.Response | Exception) -> None:
    """Whatever goes wrong with the first model, the second one answers."""
    scripted = use_scripted_answers(monkeypatch, [first_answer, answer_with({"role": "assistant", "content": "oi"})])

    reply = request_reply(llm_settings(), MESSAGES, TOOLS)

    assert reply.text == "oi"
    assert [body["model"] for body in scripted.sent_bodies] == [FIRST_MODEL, SECOND_MODEL]


def test_when_every_model_fails_the_caller_is_told(monkeypatch: pytest.MonkeyPatch) -> None:
    """No reply from any model raises, so the bot can apologize instead of hanging."""
    use_scripted_answers(monkeypatch, [httpx.Response(500), httpx.Response(500)])

    with pytest.raises(AllModelsFailedError):
        request_reply(llm_settings(), MESSAGES, TOOLS)


def test_a_reply_goes_back_into_the_conversation_in_the_api_format() -> None:
    """A tool-calling reply without text is written with null content and the calls as the API sent them."""
    reply = openrouter_client.reply_from({"choices": [{"message": {"content": None, "tool_calls": [tool_call("call-1", "{}")]}}]})

    assert reply.as_message() == {"role": "assistant", "content": None, "tool_calls": [tool_call("call-1", "{}")]}
