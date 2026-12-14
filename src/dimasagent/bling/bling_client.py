"""Read and write products in the Bling API.

Bling allows 3 requests per second per account, shared by every app connected
to the store's account, so every request waits a little before going out,
and a 429 answer is tried again after a pause. This module sends the requests
and returns Bling's JSON as it comes; product_reader and product_writer turn
it into the agent's shapes and back.

Writes, as tested on a test product (2026-12-14): PATCH changes only the keys
it is sent, also inside nested objects (estoque, tributacao, dimensoes), and
DELETE only removes a product already in the "excluído" situation, so a
deletion moves it there first.
"""

import time
from typing import Any

import httpx
from pydantic import SecretStr

BLING_API_URL = "https://api.bling.com.br/Api/v3"
# Same header the token requests send: the account works with JWT tokens.
JWT_HEADERS = {"enable-jwt": "1"}
PAGE_SIZE = 100
# Bling's "criterio" filter of the product list.
ACTIVE_PRODUCTS = 2
INACTIVE_PRODUCTS = 3
EVERY_PRODUCT = 5
# Bling's "situacao" a product must be in before DELETE removes it for good.
DELETED_SITUATION = "E"
# The limit is 3 requests per second (0.34 s apart); 0.4 s leaves some room.
SECONDS_BETWEEN_REQUESTS = 0.4
RATE_LIMITED_STATUS = 429
ATTEMPTS_WHEN_RATE_LIMITED = 3
SECONDS_AFTER_RATE_LIMIT = 2
# Bling's answer when there is no product at the requested path.
NOT_FOUND_STATUS = 404
# Bling's answer to a request it refuses, with the reasons in the body.
REFUSED_STATUS = 400
REQUEST_TIMEOUT_SECONDS = 30
ERROR_BODY_PREVIEW_LENGTH = 300

type Query = dict[str, int | str | list[int] | list[str]]
# A product, or the part of one being written, as Bling's JSON takes it.
type Body = dict[str, Any]


class BlingRequestError(RuntimeError):
    """Bling did not do what was asked; trying again later may work."""


class BlingProductNotFoundError(BlingRequestError):
    """Bling has no product with the requested id."""


class BlingRefusedError(BlingRequestError):
    """Bling refused the request and said why (a duplicated code, a field it does not accept...)."""


def fetch_active_products(access_token: SecretStr) -> list[dict]:
    """Read every active product of the store, page by page."""
    return fetch_every_page(access_token, ACTIVE_PRODUCTS)


def fetch_inactive_products(access_token: SecretStr) -> list[dict]:
    """Read every inactive product of the store, page by page."""
    return fetch_every_page(access_token, INACTIVE_PRODUCTS)


def fetch_every_page(access_token: SecretStr, criterio: int) -> list[dict]:
    """Read every product of one of Bling's lists (active, inactive...), page by page."""
    all_products: list[dict] = []
    page_number = 1
    while True:
        query = {"criterio": criterio, "pagina": page_number, "limite": PAGE_SIZE}
        page_products = get_list(access_token, "/produtos", query)
        all_products.extend(page_products)
        # A page shorter than PAGE_SIZE is the last one: no need to ask for the empty page after it.
        if len(page_products) < PAGE_SIZE:
            return all_products
        page_number += 1


def fetch_active_products_by_id(access_token: SecretStr, product_ids: list[int]) -> list[dict]:
    """Read the list data (price, stock) of the given products in one request; inactive ones are left out."""
    if not product_ids:
        return []
    query = {"idsProdutos[]": product_ids, "criterio": ACTIVE_PRODUCTS, "limite": PAGE_SIZE}
    return get_list(access_token, "/produtos", query)


def fetch_products_named(access_token: SecretStr, name: str) -> list[dict]:
    """Read the products of any situation whose name starts with the given name (Bling's name filter)."""
    query = {"nome": name, "criterio": EVERY_PRODUCT, "limite": PAGE_SIZE}
    return get_list(access_token, "/produtos", query)


def fetch_products_with_code(access_token: SecretStr, code: str) -> list[dict]:
    """Read the products of any situation with exactly this code."""
    query = {"codigos[]": [code], "criterio": EVERY_PRODUCT, "limite": PAGE_SIZE}
    return get_list(access_token, "/produtos", query)


def fetch_product(access_token: SecretStr, product_id: int) -> dict:
    """Read every field of one product."""
    path = f"/produtos/{product_id}"
    response = send_within_rate_limit(access_token, "GET", path)
    ensure_success(response, "GET", path)
    return response.json()["data"]


