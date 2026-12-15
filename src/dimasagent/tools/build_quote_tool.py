"""The tool that builds a new quote from items listed in the chat: BudgetAgent prices them and the quote comes back here.

Dimas searches nothing itself. It records the request, so the quote goes back
to this chat, writes the items into BudgetAgent's request folder and answers at
once. BudgetAgent searches Bling, then the internet for what Bling lacks, as it
does for a customer's e-mail, and hands the quote back through the quote inbox:
it arrives in this chat like any other quote, a PDF with the spreadsheet of
sources, numbered, and changeable with change_quote. No "sim" is needed:
nothing in the store changes, and the person checks the quote that comes.
"""

import logging
import uuid
from pathlib import Path

from pydantic import BaseModel, Field

from dimasagent.quotes.chat_request_outbox import hand_to_budgetagent
from dimasagent.quotes.chat_request_schema import ChatRequest, ChatRequestItem
from dimasagent.quotes.quote_store import QuoteStore
from dimasagent.tools.tool_schema import Requester, Tool, ToolError

LOGGER = logging.getLogger(__name__)

# Each item Bling lacks spends one search of BudgetAgent's SerpApi plan, whose free tier allows 50 an hour:
# a longer list would fail halfway. More items go in a second quote.
MAX_ITEMS_PER_REQUEST = 30


class RequestedItemArguments(BaseModel):
    """One item the person asked for."""

    description: str = Field(
        min_length=1,
        max_length=200,
        description="The product as the person wrote it, with brand, size, voltage, color, without the quantity.",
    )
    quantity: float = Field(gt=0, description="How many. 1 when the person did not say.")
    unit: str = Field(
        default="UN", min_length=1, max_length=10, description="Unit code in upper case, singular: UN, MT, CX, PCT, RL, LATA. UN when not said."
    )
    notes: str | None = Field(
        default=None, max_length=200, description="Other details the person gave for this item, like 'não aceita similar'. Null if none."
    )


class BuildQuoteArguments(BaseModel):
    """What the LLM sends to build_quote."""

    items: list[RequestedItemArguments] = Field(
        min_length=1,
        max_length=MAX_ITEMS_PER_REQUEST,
        description="Every item of the quote, in the order the person listed them, all in this one call.",
    )


class BuildQuoteTool(Tool):
    """Build a new quote from items listed in the chat, priced by BudgetAgent, delivered to this chat."""

    name = "build_quote"
    description = (
        "Build a new quote from items the person lists in this chat. The store's quote agent prices each item from the "
        "Bling catalog, or from the internet with the store's markup when Bling lacks it, and the quote arrives in this "
        "chat by itself in a few minutes, as a PDF with the spreadsheet of sources, numbered like the e-mail quotes. "
        f"Up to {MAX_ITEMS_PER_REQUEST} items per quote. Only for a new quote: to change one, use change_quote."
    )
    arguments_shape = BuildQuoteArguments

    def __init__(self, store: QuoteStore, request_folder: Path) -> None:
        """Record requests in this store and write them into BudgetAgent's request folder."""
        self.store = store
        self.request_folder = request_folder

    def run(self, arguments: BuildQuoteArguments, requester: Requester) -> dict:
        """Record the request for this chat and hand its items to BudgetAgent; the quote comes back on its own."""
        chat_request = ChatRequest(
            schema_version=1,
            kind="chat_request",
            request_id=uuid.uuid4().hex,
            items=[chat_request_item_of(item) for item in arguments.items],
        )
        # Recorded first: the quote that comes back is refused when its request is unknown.
        self.store.add_chat_request(chat_request.request_id, requester.chat_id)
        try:
            hand_to_budgetagent(chat_request, self.request_folder)
        except OSError as folder_error:
            LOGGER.error("could not hand chat request %s to BudgetAgent: %s", chat_request.request_id, folder_error)
            # The person hears it now, from the LLM: no notice later for a quote that was never asked for.
            self.store.mark_told_failed(chat_request.request_id)
            raise ToolError("the quote agent could not be reached: tell the person to try again later") from folder_error
        LOGGER.info("chat request %s with %d items handed to BudgetAgent", chat_request.request_id, len(arguments.items))
        return {
            "items_sent": len(arguments.items),
            "note": "The quote is being built and arrives in this chat by itself in a few minutes. "
            "Say so in one short sentence; you have no prices yet, so give none.",
        }


def chat_request_item_of(item: RequestedItemArguments) -> ChatRequestItem:
    """Write down one item as the contract with BudgetAgent takes it, with its unit in upper case."""
    return ChatRequestItem(description=item.description, quantity=item.quantity, unit=item.unit.upper(), notes=item.notes)
