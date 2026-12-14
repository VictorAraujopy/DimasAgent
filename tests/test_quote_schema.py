"""Tests for the copy of BudgetAgent's quote contract: line totals, quote totals, rounding and where an online price was seen."""

from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from dimasagent.quotes.quote_schema import OnlineSource, PriceSource, Quote, QuoteLine, UnpricedItem, to_cents

LISTING = OnlineSource(
    store="Loja Exemplo",
    listing_title="Cabo Flexível 2,5mm Rolo 100m",
    listing_url="https://exemplo.com/cabo",
    listing_price=Decimal("250.00"),
    units_per_listing=100,
    listings_to_buy=1,
    unit_cost=Decimal("2.5"),
)


def line(
    quantity: str, unit_price: str, price_source: PriceSource = PriceSource.BLING, online_source: OnlineSource | None = None
) -> QuoteLine:
    """Return an invented quote line."""
    return QuoteLine(
        requested_description="cabo flexível 2,5mm",
        description="CABO FLEXIVEL 2,5MM",
        product_code=None,
        unit="MT",
        quantity=Decimal(quantity),
        unit_price=Decimal(unit_price),
        similar_note=None,
        price_source=price_source,
        online_source=online_source,
    )


def quote_with(lines: list[QuoteLine], unpriced_items: list[UnpricedItem]) -> Quote:
    """Return an invented quote with these lines."""
    return Quote(
        issued_on=date(2026, 12, 14),
        customer_email="compras@exemplo.com.br",
        billing_cnpj=None,
        delivery_address=None,
        markup_percent=Decimal("30"),
        lines=lines,
        unpriced_items=unpriced_items,
    )


def test_to_cents_rounds_halves_up() -> None:
    assert to_cents(Decimal("2.345")) == Decimal("2.35")
    assert to_cents(Decimal("2.344")) == Decimal("2.34")


def test_line_total_is_the_unit_price_times_the_quantity_in_cents() -> None:
    assert line("2.5", "3.33").line_total == Decimal("8.33")
    assert line("2000", "0.23").line_total == Decimal("460.00")


def test_quote_totals_add_up_the_lines() -> None:
    quote = quote_with([line("2.5", "3.33"), line("10", "12.50")], [])

    assert quote.items_total == Decimal("133.33")
    assert quote.quantity_sum == Decimal("12.5")


def test_quote_without_lines_totals_zero() -> None:
    unpriced = UnpricedItem(description="mola de tração", quantity=Decimal(1), unit="UN")

    assert quote_with([], [unpriced]).items_total == Decimal(0)


def test_online_line_needs_its_source_and_bling_line_has_none() -> None:
    with pytest.raises(ValidationError, match="online_source"):
        line("1", "3.25", PriceSource.ONLINE, online_source=None)
    with pytest.raises(ValidationError, match="online_source"):
        line("1", "3.25", PriceSource.BLING, online_source=LISTING)


def test_line_priced_by_hand_may_keep_the_listing_or_have_none() -> None:
    assert line("1", "3.00", PriceSource.MANUAL, online_source=LISTING).online_source == LISTING
    assert line("1", "3.00", PriceSource.MANUAL, online_source=None).online_source is None


def test_quote_refuses_fields_outside_the_contract() -> None:
    quote_json = quote_with([line("1", "3.25")], []).model_dump(mode="json")
    quote_json["number"] = "AG-1"

    with pytest.raises(ValidationError, match="number"):
        Quote.model_validate(quote_json)
