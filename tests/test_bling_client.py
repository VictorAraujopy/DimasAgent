"""Tests for the GET requests to Bling, with the API replaced by invented answers."""

import httpx
import pytest
from pydantic import SecretStr

from dimasagent.bling import bling_client
from dimasagent.bling.bling_client import (
    BlingProductNotFoundError,
    BlingRequestError,
    fetch_active_products,
    fetch_active_products_by_id,
    fetch_product,
    fetch_stock_balance,
)

ACCESS_TOKEN = SecretStr("test-access")


class FakeBlingApi:
    """Stands in for httpx.get: hands out the scripted answers in order and keeps every request."""

    def __init__(self, answers: list[httpx.Response]) -> None:
        self.answers = list(answers)
        self.requests: list[tuple[str, dict, dict]] = []

    def get(self, url: str, params: dict, headers: dict[str, str], timeout: float) -> httpx.Response:
        """Record the request and return the next scripted answer."""
        self.requests.append((url, params, headers))
        return self.answers.pop(0)


def list_answer(item_count: int) -> httpx.Response:
    """A Bling list answer with the given number of invented items."""
    return httpx.Response(200, json={"data": [{"id": number} for number in range(item_count)]})


def refuse_writes(*args: object, **kwargs: object) -> None:
    """Fail the test: Bling is read only."""
    raise AssertionError("only GET may be sent to Bling")


@pytest.fixture
def pauses(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Replace the pauses with a record of them, and fail on any request other than GET."""
    recorded_pauses: list[float] = []
    monkeypatch.setattr(bling_client.time, "sleep", recorded_pauses.append)
    for write_method in ("post", "put", "patch", "delete"):
        monkeypatch.setattr(bling_client.httpx, write_method, refuse_writes)
    return recorded_pauses


def use_fake_api(monkeypatch: pytest.MonkeyPatch, answers: list[httpx.Response]) -> FakeBlingApi:
    """Send this test's GETs to a fake API with these answers."""
    fake_api = FakeBlingApi(answers)
    monkeypatch.setattr(bling_client.httpx, "get", fake_api.get)
    return fake_api


def test_active_products_are_read_page_by_page_until_a_short_page(monkeypatch: pytest.MonkeyPatch, pauses: list[float]) -> None:
    """A full page asks for the next one; the short page ends the list without asking for an empty one."""
    fake_api = use_fake_api(monkeypatch, [list_answer(100), list_answer(30)])

    products = fetch_active_products(ACCESS_TOKEN)

    assert len(products) == 130
    assert [params["pagina"] for _, params, _ in fake_api.requests] == [1, 2]
    for url, params, headers in fake_api.requests:
        assert url == f"{bling_client.BLING_API_URL}/produtos"
        assert params["criterio"] == bling_client.ACTIVE_PRODUCTS
        assert headers == {"Authorization": "Bearer test-access", "enable-jwt": "1"}


def test_products_by_id_come_in_one_request_filtered_to_active(monkeypatch: pytest.MonkeyPatch, pauses: list[float]) -> None:
    """All ids go in the same request, so a search costs one GET."""
    fake_api = use_fake_api(monkeypatch, [list_answer(2)])

    fetch_active_products_by_id(ACCESS_TOKEN, [11, 12])

    _, params, _ = fake_api.requests[0]
    assert params["idsProdutos[]"] == [11, 12]
    assert params["criterio"] == bling_client.ACTIVE_PRODUCTS


def test_no_ids_means_no_request(monkeypatch: pytest.MonkeyPatch, pauses: list[float]) -> None:
    """An empty search does not spend a request."""
    fake_api = use_fake_api(monkeypatch, [])

    assert fetch_active_products_by_id(ACCESS_TOKEN, []) == []
    assert fake_api.requests == []


def test_an_unknown_product_is_reported_as_not_found(monkeypatch: pytest.MonkeyPatch, pauses: list[float]) -> None:
    """Bling answers 404 to GET /produtos/{id} for an id it does not have."""
    use_fake_api(monkeypatch, [httpx.Response(404, json={"error": {"type": "RESOURCE_NOT_FOUND"}})])

    with pytest.raises(BlingProductNotFoundError):
        fetch_product(ACCESS_TOKEN, 999)


def test_an_unknown_product_has_no_stock_balance(monkeypatch: pytest.MonkeyPatch, pauses: list[float]) -> None:
    """For the stock, Bling answers an empty list instead of 404."""
    use_fake_api(monkeypatch, [httpx.Response(200, json={"data": []})])

    with pytest.raises(BlingProductNotFoundError):
        fetch_stock_balance(ACCESS_TOKEN, 999)


def test_a_rate_limited_request_waits_and_tries_again(monkeypatch: pytest.MonkeyPatch, pauses: list[float]) -> None:
    """A 429 is the shared account limit: wait 2 s and send the same request again."""
    fake_api = use_fake_api(monkeypatch, [httpx.Response(429), list_answer(1)])

    products = fetch_active_products_by_id(ACCESS_TOKEN, [11])

    assert len(products) == 1
    assert len(fake_api.requests) == 2
    assert bling_client.SECONDS_AFTER_RATE_LIMIT in pauses


def test_every_request_waits_before_going_out(monkeypatch: pytest.MonkeyPatch, pauses: list[float]) -> None:
    """One short pause per request keeps the account under 3 requests per second."""
    use_fake_api(monkeypatch, [list_answer(100), list_answer(5)])

    fetch_active_products(ACCESS_TOKEN)

    assert pauses == [bling_client.SECONDS_BETWEEN_REQUESTS] * 2


def test_an_error_answer_becomes_a_bling_request_error(monkeypatch: pytest.MonkeyPatch, pauses: list[float]) -> None:
    """A 500 is reported with its status and path, to be tried again later."""
    use_fake_api(monkeypatch, [httpx.Response(500, text="internal error")])

    with pytest.raises(BlingRequestError, match="500 to GET /produtos"):
        fetch_active_products(ACCESS_TOKEN)
