"""Tools that read the store's products: search by words, list many by stock, list the inactive ones, and every detail of one product.

A search finds the products in the catalog in memory and reads their price and
stock fresh from Bling. The stock list counts and lists straight from the
catalog: no request to Bling, and its stock is at most CATALOG_MAX_AGE old.
Both come in pages, and the LLM asks for the next one when the person wants
more. Prices go to the LLM already written the Brazilian way ("R$ 1.234,50"),
so it copies them instead of formatting numbers.
"""

import logging
import math
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from dimasagent.bling.bling_auth import BlingAuthorizationLostError, BlingTokenRequestError
from dimasagent.bling.bling_client import BlingProductNotFoundError, BlingRequestError
from dimasagent.bling.product_catalog import ProductCatalog, product_matches
from dimasagent.bling.product_reader import read_current_products, read_inactive_products, read_product_details
from dimasagent.bling.product_schema import ProductDetails, ProductSummary
from dimasagent.bling.text_search import words_of
from dimasagent.settings import BlingSettings
from dimasagent.tools.tool_schema import Requester, Tool, ToolError

LOGGER = logging.getLogger(__name__)

# Enough to choose from, and all read fresh from Bling in one request; the LLM offers the next page.
SEARCH_PAGE_SIZE = 15
# A family of products at a glance. Measured on the real catalog: a page adds about 3,000 tokens to the conversation.
STOCK_LIST_PAGE_SIZE = 50


class SearchProductsArguments(BaseModel):
    """What the LLM sends to search_products."""

    query: str = Field(
        min_length=1,
        max_length=100,
        description="Words of the product's name, brand or code, e.g. 'disjuntor 20a' or 'fita isolante azul'.",
    )
    page: int = Field(default=1, ge=1, description="Which page of the results to read, starting at 1.")


class ListStockArguments(BaseModel):
    """What the LLM sends to list_stock."""

    stock_filter: Literal["in_stock", "out_of_stock", "all"] = Field(
        default="in_stock",
        description="in_stock: available stock above zero. out_of_stock: zero or negative. all: both.",
    )
    words: str = Field(
        default="",
        max_length=100,
        description="Optional: only the products with these words, matched like in search_products, e.g. 'disjuntor'. "
        "Empty: the whole catalog.",
    )
    page: int = Field(default=1, ge=1, description="Which page to read, starting at 1.")


class ListInactiveProductsArguments(BaseModel):
    """What the LLM sends to list_inactive_products."""

    words: str = Field(
        default="",
        max_length=100,
        description="Optional: only the inactive products with these words, matched like in search_products. Empty: all of them.",
    )
    page: int = Field(default=1, ge=1, description="Which page to read, starting at 1.")


class ProductDetailsArguments(BaseModel):
    """What the LLM sends to get_product_details."""

    product_id: int = Field(gt=0, description="The product_id that search_products returned.")


class SearchProductsTool(Tool):
    """Find the store's active products by words, with their current price and stock."""

    name = "search_products"
    description = (
        "Search the store's active products by words of the name, brand or code. Every word must start a word "
        f"of the product, in any order; accents and case do not matter. Returns current price and available stock, {SEARCH_PAGE_SIZE} per page. "
        "Catalog names are often abbreviated (DISJ, ELET, CX): when nothing is found, try fewer words, "
        "the start of a word, the singular, the brand or the code."
    )
    arguments_shape = SearchProductsArguments

    def __init__(self, catalog: ProductCatalog, bling_settings: BlingSettings) -> None:
        """Search in this catalog and read fresh prices with these Bling settings."""
        self.catalog = catalog
        self.bling_settings = bling_settings

    def run(self, arguments: SearchProductsArguments, requester: Requester) -> dict:
        """Find the matching products and return one page of them, with their current price and stock."""
        with reporting_bling_failures():
            matching_products = self.catalog.search(arguments.query)
        total_pages = page_count(len(matching_products), SEARCH_PAGE_SIZE)
        ensure_page_exists(arguments.page, total_pages)
        page_ids = [product.product_id for product in page_of(matching_products, arguments.page, SEARCH_PAGE_SIZE)]
        with reporting_bling_failures():
            current_products = read_current_products(self.bling_settings, page_ids)
        result = {
            "total_found": len(matching_products),
            "page": arguments.page,
            "total_pages": total_pages,
            "products": [summary_for_llm(product) for product in current_products],
        }
        if arguments.page < total_pages:
            result["note"] = "More on the next pages: show the ones that fit, then offer the next page or a search with more words."
        return result


