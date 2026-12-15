"""Shape of what BudgetAgent hands to Dimas for one request: the quote and what it answers.

This file is a copy of BudgetAgent's handoff/handoff_schema.py, the contract
between the two projects, as quote_schema.py is: they change together. A file
that does not match it is deleted and logged (see quote_inbox.py), never guessed at.
schema_version goes up whenever the shape changes (2: a quote may answer a
request typed in Dimas's chat instead of an e-mail); kind leaves room for other
kinds of notice from BudgetAgent.
"""

from typing import Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, model_validator

from dimasagent.quotes.quote_schema import Quote


class EmailReference(BaseModel):
    """The customer email a quote answers: enough to tell it apart and to open it in the store's Gmail."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    message_id: str
    subject: str
    sent_at: AwareDatetime
    gmail_link: str


class QuoteHandoff(BaseModel):
    """One quote handed to Dimas, with what it answers: a customer email, or a request made in Dimas's chat."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal[2]
    kind: Literal["quote"]
    email: EmailReference | None
    # The id Dimas gave the chat request (see chat_request_schema.py): Dimas knows which chat asked.
    chat_request_id: str | None
    quote: Quote

    @model_validator(mode="after")
    def answers_one_request(self) -> Self:
        """A quote answers exactly one thing: an email or a chat request, never both, never neither."""
        if (self.email is None) == (self.chat_request_id is None):
            raise ValueError("a quote answers either an email or a chat request")
        return self
