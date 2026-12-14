"""Tests for the product tools, with the catalog and Bling replaced by invented products."""

from decimal import Decimal

import pytest

from dimasagent.bling.bling_auth import BlingAuthorizationLostError
from dimasagent.bling import product_catalog
from dimasagent.bling.bling_client import BlingProductNotFoundError, BlingRequestError
from dimasagent.bling.product_catalog import ProductCatalog
from dimasagent.bling.product_schema import ProductSummary
from dimasagent.tools import product_tools
from dimasagent.tools.product_tools import (
    SEARCH_PAGE_SIZE,
    STOCK_LIST_PAGE_SIZE,
    ListInactiveProductsArguments,
    ListInactiveProductsTool,
    ListStockArguments,
    ListStockTool,
    ProductDetailsArguments,
    ProductDetailsTool,
    SearchProductsArguments,
    SearchProductsTool,
    brazilian_price,
    json_number,
)
from dimasagent.tools.tool_schema import Requester, ToolError
from fake_settings import bling_settings

REQUESTER = Requester(user_id=111, name="Teste", chat_id=111, message_text="")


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
        "page": 1,
        "total_pages": 1,
        "products": [{"product_id": 1, "name": "PRODUTO 1", "code": "", "price": "R$ 1.234,50", "available_stock": 7}],
    }


# Three pages of search results: two full ones, and ten products on the last.
FOUND_COUNT = 2 * SEARCH_PAGE_SIZE + 10


def search_page(monkeypatch: pytest.MonkeyPatch, page: int) -> tuple[dict, list[list[int]]]:
    """Ask for one page of a search that finds FOUND_COUNT products; return the result and the ids read from Bling."""
    found_products = [product(number) for number in range(1, FOUND_COUNT + 1)]
    asked_ids: list[list[int]] = []

    def fake_read(settings: object, product_ids: list[int]) -> list[ProductSummary]:
        asked_ids.append(product_ids)
        return [product(product_id) for product_id in product_ids]

    monkeypatch.setattr(product_tools, "read_current_products", fake_read)
    tool = SearchProductsTool(FakeCatalog(found_products), bling_settings())
    result = tool.run(SearchProductsArguments(query="x", page=page), REQUESTER)
    return result, asked_ids


