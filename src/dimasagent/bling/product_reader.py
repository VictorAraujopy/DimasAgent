"""Read products from Bling into the agent's shapes: a valid token, the GETs, then the conversion.

The tools only call this module, so they never deal with tokens or with
Bling's raw JSON. Names come with stray spaces (" CABO DE ACO", "DISJUNTOR  2P")
and descriptions may come as HTML: both are cleaned here.
"""

import html
import re
from decimal import Decimal

from dimasagent.bling.bling_auth import ensure_fresh_tokens
from dimasagent.bling.bling_client import (
    fetch_active_products,
    fetch_active_products_by_id,
    fetch_product,
    fetch_stock_balance,
)
from dimasagent.bling.product_schema import ProductDetails, ProductSummary
from dimasagent.settings import BlingSettings

HTML_TAG_PATTERN = re.compile(r"<[^>]+>")
# Descriptions go to the LLM: a long one would only fill the conversation.
MAX_DESCRIPTION_LENGTH = 1000
# Bling's "situacao" for an active product.
ACTIVE_SITUATION = "A"


def read_active_products(settings: BlingSettings) -> list[ProductSummary]:
    """Read every active product of the store."""
    tokens = ensure_fresh_tokens(settings)
    raw_products = fetch_active_products(tokens.access_token)
    return [summary_from(raw_product) for raw_product in raw_products]


def read_current_products(settings: BlingSettings, product_ids: list[int]) -> list[ProductSummary]:
    """Read the current price and stock of the given products, in the order of the ids; inactive ones are left out."""
    tokens = ensure_fresh_tokens(settings)
    raw_products = fetch_active_products_by_id(tokens.access_token, product_ids)
    summaries_by_id = {raw_product["id"]: summary_from(raw_product) for raw_product in raw_products}
    return [summaries_by_id[product_id] for product_id in product_ids if product_id in summaries_by_id]


def read_product_details(settings: BlingSettings, product_id: int) -> ProductDetails:
    """Read everything about one product, with its current stock."""
    tokens = ensure_fresh_tokens(settings)
    raw_product = fetch_product(tokens.access_token, product_id)
    raw_balance = fetch_stock_balance(tokens.access_token, product_id)
    return details_from(raw_product, raw_balance)


def summary_from(raw_product: dict) -> ProductSummary:
    """Turn one product of Bling's list into a ProductSummary."""
    return ProductSummary(
        product_id=raw_product["id"],
        name=clean_name(raw_product["nome"]),
        code=raw_product["codigo"] or "",
        price=decimal_from(raw_product["preco"]),
        available_stock=decimal_from(raw_product["estoque"]["saldoVirtualTotal"]),
    )


def details_from(raw_product: dict, raw_balance: dict) -> ProductDetails:
    """Turn Bling's full product and its stock balance into ProductDetails."""
    raw_stock = raw_product["estoque"]
    return ProductDetails(
        product_id=raw_product["id"],
        name=clean_name(raw_product["nome"]),
        code=raw_product["codigo"] or "",
        price=decimal_from(raw_product["preco"]),
        unit=raw_product["unidade"] or "",
        brand=(raw_product["marca"] or "").strip(),
        barcode=raw_product["gtin"] or "",
        short_description=plain_text(raw_product["descricaoCurta"] or ""),
        extra_description=plain_text(raw_product["descricaoComplementar"] or ""),
        ncm=raw_product["tributacao"]["ncm"] or "",
        available_stock=decimal_from(raw_balance["saldoVirtualTotal"]),
        physical_stock=decimal_from(raw_balance["saldoFisicoTotal"]),
        minimum_stock=decimal_from(raw_stock["minimo"]),
        stock_location=raw_stock["localizacao"] or "",
        active=raw_product["situacao"] == ACTIVE_SITUATION,
    )


def clean_name(raw_name: str) -> str:
    """Drop the spaces around a name and squeeze the repeated ones inside it."""
    return " ".join(raw_name.split())


def plain_text(raw_description: str) -> str:
    """Turn a description that may be HTML into short plain text."""
    without_tags = HTML_TAG_PATTERN.sub(" ", raw_description)
    readable_text = " ".join(html.unescape(without_tags).split())
    if len(readable_text) <= MAX_DESCRIPTION_LENGTH:
        return readable_text
    return readable_text[:MAX_DESCRIPTION_LENGTH] + "…"


def decimal_from(json_number: int | float) -> Decimal:
    """Turn a JSON number into an exact Decimal: going through str keeps 12.9 as 12.9, not 12.9000000000000003."""
    return Decimal(str(json_number))
