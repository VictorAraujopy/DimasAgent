"""Apply the owner's changes to a quote: new prices, quantities and descriptions, lines taken out or put in, a new margin.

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
from dimasagent.quotes.quote_schema import PriceSource, Quote, QuoteLine, UnpricedItem, to_cents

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


class QuoteMarginError(ValueError):
    """A new margin cannot be applied: the quote has no online line whose price follows the margin."""


class RepricedQuote(NamedTuple):
    """The quote with its online lines repriced at a new margin, and one Portuguese sentence per part of the change."""

    quote: Quote
    change_texts: list[str]


def apply_margin(quote: Quote, margin_percent: Decimal, issued_on: date) -> RepricedQuote:
    """Reprice the online lines from their unit cost at a new margin, keep the other lines, and date the result."""
    if not has_online_line(quote):
        raise QuoteMarginError(
            "this quote has no line priced online whose price follows the margin: Bling prices are the store's own, "
            "and a price set by hand stays as it was set; to change those, use change_quote with set_price"
        )
    numbered_lines = list(enumerate(quote.lines, start=1))
    repriced_lines = [repriced_line(line, margin_percent) for _, line in numbered_lines]
    repriced_quote = quote.model_copy(
        update={"issued_on": issued_on, "markup_percent": margin_percent, "lines": repriced_lines}
    )
    change_texts = [margin_change_text(quote.markup_percent, margin_percent)]
    change_texts += line_price_change_texts(numbered_lines, repriced_lines)
    change_texts += kept_lines_texts(numbered_lines)
    return RepricedQuote(quote=repriced_quote, change_texts=change_texts)


def has_online_line(quote: Quote) -> bool:
    """Tell whether a line is still priced online, so its price follows the margin."""
    return any(line.price_source == PriceSource.ONLINE for line in quote.lines)


def repriced_line(line: QuoteLine, margin_percent: Decimal) -> QuoteLine:
    """Return an online line at its unit cost plus the new margin, rounded to cents; any other line as it is."""
    if line.price_source != PriceSource.ONLINE:
        return line
    markup_factor = 1 + margin_percent / 100
    # From the cost, never from the current price: repeated margin changes never pile up rounding.
    return line.model_copy(update={"unit_price": to_cents(line.online_source.unit_cost * markup_factor)})


def margin_change_text(margin_before: Decimal, margin_after: Decimal) -> str:
    """Say how the margin over online prices changed: margem sobre os preços da internet: 30% → 15%."""
    return f"margem sobre os preços da internet: {plain_number_br(margin_before)}% → {plain_number_br(margin_after)}%"


def line_price_change_texts(numbered_lines: list[tuple[int, QuoteLine]], repriced_lines: list[QuoteLine]) -> list[str]:
    """Say, for each online line whose price changed, its old and new unit price."""
    change_texts = []
    for (line_number, line_before), line_after in zip(numbered_lines, repriced_lines, strict=True):
        if line_after.unit_price != line_before.unit_price:
            change_texts.append(
                f"linha {line_number} ({shown(line_before.description)}): preço un. "
                f"{money_br(line_before.unit_price)} → {money_br(line_after.unit_price)}"
            )
    return change_texts


def kept_lines_texts(numbered_lines: list[tuple[int, QuoteLine]]) -> list[str]:
    """Say which lines kept their price, and why: from Bling, or priced by hand."""
    kept_texts = []
    bling_numbers = line_numbers_from(numbered_lines, PriceSource.BLING)
    manual_numbers = line_numbers_from(numbered_lines, PriceSource.MANUAL)
    if bling_numbers:
        kept_texts.append(f"{lines_label(bling_numbers)} do Bling {kept_verb(bling_numbers)} com o preço do cadastro")
    if manual_numbers:
        kept_texts.append(
            f"{lines_label(manual_numbers)} com preço definido à mão {kept_verb(manual_numbers)} com esse preço"
        )
    return kept_texts


def line_numbers_from(numbered_lines: list[tuple[int, QuoteLine]], price_source: PriceSource) -> list[int]:
    """Return the numbers of the lines whose price came from this source."""
    return [line_number for line_number, line in numbered_lines if line.price_source == price_source]


def lines_label(line_numbers: list[int]) -> str:
    """Name the lines by their numbers: linha 2, or linhas 1, 4."""
    numbers_text = ", ".join(str(line_number) for line_number in line_numbers)
    if len(line_numbers) == 1:
        return f"linha {numbers_text}"
    return f"linhas {numbers_text}"


def kept_verb(line_numbers: list[int]) -> str:
    """Return "ficou" for one line and "ficaram" for several."""
    if len(line_numbers) == 1:
        return "ficou"
    return "ficaram"