class ListStockTool(Tool):
    """List many products at once by their stock, with the counts, straight from the catalog in memory."""

    name = "list_stock"
    description = (
        f"List the store's active products by stock, in name order, {STOCK_LIST_PAGE_SIZE} per page, with how many are "
        "in stock and out of stock. Optionally only the products with some words, matched like in search_products. "
        "Use it for the whole stock or many products at once: what is out of stock, how many breakers are in stock, "
        "every cable the store has. The stock is the catalog's, read stock_read_minutes_ago minutes ago: for the "
        "current price or stock of one product, use search_products."
    )
    arguments_shape = ListStockArguments

    def __init__(self, catalog: ProductCatalog) -> None:
        """List from this catalog."""
        self.catalog = catalog

    def run(self, arguments: ListStockArguments, requester: Requester) -> dict:
        """Count the products with the words by stock, and return one page of the ones the filter asks for."""
        with reporting_bling_failures():
            products_with_words = self.products_with(arguments.words)
        chosen_products = products_by_stock(arguments.stock_filter, products_with_words)
        total_pages = page_count(len(chosen_products), STOCK_LIST_PAGE_SIZE)
        ensure_page_exists(arguments.page, total_pages)
        page_products = page_of(chosen_products, arguments.page, STOCK_LIST_PAGE_SIZE)
        result = {
            "matching_products": len(products_with_words),
            "in_stock": len(products_by_stock("in_stock", products_with_words)),
            "out_of_stock": len(products_by_stock("out_of_stock", products_with_words)),
            "stock_read_minutes_ago": round(self.catalog.age_in_seconds() / 60),
            "page": arguments.page,
            "total_pages": total_pages,
            "products": [stock_line_for_llm(product) for product in page_products],
        }
        if arguments.page < total_pages:
            result["note"] = "Show this page with the counts, then offer the next page or a list narrowed by words."
        return result

    def products_with(self, words: str) -> list[ProductSummary]:
        """Return the products with these words, or the whole catalog when no words were given."""
        if not words.strip():
            return self.catalog.every_product()
        return self.catalog.search(words)


class ListInactiveProductsTool(Tool):
    """List the store's inactive products, read now from Bling: the ones to look at in a clean-up."""

    name = "list_inactive_products"
    description = (
        f"List the store's inactive products (out of sale, still kept in Bling), in name order, {STOCK_LIST_PAGE_SIZE} "
        "per page, optionally only the ones with some words. Use it to clean up: show them, and delete with "
        "delete_products the ones the person chooses. Reads Bling now, so it takes a few seconds."
    )
    arguments_shape = ListInactiveProductsArguments

    def __init__(self, bling_settings: BlingSettings) -> None:
        """Read from Bling with these settings."""
        self.bling_settings = bling_settings

    def run(self, arguments: ListInactiveProductsArguments, requester: Requester) -> dict:
        """Read the inactive products, keep the ones with the words, and return one page of them."""
        with reporting_bling_failures():
            inactive_products = read_inactive_products(self.bling_settings)
        chosen_products = sorted(with_words(arguments.words, inactive_products), key=lambda product: product.name.casefold())
        total_pages = page_count(len(chosen_products), STOCK_LIST_PAGE_SIZE)
        ensure_page_exists(arguments.page, total_pages)
        result = {
            "inactive_products": len(chosen_products),
            "page": arguments.page,
            "total_pages": total_pages,
            "products": [stock_line_for_llm(product) for product in page_of(chosen_products, arguments.page, STOCK_LIST_PAGE_SIZE)],
        }
        if arguments.page < total_pages:
            result["note"] = "Show this page with the count, then offer the next page or a list narrowed by words."
        return result


