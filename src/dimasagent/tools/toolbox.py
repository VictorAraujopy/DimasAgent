"""The tools the LLM may call: how they are described to it, and running a call it asked for.

Whatever happens inside a tool, the LLM gets JSON text back: the tool's result,
or {"error": "..."} that it can read and explain to the person. A bug in one
tool never takes the conversation down.
"""

import json
import logging

from pydantic import ValidationError
from pydantic_core import ErrorDetails

from dimasagent.llm.reply_schema import ToolCall
from dimasagent.tools.tool_schema import Requester, Tool, ToolError

LOGGER = logging.getLogger(__name__)


class Toolbox:
    """Every tool offered to the LLM, found by name."""

    def __init__(self, tools: list[Tool]) -> None:
        """Keep the tools by name, the way the LLM asks for them."""
        self.tools_by_name = {tool.name: tool for tool in tools}

    def definitions(self) -> list[dict]:
        """Describe every tool in the format the chat API takes."""
        return [definition_of(tool) for tool in self.tools_by_name.values()]

    def run(self, tool_call: ToolCall, requester: Requester) -> str:
        """Run the call the LLM asked for and return the JSON text it will read."""
        LOGGER.info("tool %s called", tool_call.tool_name)
        result = self.result_of(tool_call, requester)
        return json.dumps(result, ensure_ascii=False)

    def result_of(self, tool_call: ToolCall, requester: Requester) -> dict:
        """Validate the arguments and run the tool, turning every failure into an error the LLM can read."""
        tool = self.tools_by_name.get(tool_call.tool_name)
        if tool is None:
            return {"error": f"there is no tool named {tool_call.tool_name}"}
        try:
            arguments = tool.arguments_shape.model_validate_json(tool_call.arguments_json)
        except ValidationError as validation_error:
            return {"error": f"invalid arguments: {problems_of(validation_error)}"}
        try:
            return tool.run(arguments, requester)
        except ToolError as tool_error:
            return {"error": str(tool_error)}
        except Exception:
            LOGGER.exception("tool %s failed unexpectedly", tool.name)
            return {"error": "the tool failed unexpectedly: tell the person to try again later"}


def is_error_result(result_text: str) -> bool:
    """Tell whether the JSON text a tool call returned is an error, {"error": "..."}, rather than the tool's answer."""
    try:
        result = json.loads(result_text)
    except ValueError:
        return False
    return isinstance(result, dict) and "error" in result


def definition_of(tool: Tool) -> dict:
    """Describe one tool to the LLM: its name, what it does, and the JSON Schema of its arguments."""
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description,
            "parameters": tool.arguments_shape.model_json_schema(),
        },
    }


def problems_of(validation_error: ValidationError) -> str:
    """Say what is wrong with the arguments, one problem per field, so the LLM can fix them."""
    problems = [problem_line(error) for error in validation_error.errors()]
    return "; ".join(problems)


def problem_line(error: ErrorDetails) -> str:
    """Write one validation problem as "field: what is wrong"."""
    field_path = ".".join(str(part) for part in error["loc"]) or "arguments"
    return f"{field_path}: {error['msg']}"
