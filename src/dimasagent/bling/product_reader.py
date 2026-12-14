"""Read products from Bling into the agent's shapes: a valid token, the GETs, then the conversion.

The tools only call this module, so they never deal with tokens or with
Bling's raw JSON. Names come with stray spaces (" CABO DE ACO", "DISJUNTOR  2P")
and descriptions may come as HTML: both are cleaned here, except in the fields
read for a write (CurrentProduct), which keep what Bling has.
"""

import html
import re
from decimal import Decimal

from dimasagent.bling.bling_auth import ensure_fresh_tokens
from dimasagent.bling.bling_client import (
    fetch_active_products,
    fetch_active_products_by_id,
    fetch_inactive_products,
    fetch_product,
    fetch_products_named,
    fetch_products_with_code,
    fetch_stock_balance,
)
from dimasagent.bling.product_schema import (
    BLING_CONDITION_CODES,
    CurrentProduct,
    Dimensions,
    ProductDetails,
    ProductFields,
    ProductSummary,
)
from dimasagent.settings import BlingSettings

HTML_TAG_PATTERN = re.compile(r"<[^>]+>")
# Descriptions go to the LLM: a long one would only fill the conversation.
MAX_DESCRIPTION_LENGTH = 1000
# Bling's "situacao" for an active product.
ACTIVE_SITUATION = "A"
# Bling's "unidadeMedida" of the dimensions (0 meters, 1 centimeters, 2 millimeters), in centimeters.
CENTIMETERS_PER_DIMENSION_UNIT = {0: Decimal(100), 1: Decimal(1), 2: Decimal("0.1")}
CONDITION_BY_BLING_CODE = {code: condition for condition, code in BLING_CONDITION_CODES.items()}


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


def read_inactive_products(settings: BlingSettings) -> list[ProductSummary]:
    """Read every inactive product of the store."""
    tokens = ensure_fresh_tokens(settings)
    raw_products = fetch_inactive_products(tokens.access_token)
    return [summary_from(raw_product) for raw_product in raw_products]


def read_current_product(settings: BlingSettings, product_id: int) -> CurrentProduct:
    """Read the fields Dimas may write of one product, as Bling has them now."""
    tokens = ensure_fresh_tokens(settings)
    raw_product = fetch_product(tokens.access_token, product_id)
    return CurrentProduct(product_id=raw_product["id"], fields=fields_from(raw_product))


def find_existing_product(settings: BlingSettings, name: str, code: str | None) -> ProductSummary | None:
    """Return a product of any situation with exactly this name, or this code when one is given; None when there is none."""
    tokens = ensure_fresh_tokens(settings)
    # Bling's name filter matches the start of the name: the exact name is among what it returns.
    raw_products = fetch_products_named(tokens.access_token, name)
    if code:
        raw_products += fetch_products_with_code(tokens.access_token, code)
    for raw_product in raw_products:
        if is_same_product(raw_product, name, code):
            return summary_from(raw_product)
    return None


def is_same_product(raw_product: dict, name: str, code: str | None) -> bool:
    """Tell whether a product of Bling's list has this name, or this code, regardless of case and spaces."""
    same_name = clean_name(raw_product["nome"]).casefold() == clean_name(name).casefold()
    same_code = bool(code) and (raw_product["codigo"] or "").strip().casefold() == code.strip().casefold()
    return same_name or same_code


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


def fields_from(raw_product: dict) -> ProductFields:
    """Turn Bling's full product into the fields Dimas may write, with the values Bling has now."""
    raw_stock = raw_product["estoque"]
    raw_taxes = raw_product["tributacao"]
    # model_construct skips validation: this is what the store already has, and old products may not follow today's rules.
    return ProductFields.model_construct(
        name=clean_name(raw_product["nome"]),
        code=raw_product["codigo"] or "",
        price=decimal_from(raw_product["preco"]),
        unit=raw_product["unidade"] or "",
        brand=(raw_product["marca"] or "").strip(),
        barcode=raw_product["gtin"] or "",
        package_barcode=raw_product["gtinEmbalagem"] or "",
        short_description=raw_product["descricaoCurta"] or "",
        extra_description=raw_product["descricaoComplementar"] or "",
        notes=raw_product["observacoes"] or "",
        net_weight_kg=decimal_from(raw_product["pesoLiquido"]),
        gross_weight_kg=decimal_from(raw_product["pesoBruto"]),
        dimensions=dimensions_from(raw_product["dimensoes"]),
        volumes=raw_product["volumes"],
        items_per_box=decimal_from(raw_product["itensPorCaixa"]),
        minimum_stock=decimal_from(raw_stock["minimo"]),
        maximum_stock=decimal_from(raw_stock["maximo"]),
        stock_location=raw_stock["localizacao"] or "",
        # Bling answers the NCM with dots ("8536.20.00") even when it got only the digits.
        ncm=(raw_taxes["ncm"] or "").replace(".", ""),
        cest=(raw_taxes["cest"] or "").replace(".", ""),
        origin=raw_taxes["origem"],
        condition=CONDITION_BY_BLING_CODE.get(raw_product["condicao"], "not_specified"),
        free_shipping=raw_product["freteGratis"],
    )


def dimensions_from(raw_dimensions: dict) -> Dimensions:
    """Read Bling's dimensions in centimeters, whatever unit they were saved in."""
    centimeters_per_unit = CENTIMETERS_PER_DIMENSION_UNIT[raw_dimensions["unidadeMedida"]]
    return Dimensions(
        width_cm=decimal_from(raw_dimensions["largura"]) * centimeters_per_unit,
        height_cm=decimal_from(raw_dimensions["altura"]) * centimeters_per_unit,
        depth_cm=decimal_from(raw_dimensions["profundidade"]) * centimeters_per_unit,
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