def fetch_stock_balance(access_token: SecretStr, product_id: int) -> dict:
    """Read the physical and available stock of one product."""
    balances = get_list(access_token, "/estoques/saldos", {"idsProdutos[]": [product_id]})
    # For an unknown id Bling answers 200 with an empty list.
    if not balances:
        raise BlingProductNotFoundError(f"Bling has no stock balance for product {product_id}")
    return balances[0]


def create_product(access_token: SecretStr, product: Body) -> int:
    """Create a product and return the id Bling gave it."""
    response = send_within_rate_limit(access_token, "POST", "/produtos", body=product)
    ensure_success(response, "POST", "/produtos")
    return response.json()["data"]["id"]


def update_product(access_token: SecretStr, product_id: int, changes: Body) -> None:
    """Change only the given keys of a product; every other key, nested ones too, stays as it is."""
    path = f"/produtos/{product_id}"
    response = send_within_rate_limit(access_token, "PATCH", path, body=changes)
    ensure_success(response, "PATCH", path)


def delete_product(access_token: SecretStr, product_id: int) -> None:
    """Remove a product for good: Bling first needs it in the "excluído" situation, then DELETE removes it."""
    situation_path = f"/produtos/{product_id}/situacoes"
    moved = send_within_rate_limit(access_token, "PATCH", situation_path, body={"situacao": DELETED_SITUATION})
    ensure_success(moved, "PATCH", situation_path)
    product_path = f"/produtos/{product_id}"
    removed = send_within_rate_limit(access_token, "DELETE", product_path)
    try:
        ensure_success(removed, "DELETE", product_path)
    except BlingRequestError as delete_error:
        # The first step worked: the product is out of sale, in Bling's "excluídos", and the error must say so.
        raise BlingRequestError(f"{delete_error} (the product was left among Bling's deleted ones)") from delete_error


def get_list(access_token: SecretStr, path: str, query: Query) -> list[dict]:
    """GET a Bling list and return its items."""
    response = send_within_rate_limit(access_token, "GET", path, query=query)
    ensure_success(response, "GET", path)
    return response.json()["data"]


def ensure_success(response: httpx.Response, method: str, path: str) -> None:
    """Raise the error that says what went wrong when Bling did not do what was asked."""
    if response.is_success:
        return
    if response.status_code == NOT_FOUND_STATUS:
        raise BlingProductNotFoundError(f"Bling found no product at {method} {path}")
    if response.status_code == REFUSED_STATUS:
        raise BlingRefusedError(refusal_reasons(response))
    raise BlingRequestError(f"Bling answered {response.status_code} to {method} {path}: {response.text[:ERROR_BODY_PREVIEW_LENGTH]}")


def refusal_reasons(response: httpx.Response) -> str:
    """Return what Bling said when it refused: its message and the reason given for each field."""
    try:
        error = response.json()["error"]
    except (ValueError, KeyError, TypeError):
        return f"Bling refused the request: {response.text[:ERROR_BODY_PREVIEW_LENGTH]}"
    field_reasons = [field["msg"] for field in flattened(error.get("fields", [])) if "msg" in field]
    return " ".join([error.get("message", ""), *field_reasons]).strip()


def flattened(fields: list) -> list[dict]:
    """Return an error's fields as one flat list: Bling sometimes sends them as a list of lists."""
    flat_fields: list[dict] = []
    for item in fields:
        if isinstance(item, list):
            flat_fields.extend(item)
        else:
            flat_fields.append(item)
    return flat_fields


def send_within_rate_limit(
    access_token: SecretStr, method: str, path: str, query: Query | None = None, body: Body | None = None
) -> httpx.Response:
    """Send a request to Bling after a short pause, waiting and trying again while Bling says the limit was hit."""
    for _ in range(ATTEMPTS_WHEN_RATE_LIMITED):
        time.sleep(SECONDS_BETWEEN_REQUESTS)
        response = send_request(access_token, method, path, query, body)
        if response.status_code != RATE_LIMITED_STATUS:
            return response
        time.sleep(SECONDS_AFTER_RATE_LIMIT)
    return response


def send_request(access_token: SecretStr, method: str, path: str, query: Query | None, body: Body | None) -> httpx.Response:
    """Send one authenticated request to the Bling API; a write that gets no answer is not sent again."""
    headers = {"Authorization": f"Bearer {access_token.get_secret_value()}", **JWT_HEADERS}
    url = f"{BLING_API_URL}{path}"
    try:
        return httpx.request(method, url, params=query, json=body, headers=headers, timeout=REQUEST_TIMEOUT_SECONDS)
    except httpx.HTTPError as network_error:
        raise BlingRequestError(f"Bling unreachable on {method} {path}: {network_error}") from network_error
