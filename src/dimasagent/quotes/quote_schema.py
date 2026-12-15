"""Shape of a quote BudgetAgent builds: the priced lines the customer reads, and where each price came from.

This file is a copy of BudgetAgent's sourcing/quote_schema.py, the contract
between the two projects: they change together. Every price is already the
sale price, rounded to cents: the PDF only formats it. A line total is the
rounded unit price times the quantity, so the customer can check each line on
the page. Items no search found stay out of the lines, for the owner to price
by hand through change_quote.
"""

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

CENT = Decimal("0.01")


def to_cents(amount: Decimal) -> Decimal:
    """Round an amount of money to cents, halves going up, the way a receipt does."""
    return amount.quantize(CENT, rounding=ROUND_HALF_UP)


class PriceSource(StrEnum):
    """Where the price of a line came from."""

    BLING = "bling"
    ONLINE = "online"
    # Set when the owner changes a price or adds a line (see quote_changes.py), never by BudgetAgent.
    MANUAL = "manual"


class OnlineSource(BaseModel):
    """Where an online line's price was seen: the listing, and how the cost of one unit came out of it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    # Google leaves the store out of some listings.
    store: str | None
    listing_title: str
    listing_url: str
    listing_price: Decimal = Field(gt=0)
    units_per_listing: int = Field(ge=1)
    listings_to_buy: int = Field(ge=1)
    # What the listings cost divided by the quantity, unrounded and before the markup.
    unit_cost: Decimal = Field(gt=0)


class QuoteLine(BaseModel):
    """One priced line of the quote: what the customer asked for and what the store offers, at what price."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    # The customer's own words for the item; a Bling line's description is the catalog name instead.
    requested_description: str
    description: str
    # The store's own product code; online items have none.
    product_code: str | None
    unit: str
    quantity: Decimal = Field(gt=0)
    unit_price: Decimal = Field(gt=0)
    similar_note: str | None
    price_source: PriceSource
    # Only for online lines, and kept when the owner later changes the price by hand.
    online_source: OnlineSource | None

    @model_validator(mode="after")
    def online_source_matches_price_source(self) -> Self:
        """An online line says where its price was seen; a Bling line came from the catalog, not a listing."""
        if self.price_source == PriceSource.ONLINE and self.online_source is None:
            raise ValueError("an online line must have its online_source")
        if self.price_source == PriceSource.BLING and self.online_source is not None:
            raise ValueError("a Bling line has no online_source")
        return self

    @property
    def line_total(self) -> Decimal:
        """Return the unit price times the quantity, in cents."""
        return to_cents(self.unit_price * self.quantity)


class UnpricedItem(BaseModel):
    """An item no search found, left for the owner to price by hand."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    description: str
    quantity: Decimal = Field(gt=0)
    unit: str


class Quote(BaseModel):
    """The quote for one request: who it is for, its priced lines, and what is left for the owner."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    issued_on: date
    # The address that asked by email; None for a request typed in Dimas's chat.
    customer_email: str | None
    billing_cnpj: str | None
    delivery_address: str | None
    # The percent added over online costs when this quote was built: the setting may change later.
    markup_percent: Decimal = Field(ge=0)
    lines: list[QuoteLine]
    unpriced_items: list[UnpricedItem]

    @property
    def items_total(self) -> Decimal:
        """Return the sum of every line total."""
        return sum((line.line_total for line in self.lines), start=Decimal(0))

    @property
    def quantity_sum(self) -> Decimal:
        """Return the sum of every line's quantity, as the Bling proposal shows it."""
        return sum((line.quantity for line in self.lines), start=Decimal(0))
