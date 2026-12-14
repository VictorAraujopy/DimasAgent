"""Shape of one change the owner asks for in a quote, as the LLM writes it for change_quote.

One flat shape for every kind of change, with only the fields of its kind
filled: small models fill a flat list of fields more reliably than a choice
between shapes. A change with a missing field, or with a field its kind does
not take, is refused whole, so a mixed-up request never half applies. The
field descriptions go to the LLM, as instructions.
"""

from decimal import Decimal
from enum import StrEnum
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ChangeKind(StrEnum):
    """What a change does."""

    SET_PRICE = "set_price"
    SET_QUANTITY = "set_quantity"
    SET_DESCRIPTION = "set_description"
    REMOVE_LINE = "remove_line"
    ADD_LINE = "add_line"
    PRICE_UNPRICED_ITEM = "price_unpriced_item"


CHANGE_FIELDS = ("line_number", "unpriced_item_number", "unit_price", "quantity", "description", "unit")
FIELDS_OF_KIND = {
    ChangeKind.SET_PRICE: {"line_number", "unit_price"},
    ChangeKind.SET_QUANTITY: {"line_number", "quantity"},
    ChangeKind.SET_DESCRIPTION: {"line_number", "description"},
    ChangeKind.REMOVE_LINE: {"line_number"},
    ChangeKind.ADD_LINE: {"description", "quantity", "unit", "unit_price"},
    ChangeKind.PRICE_UNPRICED_ITEM: {"unpriced_item_number", "unit_price"},
}


class QuoteChange(BaseModel):
    """One change to a quote; which fields it fills depends on its kind."""

    model_config = ConfigDict(extra="forbid")

    kind: ChangeKind = Field(
        description=(
            "set_price (line_number, unit_price), set_quantity (line_number, quantity), set_description "
            "(line_number, description), remove_line (line_number), add_line (description, quantity, unit, "
            "unit_price), price_unpriced_item (unpriced_item_number, unit_price)."
        ),
    )
    line_number: int | None = Field(
        default=None, ge=1, description="Number of the line as read_quote shows it for the current revision."
    )
    unpriced_item_number: int | None = Field(
        default=None, ge=1, description="Number of the item without price as read_quote shows it."
    )
    unit_price: Decimal | None = Field(
        default=None,
        gt=0,
        decimal_places=2,
        description="Sale price of one unit, with a dot before the cents and no thousands separator: R$ 1.200,50 is 1200.50.",
    )
    quantity: Decimal | None = Field(default=None, gt=0, decimal_places=3, description="How many units, like 12 or 2.5.")
    description: str | None = Field(default=None, min_length=1, max_length=200, description="The line's text on the PDF.")
    unit: str | None = Field(
        default=None, min_length=1, max_length=10, description="Unit as a short upper-case code: UN, MT, CX, RL, KG..."
    )

    @model_validator(mode="after")
    def has_exactly_the_fields_of_its_kind(self) -> Self:
        """Refuse a change missing a field its kind needs, or filling one its kind does not take."""
        filled_fields = {field_name for field_name in CHANGE_FIELDS if getattr(self, field_name) is not None}
        fields_of_kind = FIELDS_OF_KIND[self.kind]
        if filled_fields != fields_of_kind:
            raise ValueError(f"{self.kind} takes exactly these fields: {', '.join(sorted(fields_of_kind))}")
        return self
