"""Tests for applying the owner's changes to an invented quote, and for the shape the LLM writes them in."""

from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from dimasagent.quotes.change_schema import ChangeKind, QuoteChange
from dimasagent.quotes.quote_changes import QuoteChangeError, apply_changes
from dimasagent.quotes.quote_schema import PriceSource
from fake_quotes import CUSTOMER_CNPJ, DISC_LISTING, invented_quote

REVISION_DATE = date(2026, 12, 20)


def change(kind: ChangeKind, **fields: object) -> QuoteChange:
    """A change as the LLM would write it, through the same validation."""
    return QuoteChange.model_validate({"kind": kind, **fields})


def test_a_new_price_is_set_by_hand_and_the_total_follows() -> None:
    """The line keeps its listing, so where it was first priced is not lost."""
    changed = apply_changes(invented_quote(), [change(ChangeKind.SET_PRICE, line_number=2, unit_price="2.00")], REVISION_DATE)

    disc_line = changed.quote.lines[1]
    assert (disc_line.unit_price, disc_line.price_source, disc_line.online_source) == (Decimal("2.00"), PriceSource.MANUAL, DISC_LISTING)
    assert changed.quote.items_total == Decimal("249.00")
    assert changed.change_texts == ["linha 2 (disco de corte 4.1/2): preço un. R$ 2,39 → R$ 2,00"]


def test_quantity_and_description_change_and_say_what_they_were() -> None:
    """The list shows each value before and after, for the owner to check."""
    changes = [
        change(ChangeKind.SET_QUANTITY, line_number=1, quantity="12"),
        change(ChangeKind.SET_DESCRIPTION, line_number=1, description="Disjuntor DIN bipolar 20A"),
    ]

    changed = apply_changes(invented_quote(), changes, REVISION_DATE)

    breaker_line = changed.quote.lines[0]
    assert (breaker_line.quantity, breaker_line.description, breaker_line.price_source) == (
        Decimal("12"), "Disjuntor DIN bipolar 20A", PriceSource.BLING,
    )
    assert changed.change_texts == [
        "linha 1 (DISJ DIN 2P 20A): quantidade 10 → 12 UN",
        'linha 1: descrição "DISJ DIN 2P 20A" → "Disjuntor DIN bipolar 20A"',
    ]


def test_numbers_are_those_before_the_changes_whatever_their_order() -> None:
    """Taking line 1 out does not turn line 2 into line 1."""
    changes = [change(ChangeKind.REMOVE_LINE, line_number=1), change(ChangeKind.SET_PRICE, line_number=2, unit_price="2.00")]

    changed = apply_changes(invented_quote(), changes, REVISION_DATE)

    assert [line.description for line in changed.quote.lines] == ["disco de corte 4.1/2"]
    assert changed.quote.lines[0].unit_price == Decimal("2.00")


def test_a_line_that_does_not_exist_or_was_taken_out_is_refused() -> None:
    """Nothing is half applied: the whole call fails, with a reason the LLM can explain."""
    with pytest.raises(QuoteChangeError, match="there is no line 3"):
        apply_changes(invented_quote(), [change(ChangeKind.REMOVE_LINE, line_number=3)], REVISION_DATE)
    twice_removed = [change(ChangeKind.REMOVE_LINE, line_number=1), change(ChangeKind.SET_QUANTITY, line_number=1, quantity="2")]
    with pytest.raises(QuoteChangeError, match="taken out by an earlier change"):
        apply_changes(invented_quote(), twice_removed, REVISION_DATE)


def test_a_new_line_goes_at_the_end_priced_by_hand() -> None:
    """A line the owner adds has no store code and no listing."""
    new_line = change(ChangeKind.ADD_LINE, description="Fita isolante 20m", quantity="5", unit="un", unit_price="7.50")

    changed = apply_changes(invented_quote(), [new_line], REVISION_DATE)

    added = changed.quote.lines[-1]
    assert (added.description, added.unit, added.price_source, added.online_source) == ("Fita isolante 20m", "UN", PriceSource.MANUAL, None)
    assert changed.change_texts == ["linha nova: Fita isolante 20m, 5 UN a R$ 7,50 cada"]


def test_an_item_without_price_becomes_a_line_once() -> None:
    """It leaves the list of items without price, with the customer's quantity and unit."""
    price_spring = change(ChangeKind.PRICE_UNPRICED_ITEM, unpriced_item_number=1, unit_price="30")

    changed = apply_changes(invented_quote(), [price_spring], REVISION_DATE)

    spring_line = changed.quote.lines[-1]
    assert (spring_line.description, spring_line.quantity, spring_line.unit_price) == ("mola de tração", Decimal("2"), Decimal("30"))
    assert changed.quote.unpriced_items == []
    assert changed.change_texts == ["item sem preço 1 (mola de tração): entrou como linha nova a R$ 30,00 cada"]
    with pytest.raises(QuoteChangeError, match="priced by an earlier change"):
        apply_changes(invented_quote(), [price_spring, price_spring], REVISION_DATE)


def test_the_revision_is_dated_and_keeps_the_customer_and_the_markup() -> None:
    """Only the lines change; who the quote is for stays."""
    changed = apply_changes(invented_quote(), [change(ChangeKind.REMOVE_LINE, line_number=2)], REVISION_DATE)

    assert changed.quote.issued_on == REVISION_DATE
    assert (changed.quote.billing_cnpj, changed.quote.markup_percent) == (CUSTOMER_CNPJ, Decimal("30"))


def test_a_change_must_fill_exactly_the_fields_of_its_kind() -> None:
    """A missing field, or one its kind does not take, means the LLM mixed two changes up."""
    with pytest.raises(ValidationError, match="set_price takes exactly these fields: line_number, unit_price"):
        change(ChangeKind.SET_PRICE, line_number=2)
    with pytest.raises(ValidationError, match="set_price takes exactly these fields"):
        change(ChangeKind.SET_PRICE, line_number=2, unit_price="2.00", quantity="5")


def test_a_price_takes_cents_and_nothing_smaller() -> None:
    """"1.200" read as one real twenty would be caught by the owner; 1.2345 is never a price."""
    assert change(ChangeKind.SET_PRICE, line_number=1, unit_price=1200.5).unit_price == Decimal("1200.5")
    with pytest.raises(ValidationError):
        change(ChangeKind.SET_PRICE, line_number=1, unit_price="1.2345")
    with pytest.raises(ValidationError):
        change(ChangeKind.SET_PRICE, line_number=1, unit_price="0")
