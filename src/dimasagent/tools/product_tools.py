"""Tools that read the store's products: search by words, and every detail of one product.

The catalog in memory finds the products; their price and stock are read fresh
from Bling for every answer. Prices go to the LLM already written the Brazilian
way ("R$ 1.234,50"), so it copies them instead of formatting numbers.
"""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal

from pydantic import BaseModel, Field

from dimasagent.bling.bling_auth import BlingAuthorizationLostError, BlingTokenRequestError
from dimasagent.bling.bling_client import BlingProductNotFoundError, BlingRequestError
from dimasagent.bling.product_catalog import ProductCatalog
from dimasagent.bling.product_reader import read_current_products, read_product_details
from dimasagent.bling.product_schema import ProductDetails, ProductSummary
from dimasagent.settings import BlingSettings
from dimasagent.tools.tool_schema import Requester, Tool, ToolError

LOGGER = logging.getLogger(__name__)

# Enough to choose from; more would only fill the conversation. The LLM is told when there are more.
MAX_PRODUCTS_SHOWN = 15


class SearchProductsArguments(BaseModel):
    """What the LLM sends to search_products."""

    query: str = Field(
        min_length=1,
        max_length=100,
        description="Words of the product's name, brand or code, e.g. 'disjuntor 20a' or 'fita isolante azul'.",
    )


class ProductDetailsArguments(BaseModel):
    """What the LLM sends to get_product_details."""

    product_id: int = Field(gt=0, description="The product_id that search_products returned.")


class SearchProductsTool(Tool):
    """Find the store's active products by words, with their current price and stock."""

    name = "search_products"
    description = (
        "Search the store's active products by words of the name, brand or code. Every word must start a word "
        "of the product, in any order; accents and case do not matter. Returns current price and available stock. "
        "Catalog names are often abbreviated (DISJ, ELET, CX): when nothing is found, try fewer words, "
        "the start of a word, the singular, the brand or the code."
    )
    arguments_shape = SearchProductsArguments

    def __init__(self, catalog: ProductCatalog, bling_settings: BlingSettings) -> None:
        """Search in this catalog and read fresh prices with these Bling settings."""
        self.catalog = catalog
        self.bling_settings = bling_settings

    def run(self, arguments: SearchProductsArguments, requester: Requester) -> dict:
        """Find the matching products and return the first ones with their current price and stock."""
        with reporting_bling_failures():
            matching_products = self.catalog.search(arguments.query)
            shown_ids = [product.product_id for product in matching_products[:MAX_PRODUCTS_SHOWN]]
            current_products = read_current_products(self.bling_settings, shown_ids)
        products_for_llm = [summary_for_llm(product) for product in current_products]
        result = {"total_found": len(matching_products), "products": products_for_llm}
        if len(matching_products) > MAX_PRODUCTS_SHOWN:
            result["note"] = f"Only the first {MAX_PRODUCTS_SHOWN} in name order: ask what the person needs, or search with more words."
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


def summary_for_llm(product: ProductSummary) -> dict:
    """Write one product of a search the way the LLM reads it."""
    return {
        "product_id": product.product_id,
        "name": product.name,
        "code": product.code,
        "price": brazilian_price(product.price),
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
