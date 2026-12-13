"""What every tool the LLM can call looks like, who asked for it, and how a tool reports a failure.

The shape of a tool's arguments is a Pydantic class: it becomes the JSON Schema
the LLM reads, and it validates the arguments the LLM wrote. One source for both.
"""

from abc import ABC, abstractmethod
from typing import ClassVar

from pydantic import BaseModel, ConfigDict


class Requester(BaseModel):
    """The person whose message led the LLM to call a tool, and the chat they wrote in."""

    model_config = ConfigDict(frozen=True)

    user_id: int
    name: str
    chat_id: int


class ToolError(RuntimeError):
    """A tool could not do its job; the message goes back to the LLM, which explains it to the person."""


class Tool(ABC):
    """Something the LLM can ask for: a name, what it does, the shape of its arguments, and the code that does it."""

    name: ClassVar[str]
    description: ClassVar[str]
    arguments_shape: ClassVar[type[BaseModel]]

    @abstractmethod
    def run(self, arguments: BaseModel, requester: Requester) -> dict:
        """Do the tool's job with arguments already validated, and return a result that can become JSON."""