class ProductDetailsTool(Tool):
    """Read everything about one product."""

    name = "get_product_details"
    description = (
        "Read every detail of one product: price, unit, brand, barcode, descriptions, NCM, and stock "
        "(available, physical, minimum and where it is kept). Use the product_id from search_products."
    )
    arguments_shape = ProductDetailsArguments

    def __init__(self, bling_settings: BlingSettings) -> None:
        """Read from Bling with these settings."""
        self.bling_settings = bling_settings

    def run(self, arguments: ProductDetailsArguments, requester: Requester) -> dict:
        """Read the product from Bling and return its details."""
        with reporting_bling_failures():
            try:
                details = read_product_details(self.bling_settings, arguments.product_id)
            except BlingProductNotFoundError as not_found_error:
                raise ToolError(f"there is no product with id {arguments.product_id}") from not_found_error
        return details_for_llm(details)


@contextmanager
def reporting_bling_failures() -> Iterator[None]:
    """Turn a Bling failure inside the block into a ToolError the LLM can explain to the person."""
    try:
        yield
    except BlingAuthorizationLostError as lost_error:
        LOGGER.error("Bling authorization lost, run scripts/bling_authorize.py: %s", lost_error)
        raise ToolError("the access to the store system was lost: tell the person the developer must reconnect it") from lost_error
    except (BlingRequestError, BlingTokenRequestError) as bling_error:
        LOGGER.warning("Bling failed: %s", bling_error)
        raise ToolError("the store system did not answer: tell the person to try again in a few minutes") from bling_error


def with_words(words: str, products: list[ProductSummary]) -> list[ProductSummary]:
    """Keep the products whose name or code matches every word, or all of them when no words were given."""
    typed_words = words_of(words)
    if not typed_words:
        return products
    return [product for product in products if product_matches(typed_words, product)]


def products_by_stock(stock_filter: str, products: list[ProductSummary]) -> list[ProductSummary]:
    """Keep the products the filter asks for: in_stock (above zero), out_of_stock (zero or negative) or all."""
    if stock_filter == "in_stock":
        return [product for product in products if product.available_stock > 0]
    if stock_filter == "out_of_stock":
        return [product for product in products if product.available_stock <= 0]
    return products


def page_count(product_count: int, page_size: int) -> int:
    """Return how many pages the products fill; with none, there is still page 1, empty."""
    return max(1, math.ceil(product_count / page_size))


def ensure_page_exists(page: int, total_pages: int) -> None:
    """Refuse a page past the last one, saying which is the last, so the LLM can ask again."""
    if page > total_pages:
        raise ToolError(f"page {page} does not exist, the last one is {total_pages}")


def page_of(products: list[ProductSummary], page: int, page_size: int) -> list[ProductSummary]:
    """Return the products of one page: page 1 holds the first page_size."""
    first_index = (page - 1) * page_size
    return products[first_index : first_index + page_size]


def summary_for_llm(product: ProductSummary) -> dict:
    """Write one product of a search the way the LLM reads it."""
    return {
        "product_id": product.product_id,
        "name": product.name,
        "code": product.code,
        "price": brazilian_price(product.price),
        "available_stock": json_number(product.available_stock),
    }


def stock_line_for_llm(product: ProductSummary) -> dict:
    """Write one product of a stock list the way the LLM reads it, without the price, which may be old here."""
    return {
        "product_id": product.product_id,
        "name": product.name,
        "code": product.code,
        "available_stock": json_number(product.available_stock),
    }


def details_for_llm(details: ProductDetails) -> dict:
    """Write a product's details the way the LLM reads them."""
    return {
        "product_id": details.product_id,
        "name": details.name,
        "code": details.code,
        "price": brazilian_price(details.price),
        "unit": details.unit,
        "brand": details.brand,
        "barcode": details.barcode,
        "short_description": details.short_description,
        "extra_description": details.extra_description,
        "ncm": details.ncm,
        "available_stock": json_number(details.available_stock),
        "physical_stock": json_number(details.physical_stock),
        "minimum_stock": json_number(details.minimum_stock),
        "stock_location": details.stock_location,
        "active": details.active,
    }


def brazilian_price(amount: Decimal) -> str:
    """Write an amount the way Brazilians read it: R$ 1.234,50."""
    us_style = f"{amount:,.2f}"
    whole_part, cents = us_style.split(".")
    return f"R$ {whole_part.replace(',', '.')},{cents}"


def json_number(quantity: Decimal) -> int | float:
    """Turn a quantity into a JSON number: 5 stays 5, and 2.5 meters of cable stay 2.5."""
    if quantity == quantity.to_integral_value():
        return int(quantity)
    return float(quantity)
