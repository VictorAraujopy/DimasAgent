"""Read products and stock from the Bling API, with GET requests only.

Bling allows 3 requests per second per account, shared by every app connected
to the store's account, so every request waits a little before going out,
and a 429 answer is tried again after a pause. This module returns Bling's
JSON as it comes; product_reader turns it into the agent's shapes.
"""

import time

import httpx
from pydantic import SecretStr

BLING_API_URL = "https://api.bling.com.br/Api/v3"
# Same header the token requests send: the account works with JWT tokens.
JWT_HEADERS = {"enable-jwt": "1"}
PAGE_SIZE = 100
# Bling's "criterio" filter: 2 means active products only.
ACTIVE_PRODUCTS = 2
# The limit is 3 requests per second (0.34 s apart); 0.4 s leaves some room.
SECONDS_BETWEEN_REQUESTS = 0.4
RATE_LIMITED_STATUS = 429
ATTEMPTS_WHEN_RATE_LIMITED = 3
SECONDS_AFTER_RATE_LIMIT = 2
# Bling's answer to GET /produtos/{id} when there is no such product.
NOT_FOUND_STATUS = 404
REQUEST_TIMEOUT_SECONDS = 30
ERROR_BODY_PREVIEW_LENGTH = 300

type Query = dict[str, int | list[int]]


class BlingRequestError(RuntimeError):
    """Bling did not answer a read; trying again later may work."""


class BlingProductNotFoundError(BlingRequestError):
    """Bling has no product with the requested id."""


def fetch_active_products(access_token: SecretStr) -> list[dict]:
    """Read every active product of the store, page by page."""
    all_products: list[dict] = []
    page_number = 1
    while True:
        query = {"criterio": ACTIVE_PRODUCTS, "pagina": page_number, "limite": PAGE_SIZE}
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


def fetch_product(access_token: SecretStr, product_id: int) -> dict:
    """Read every field of one product."""
    path = f"/produtos/{product_id}"
    response = get_within_rate_limit(access_token, path, {})
    if response.status_code == NOT_FOUND_STATUS:
        raise BlingProductNotFoundError(f"Bling has no product with id {product_id}")
    ensure_success(response, path)
    return response.json()["data"]


def fetch_stock_balance(access_token: SecretStr, product_id: int) -> dict:
    """Read the physical and available stock of one product."""
    balances = get_list(access_token, "/estoques/saldos", {"idsProdutos[]": [product_id]})
    # For an unknown id Bling answers 200 with an empty list.
    if not balances:
        raise BlingProductNotFoundError(f"Bling has no stock balance for product {product_id}")
    return balances[0]


def get_list(access_token: SecretStr, path: str, query: Query) -> list[dict]:
    """GET a Bling list and return its items."""
    response = get_within_rate_limit(access_token, path, query)
    ensure_success(response, path)
    return response.json()["data"]


def ensure_success(response: httpx.Response, path: str) -> None:
    """Raise when Bling answered a GET with an error."""
    if not response.is_success:
        raise BlingRequestError(f"Bling answered {response.status_code} to GET {path}: {response.text[:ERROR_BODY_PREVIEW_LENGTH]}")


def get_within_rate_limit(access_token: SecretStr, path: str, query: Query) -> httpx.Response:
    """GET from Bling after a short pause, waiting and trying again while Bling says the limit was hit."""
    for _ in range(ATTEMPTS_WHEN_RATE_LIMITED):
        time.sleep(SECONDS_BETWEEN_REQUESTS)
        response = send_get(access_token, path, query)
        if response.status_code != RATE_LIMITED_STATUS:
            return response
        time.sleep(SECONDS_AFTER_RATE_LIMIT)
    return response


def send_get(access_token: SecretStr, path: str, query: Query) -> httpx.Response:
    """Send one authenticated GET to the Bling API."""
    headers = {"Authorization": f"Bearer {access_token.get_secret_value()}", **JWT_HEADERS}
    try:
        return httpx.get(f"{BLING_API_URL}{path}", params=query, headers=headers, timeout=REQUEST_TIMEOUT_SECONDS)
    except httpx.HTTPError as network_error:
        raise BlingRequestError(f"Bling unreachable on GET {path}: {network_error}") from network_error