def test_a_big_search_shows_the_first_page_and_says_there_are_more(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only the first SEARCH_PAGE_SIZE are read from Bling, and the LLM is told about the next pages."""
    result, asked_ids = search_page(monkeypatch, page=1)

    assert asked_ids == [list(range(1, SEARCH_PAGE_SIZE + 1))]
    assert (result["total_found"], result["page"], result["total_pages"]) == (FOUND_COUNT, 1, 3)
    assert "note" in result


def test_the_next_page_reads_its_own_products_fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    """Page 2 asks Bling for its products, so their price and stock are current too."""
    result, asked_ids = search_page(monkeypatch, page=2)

    assert asked_ids == [list(range(SEARCH_PAGE_SIZE + 1, 2 * SEARCH_PAGE_SIZE + 1))]
    assert result["page"] == 2


def test_the_last_search_page_has_the_rest_and_no_note(monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing comes after it, so the LLM is not told to offer more."""
    result, _ = search_page(monkeypatch, page=3)

    assert [listed["product_id"] for listed in result["products"]] == list(range(2 * SEARCH_PAGE_SIZE + 1, FOUND_COUNT + 1))
    assert "note" not in result


def test_a_search_page_past_the_end_says_which_is_the_last(monkeypatch: pytest.MonkeyPatch) -> None:
    """The LLM can correct itself."""
    with pytest.raises(ToolError, match="the last one is 3"):
        search_page(monkeypatch, page=4)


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


def stocked(product_id: int, name: str, stock: str) -> ProductSummary:
    """An invented product with a name and a stock; the price does not matter in a stock list."""
    return ProductSummary(product_id=product_id, name=name, code="", price=Decimal("1"), available_stock=Decimal(stock))


SMALL_STORE = [
    stocked(1, "TOMADA 10A", stock="0"),
    stocked(2, "CABO FLEX 2,5MM", stock="120.5"),
    stocked(3, "DISJUNTOR 1P 20A", stock="-2"),
    stocked(4, "DISJUNTOR 2P 20A", stock="4"),
]


def list_stock(monkeypatch: pytest.MonkeyPatch, store: list[ProductSummary], **arguments: object) -> dict:
    """Run list_stock on a real catalog read from the invented store, and return what the LLM reads."""
    monkeypatch.setattr(product_catalog, "read_active_products", lambda settings: store)
    tool = ListStockTool(ProductCatalog(bling_settings()))
    return tool.run(ListStockArguments.model_validate(arguments), REQUESTER)


def test_the_stock_list_counts_everything_and_lists_what_is_in_stock_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """In name order, without the price, saying how old the stock is."""
    result = list_stock(monkeypatch, SMALL_STORE)

    assert result == {
        "matching_products": 4,
        "in_stock": 2,
        "out_of_stock": 2,
        "stock_read_minutes_ago": 0,
        "page": 1,
        "total_pages": 1,
        "products": [
            {"product_id": 2, "name": "CABO FLEX 2,5MM", "code": "", "available_stock": 120.5},
            {"product_id": 4, "name": "DISJUNTOR 2P 20A", "code": "", "available_stock": 4},
        ],
    }


def test_out_of_stock_means_zero_or_negative(monkeypatch: pytest.MonkeyPatch) -> None:
    """A negative balance (sold or reserved beyond what is on the shelf) is out of stock too."""
    result = list_stock(monkeypatch, SMALL_STORE, stock_filter="out_of_stock")

    assert [listed["product_id"] for listed in result["products"]] == [3, 1]


def test_words_narrow_the_list_and_the_counts(monkeypatch: pytest.MonkeyPatch) -> None:
    """Matched like a search: here only the two breakers count."""
    result = list_stock(monkeypatch, SMALL_STORE, words="disjuntor", stock_filter="all")

    assert (result["matching_products"], result["in_stock"], result["out_of_stock"]) == (2, 1, 1)
    assert [listed["product_id"] for listed in result["products"]] == [3, 4]


def test_a_long_list_comes_in_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each page holds STOCK_LIST_PAGE_SIZE in name order; only a page with more after it carries the note."""
    big_store = [stocked(number, f"PRODUTO {number:03d}", stock="1") for number in range(1, 2 * STOCK_LIST_PAGE_SIZE + 21)]

    second_page = list_stock(monkeypatch, big_store, page=2)
    last_page = list_stock(monkeypatch, big_store, page=3)

    assert second_page["total_pages"] == 3
    assert second_page["products"][0]["product_id"] == STOCK_LIST_PAGE_SIZE + 1
    assert "note" in second_page
    assert len(last_page["products"]) == 20
    assert "note" not in last_page


def test_a_page_past_the_end_says_which_is_the_last(monkeypatch: pytest.MonkeyPatch) -> None:
    """The LLM can correct itself."""
    with pytest.raises(ToolError, match="the last one is 1"):
        list_stock(monkeypatch, SMALL_STORE, page=2)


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


def list_inactive(monkeypatch: pytest.MonkeyPatch, inactive_products: list[ProductSummary], **arguments: object) -> dict:
    """Run list_inactive_products where Bling has these inactive products, and return what the LLM reads."""
    monkeypatch.setattr(product_tools, "read_inactive_products", lambda settings: inactive_products)
    tool = ListInactiveProductsTool(bling_settings())
    return tool.run(ListInactiveProductsArguments.model_validate(arguments), REQUESTER)


def test_inactive_products_are_listed_in_name_order_with_their_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    """The ids are there so the person can choose which ones to delete."""
    result = list_inactive(monkeypatch, SMALL_STORE)

    assert result["inactive_products"] == 4
    assert [line["product_id"] for line in result["products"]] == [2, 3, 4, 1]
    assert "note" not in result


def test_words_narrow_the_inactive_list(monkeypatch: pytest.MonkeyPatch) -> None:
    """Same matching as the search: every word in the name or code."""
    result = list_inactive(monkeypatch, SMALL_STORE, words="disj 20a")

    assert [line["product_id"] for line in result["products"]] == [3, 4]


def test_a_long_inactive_list_comes_in_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    """Page by page like the stock list, saying there is more."""
    many = [stocked(number, f"PRODUTO {number:03d}", stock="0") for number in range(1, STOCK_LIST_PAGE_SIZE + 6)]

    result = list_inactive(monkeypatch, many, page=2)

    assert (result["page"], result["total_pages"], len(result["products"])) == (2, 2, 5)
