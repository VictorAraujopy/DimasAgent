"""Tests for describing the tools to the LLM and running the calls it asks for."""

import json

from pydantic import BaseModel, Field

from dimasagent.llm.reply_schema import ToolCall
from dimasagent.tools.tool_schema import Requester, Tool, ToolError
from dimasagent.tools.toolbox import Toolbox, is_error_result

REQUESTER = Requester(user_id=111, name="Teste", chat_id=111, message_text="")


class EchoArguments(BaseModel):
    """Arguments of the invented echo tool."""

    word: str = Field(min_length=1, description="Any word.")


class EchoTool(Tool):
    """An invented tool that answers with the word it got, or fails on command."""

    name = "echo"
    description = "Answer with the same word."
    arguments_shape = EchoArguments

    def run(self, arguments: EchoArguments, requester: Requester) -> dict:
        """Echo the word, fail with a ToolError on "known", and crash on "bug"."""
        if arguments.word == "known":
            raise ToolError("a failure the tool knows how to explain")
        if arguments.word == "bug":
            raise KeyError("something the tool did not expect")
        return {"word": arguments.word, "asked_by": requester.name}


def run_call(tool_name: str, arguments_json: str) -> dict:
    """Run one call through a toolbox holding the echo tool and decode what the LLM would read."""
    toolbox = Toolbox([EchoTool()])
    result_text = toolbox.run(ToolCall(call_id="call-1", tool_name=tool_name, arguments_json=arguments_json), REQUESTER)
    return json.loads(result_text)


def test_tools_are_described_with_the_json_schema_of_their_arguments() -> None:
    """The LLM sees the name, the description and the arguments' schema, field descriptions included."""
    definitions = Toolbox([EchoTool()]).definitions()

    function = definitions[0]["function"]
    assert definitions[0]["type"] == "function"
    assert function["name"] == "echo"
    assert function["parameters"]["properties"]["word"]["description"] == "Any word."
    assert function["parameters"]["required"] == ["word"]


def test_a_valid_call_returns_the_tool_result() -> None:
    """The result comes back as JSON, and the tool knows who asked."""
    assert run_call("echo", '{"word": "oi"}') == {"word": "oi", "asked_by": "Teste"}


def test_an_unknown_tool_is_an_error_the_llm_can_read() -> None:
    """A made-up tool name does not crash anything."""
    assert "no tool named" in run_call("delete_everything", "{}")["error"]


def test_invalid_arguments_say_which_field_is_wrong() -> None:
    """The LLM gets enough to fix its call."""
    assert "word" in run_call("echo", '{"word": ""}')["error"]


def test_arguments_that_are_not_json_are_an_error_too() -> None:
    """A broken JSON string from the LLM is reported, not raised."""
    assert "invalid arguments" in run_call("echo", "{word: oi")["error"]


def test_a_tool_error_goes_to_the_llm_with_its_message() -> None:
    """Failures the tool can explain reach the LLM as they are."""
    assert run_call("echo", '{"word": "known"}') == {"error": "a failure the tool knows how to explain"}


def test_an_unexpected_crash_becomes_a_generic_error() -> None:
    """A bug in a tool never takes the conversation down, and its details stay in the log."""
    assert "failed unexpectedly" in run_call("echo", '{"word": "bug"}')["error"]


def test_an_error_result_is_told_apart_from_an_answer() -> None:
    """Only {"error": ...} is an error; an answer that mentions errors, or text that is not JSON, is not."""
    assert is_error_result('{"error": "there is no product with id 9"}')
    assert not is_error_result('{"products": [], "note": "no error here"}')
    assert not is_error_result('[{"error": "inside a list"}]')
    assert not is_error_result("[Result left out of the memory: call the tool again for current data.]")
