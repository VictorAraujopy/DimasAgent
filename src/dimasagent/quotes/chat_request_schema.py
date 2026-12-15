"""Shape of a quote request typed in Dimas's chat: the items the person listed, for BudgetAgent to price.

Dimas writes one file per request into BudgetAgent's request folder (see
chat_request_outbox.py). This file is a copy of BudgetAgent's
chat/chat_request_schema.py: a contract between the two projects, like
handoff_schema.py, and they change together. The quote comes back through the
quote inbox like an e-mail's, carrying the request_id, and the quote store
knows which chat asked.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# A uuid4 in hex: also the file's name, so it must be safe in any file system.
REQUEST_ID_PATTERN = r"^[0-9a-f]{32}$"


class ChatRequestItem(BaseModel):
    """One item the person asked for, as Dimas's LLM wrote it down from the chat."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    description: str = Field(min_length=1)
    quantity: float = Field(gt=0)
    # A short code in upper case, singular: UN, MT, CX, LATA...
    unit: str = Field(min_length=1)
    notes: str | None


class ChatRequest(BaseModel):
    """A quote request typed in Dimas's chat."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal[1]
    kind: Literal["chat_request"]
    request_id: str = Field(pattern=REQUEST_ID_PATTERN)
    items: list[ChatRequestItem] = Field(min_length=1)
