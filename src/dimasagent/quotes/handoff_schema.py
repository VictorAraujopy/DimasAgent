"""Shape of what BudgetAgent hands to Dimas for one customer email: the quote and the email it answers.

This file is a copy of BudgetAgent's handoff/handoff_schema.py, the contract
between the two projects, as quote_schema.py is: they change together. A file
that does not match it is put aside (see quote_inbox.py), never guessed at.
schema_version goes up whenever the shape changes; kind leaves room for other
kinds of notice from BudgetAgent.
"""

from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict

from dimasagent.quotes.quote_schema import Quote


class EmailReference(BaseModel):
    """The customer email a quote answers: enough to tell it apart and to open it in the store's Gmail."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    message_id: str
    subject: str
    sent_at: AwareDatetime
    gmail_link: str


class QuoteHandoff(BaseModel):
    """One quote handed to Dimas, with the email it answers."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal[1]
    kind: Literal["quote"]
    email: EmailReference
    quote: Quote
