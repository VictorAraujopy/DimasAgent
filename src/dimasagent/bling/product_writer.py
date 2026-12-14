"""Write products in Bling from the agent's shapes: a valid token, the fields turned into Bling's JSON, then the request.

Only the fields that were given go to Bling, so an update never touches the
rest of the product. Every product Dimas creates is simple (no variations),
physical and active.
"""

from decimal import Decimal
from typing import Any

from dimasagent.bling import bling_client
from dimasagent.bling.bling_auth import ensure_fresh_tokens
from dimasagent.bling.product_schema import BLING_CONDITION_CODES, Dimensions, NewProduct, ProductFields
from dimasagent.settings import BlingSettings

# Bling's "tipo" P (product, not service), "formato" S (simple) and "situacao" A (active).
NEW_PRODUCT_BASE = {"tipo": "P", "formato": "S", "situacao": "A"}
# Bling's "unidadeMedida" for dimensions in centimeters.
CENTIMETERS = 1
# Where each field goes in Bling's product JSON: one key, or a key inside a nested object.
BLING_PATH_OF_FIELD: dict[str, tuple[str, ...]] = {
    "name": ("nome",),
    "code": ("codigo",),
    "price": ("preco",),
    "unit": ("unidade",),
    "brand": ("marca",),
    "barcode": ("gtin",),
    "package_barcode": ("gtinEmbalagem",),
    "short_description": ("descricaoCurta",),
    "extra_description": ("descricaoComplementar",),
    "notes": ("observacoes",),
    "net_weight_kg": ("pesoLiquido",),
    "gross_weight_kg": ("pesoBruto",),
    "dimensions": ("dimensoes",),
    "volumes": ("volumes",),
    "items_per_box": ("itensPorCaixa",),
    "minimum_stock": ("estoque", "minimo"),
    "maximum_stock": ("estoque", "maximo"),
    "stock_location": ("estoque", "localizacao"),
    "ncm": ("tributacao", "ncm"),
    "cest": ("tributacao", "cest"),
    "origin": ("tributacao", "origem"),
    "condition": ("condicao",),
    "free_shipping": ("freteGratis",),
}


def create_product(settings: BlingSettings, new_product: NewProduct) -> int:
    """Create a simple, active product with the given fields and return its id in Bling."""
    tokens = ensure_fresh_tokens(settings)
    product_body = {**NEW_PRODUCT_BASE, **bling_body_of(new_product)}
    return bling_client.create_product(tokens.access_token, product_body)


def update_product(settings: BlingSettings, product_id: int, changes: ProductFields) -> None:
    """Write the given fields of one product; the fields left as None stay as they are in Bling."""
    tokens = ensure_fresh_tokens(settings)
    bling_client.update_product(tokens.access_token, product_id, bling_body_of(changes))


def delete_product(settings: BlingSettings, product_id: int) -> None:
    """Remove one product from Bling for good."""
    tokens = ensure_fresh_tokens(settings)
    bling_client.delete_product(tokens.access_token, product_id)


def bling_body_of(fields: ProductFields) -> dict[str, Any]:
    """Write the fields that were given the way Bling takes them, nested where Bling nests them."""
    body: dict[str, Any] = {}
    for field_name, bling_path in BLING_PATH_OF_FIELD.items():
        value = getattr(fields, field_name)
        if value is not None:
            put_at(body, bling_path, bling_value_of(field_name, value))
    return body


def bling_value_of(field_name: str, value: object) -> object:
    """Turn one field's value into what Bling's JSON takes."""
    if field_name == "condition":
        return BLING_CONDITION_CODES[value]
    if isinstance(value, Dimensions):
        return {
            "largura": float(value.width_cm),
            "altura": float(value.height_cm),
            "profundidade": float(value.depth_cm),
            "unidadeMedida": CENTIMETERS,
        }
    if isinstance(value, Decimal):
        return float(value)
    return value


def put_at(body: dict[str, Any], bling_path: tuple[str, ...], value: object) -> None:
    """Put the value in the body at the path, creating the nested object on the way: ("estoque", "minimo")."""
    *parent_keys, last_key = bling_path
    target = body
    for parent_key in parent_keys:
        target = target.setdefault(parent_key, {})
    target[last_key] = value
