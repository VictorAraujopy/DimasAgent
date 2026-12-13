"""Tests for the product tools, with the catalog and Bling replaced by invented products."""

from decimal import Decimal

import pytest

from dimasagent.bling.bling_auth import BlingAuthorizationLostError
from dimasagent.bling.bling_client import BlingProductNotFoundError, BlingRequestError
from dimasagent.bling.product_schema import ProductSummary
from dimasagent.tools import product_tools
from dimasagent.tools.product_tools import (
    MAX_PRODUCTS_SHOWN,
    ProductDetailsArguments,
    ProductDetailsTool,
    SearchProductsArguments,
    SearchProductsTool,
    brazilian_price,
    json_number,
)
from dimasagent.tools.tool_schema import Requester, ToolError
from fake_settings import bling_settings

REQUESTER = Requester(user_id=111, name="Teste")


def product(product_id: int, price: str = "1", stock: str = "0") -> ProductSummary:
    """An invented product with the given price and stock."""
    return ProductSummary(product_id=product_id, name=f"PRODUTO {product_id}", code="", price=Decimal(price), available_stock=Decimal(stock))


class FakeCatalog:
    """Stands in for ProductCatalog: every search finds the given products, or raises the given error."""

    def __init__(self, found: list[ProductSummary], error: Exception | None = None) -> None:
        self.found = found
        self.error = error

    def search(self, query: str) -> list[ProductSummary]:
        """Return the prepared products, or raise the prepared error."""
        if self.error is not None:
            raise self.error
        return self.found


def search(monkeypatch: pytest.MonkeyPatch, catalog: FakeCatalog, current_products: list[ProductSummary]) -> dict:
    """Run search_products where Bling returns the given current products, and return what the LLM reads."""
    monkeypatch.setattr(product_tools, "read_current_products", lambda settings, product_ids: current_products)
    tool = SearchProductsTool(catalog, bling_settings())
    return tool.run(SearchProductsArguments(query="qualquer"), REQUESTER)


def test_a_search_shows_the_current_price_and_stock_from_bling(monkeypatch: pytest.MonkeyPatch) -> None:
    """The catalog only finds: the price and stock shown are the ones Bling returns now."""
    catalog = FakeCatalog([product(1, price="9.99", stock="0")])

    result = search(monkeypatch, catalog, current_products=[product(1, price="1234.5", stock="7")])

    assert result == {
        "total_found": 1,
        "products": [{"product_id": 1, "name": "PRODUTO 1", "code": "", "price": "R$ 1.234,50", "available_stock": 7}],
    }


def test_a_big_search_shows_the_first_ones_and_says_there_are_more(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only the first MAX_PRODUCTS_SHOWN are read from Bling, and the LLM is told to narrow the search."""
    many_products = [product(number) for number in range(1, 41)]
    asked_ids: list[list[int]] = []

    def fake_read(settings: object, product_ids: list[int]) -> list[ProductSummary]:
        asked_ids.append(product_ids)
        return [product(product_id) for product_id in product_ids]

    monkeypatch.setattr(product_tools, "read_current_products", fake_read)
    result = SearchProductsTool(FakeCatalog(many_products), bling_settings()).run(SearchProductsArguments(query="x"), REQUESTER)

    assert asked_ids == [list(range(1, MAX_PRODUCTS_SHOWN + 1))]
    assert result["total_found"] == 40
    assert len(result["products"]) == MAX_PRODUCTS_SHOWN
    assert "note" in result


def test_bling_down_becomes_a_tool_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """The LLM is told to have the person try again later."""
    catalog = FakeCatalog([], error=BlingRequestError("Bling answered 503"))

    with pytest.raises(ToolError, match="try again"):
        search(monkeypatch, catalog, current_products=[])


def test_a_lost_authorization_tells_the_person_the_developer_must_reconnect(monkeypatch: pytest.MonkeyPatch) -> None:
    """This one needs the developer, not a retry."""
    catalog = FakeCatalog([], error=BlingAuthorizationLostError("invalid_grant"))

    with pytest.raises(ToolError, match="developer"):
        search(monkeypatch, catalog, current_products=[])


def test_details_of_an_unknown_product_say_so(monkeypatch: pytest.MonkeyPatch) -> None:
    """A wrong id is not reported as Bling being down."""

    def not_found(settings: object, product_id: int) -> None:
        raise BlingProductNotFoundError("404")

    monkeypatch.setattr(product_tools, "read_product_details", not_found)
    tool = ProductDetailsTool(bling_settings())

    with pytest.raises(ToolError, match="no product with id 42"):
        tool.run(ProductDetailsArguments(product_id=42), REQUESTER)


@pytest.mark.parametrize(
    ("amount", "written"),
    [("1234.5", "R$ 1.234,50"), ("8", "R$ 8,00"), ("0.5", "R$ 0,50"), ("1000000", "R$ 1.000.000,00")],
)
def test_prices_are_written_the_brazilian_way(amount: str, written: str) -> None:
    """Thousands with a point, cents with a comma, always two decimals."""
    assert brazilian_price(Decimal(amount)) == written


def test_whole_quantities_stay_whole_and_fractions_stay_fractions() -> None:
    """5 pieces stay 5; 2.5 meters of cable stay 2.5."""
    assert json_number(Decimal("5.000")) == 5
    assert json_number(Decimal("2.5")) == 2.5
