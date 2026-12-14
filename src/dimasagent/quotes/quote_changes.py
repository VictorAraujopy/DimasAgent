"""Apply the owner's changes to a quote: new prices, quantities and descriptions, lines taken out or put in.

The LLM only says what to change; the code changes it, the totals follow from
the lines, and each change is described in Portuguese from the values
themselves, for the owner to check against what was asked. Line and item
numbers are those of the revision the changes start from, as read_quote
showed them, whatever the order of the changes: taking out line 2 does not
turn line 3 into line 2. New lines go at the end. A price set by hand marks
the line as manual; an online line keeps the listing it was first priced from.
"""

from datetime import date
from decimal import Decimal
from typing import NamedTuple

from dimasagent.quotes.brazilian_format import money_br, plain_number_br
from dimasagent.quotes.change_schema import ChangeKind, QuoteChange
from dimasagent.quotes.quote_messages import SHORT_DESCRIPTION_LENGTH, cut
from dimasagent.quotes.quote_schema import PriceSource, Quote, QuoteLine, UnpricedItem

# Long descriptions are cut in the list of changes; the PDF has them whole.


class QuoteChangeError(ValueError):
    """A change points at a line or item that does not exist, or one already taken out by this same call."""


class ChangedQuote(NamedTuple):
    """The quote after the changes, and one Portuguese sentence per change."""

    quote: Quote
    change_texts: list[str]


def apply_changes(quote: Quote, changes: list[QuoteChange], issued_on: date) -> ChangedQuote:
    """Apply every change, in order, to the quote as it was before them, and date the result."""
    draft = QuoteDraft(quote)
    change_texts = [draft.apply(change) for change in changes]
    return ChangedQuote(quote=draft.finished(issued_on), change_texts=change_texts)


class QuoteDraft:
    """A quote being changed: its lines and items without price by their numbers before the changes, plus the new lines."""

    def __init__(self, quote: Quote) -> None:
        """Start from the quote as it is; None will mark a line or item taken out."""
        self.original_quote = quote
        self.lines_by_number: dict[int, QuoteLine | None] = dict(enumerate(quote.lines, start=1))
        self.unpriced_by_number: dict[int, UnpricedItem | None] = dict(enumerate(quote.unpriced_items, start=1))
        self.added_lines: list[QuoteLine] = []

    def apply(self, change: QuoteChange) -> str:
        """Apply one change and return how it reads for the owner."""
        match change.kind:
            case ChangeKind.SET_PRICE:
                return self.set_price(change.line_number, change.unit_price)
            case ChangeKind.SET_QUANTITY:
                return self.set_quantity(change.line_number, change.quantity)
            case ChangeKind.SET_DESCRIPTION:
                return self.set_description(change.line_number, change.description)
            case ChangeKind.REMOVE_LINE:
                return self.remove_line(change.line_number)
            case ChangeKind.ADD_LINE:
                return self.add_line(change.description, change.quantity, change.unit, change.unit_price)
            case ChangeKind.PRICE_UNPRICED_ITEM:
                return self.price_unpriced_item(change.unpriced_item_number, change.unit_price)

    def set_price(self, line_number: int, unit_price: Decimal) -> str:
        """Give the line a price set by hand."""
        line = self.line(line_number)
        self.lines_by_number[line_number] = line.model_copy(update={"unit_price": unit_price, "price_source": PriceSource.MANUAL})
        return f"linha {line_number} ({shown(line.description)}): preço un. {money_br(line.unit_price)} → {money_br(unit_price)}"

    def set_quantity(self, line_number: int, quantity: Decimal) -> str:
        """Change how many units the line has."""
        line = self.line(line_number)
        self.lines_by_number[line_number] = line.model_copy(update={"quantity": quantity})
        return (
            f"linha {line_number} ({shown(line.description)}): quantidade "
            f"{plain_number_br(line.quantity)} → {plain_number_br(quantity)} {line.unit}"
        )

    def set_description(self, line_number: int, description: str) -> str:
        """Change the line's text on the PDF."""
        line = self.line(line_number)
        self.lines_by_number[line_number] = line.model_copy(update={"description": description})
        return f'linha {line_number}: descrição "{shown(line.description)}" → "{shown(description)}"'

    def remove_line(self, line_number: int) -> str:
        """Take the line out of the quote."""
        line = self.line(line_number)
        self.lines_by_number[line_number] = None
        return f"linha {line_number} ({shown(line.description)}): tirada do orçamento"

    def add_line(self, description: str, quantity: Decimal, unit: str, unit_price: Decimal) -> str:
        """Put in a new line, priced by hand, at the end."""
        unit_code = unit.strip().upper()
        self.added_lines.append(manual_line(description, quantity, unit_code, unit_price))
        return f"linha nova: {shown(description)}, {plain_number_br(quantity)} {unit_code} a {money_br(unit_price)} cada"

    def price_unpriced_item(self, item_number: int, unit_price: Decimal) -> str:
        """Turn an item no search found into a line priced by hand, at the end."""
        item = self.unpriced_item(item_number)
        self.unpriced_by_number[item_number] = None
        self.added_lines.append(manual_line(item.description, item.quantity, item.unit, unit_price))
        return f"item sem preço {item_number} ({shown(item.description)}): entrou como linha nova a {money_br(unit_price)} cada"

    def line(self, line_number: int) -> QuoteLine:
        """Return the line with this number, refusing one that does not exist or was already taken out."""
        if line_number not in self.lines_by_number:
            raise QuoteChangeError(f"there is no line {line_number}: the quote has {len(self.lines_by_number)} lines")
        line = self.lines_by_number[line_number]
        if line is None:
            raise QuoteChangeError(f"line {line_number} is taken out by an earlier change of this same call")
        return line

    def unpriced_item(self, item_number: int) -> UnpricedItem:
        """Return the item without price with this number, refusing one that does not exist or was already priced."""
        if item_number not in self.unpriced_by_number:
            raise QuoteChangeError(f"there is no item without price number {item_number}: the quote has {len(self.unpriced_by_number)}")
        item = self.unpriced_by_number[item_number]
        if item is None:
            raise QuoteChangeError(f"item without price {item_number} is priced by an earlier change of this same call")
        return item

    def finished(self, issued_on: date) -> Quote:
        """Return the changed quote: the kept lines in their order, then the new ones, dated as given."""
        kept_lines = [line for line in self.lines_by_number.values() if line is not None]
        kept_unpriced = [item for item in self.unpriced_by_number.values() if item is not None]
        return Quote(
            issued_on=issued_on,
            customer_email=self.original_quote.customer_email,
            billing_cnpj=self.original_quote.billing_cnpj,
            delivery_address=self.original_quote.delivery_address,
            markup_percent=self.original_quote.markup_percent,
            lines=kept_lines + self.added_lines,
            unpriced_items=kept_unpriced,
        )


def shown(description: str) -> str:
    """Cut a description for the list of changes, to the short name every message about the quote uses."""
    return cut(description, SHORT_DESCRIPTION_LENGTH)


def manual_line(description: str, quantity: Decimal, unit: str, unit_price: Decimal) -> QuoteLine:
    """Return a line the owner priced by hand: no store code, no listing behind it."""
    return QuoteLine(
        requested_description=description,
        description=description,
        product_code=None,
        unit=unit,
        quantity=quantity,
        unit_price=unit_price,
        similar_note=None,
        price_source=PriceSource.MANUAL,
        online_source=None,
    )
