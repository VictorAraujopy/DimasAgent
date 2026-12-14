"""Tests for the requests to Bling, with the API replaced by invented answers: no test reaches the network."""

import httpx
import pytest
from pydantic import SecretStr

from dimasagent.bling import bling_client
from dimasagent.bling.bling_client import (
    BlingProductNotFoundError,
    BlingRefusedError,
    BlingRequestError,
    create_product,
    delete_product,
    fetch_active_products,
    fetch_active_products_by_id,
    fetch_inactive_products,
    fetch_product,
    fetch_products_named,
    fetch_products_with_code,
    fetch_stock_balance,
    update_product,
)

ACCESS_TOKEN = SecretStr("test-access")


class FakeBlingApi:
    """Stands in for httpx.request: hands out the scripted answers in order and keeps every request."""

    def __init__(self, answers: list[httpx.Response | Exception]) -> None:
        self.answers = list(answers)
        self.requests: list[dict] = []

    def request(self, method: str, url: str, params: dict | None, json: dict | None, headers: dict[str, str], timeout: float) -> httpx.Response:
        """Record the request and return the next scripted answer, or raise it."""
        path = url.removeprefix(bling_client.BLING_API_URL)
        self.requests.append({"method": method, "path": path, "params": params, "json": json, "headers": headers})
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def list_answer(item_count: int) -> httpx.Response:
    """A Bling list answer with the given number of invented items."""
    return httpx.Response(200, json={"data": [{"id": number} for number in range(item_count)]})


def refuse_network(*args: object, **kwargs: object) -> None:
    """Fail the test: a request got past the fake API."""
    raise AssertionError("a test tried to reach the real Bling API")


@pytest.fixture
def pauses(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Replace the pauses with a record of them, and fail on any request that does not go to a fake API."""
    recorded_pauses: list[float] = []
    monkeypatch.setattr(bling_client.time, "sleep", recorded_pauses.append)
    monkeypatch.setattr(bling_client.httpx, "request", refuse_network)
    return recorded_pauses


def use_fake_api(monkeypatch: pytest.MonkeyPatch, answers: list[httpx.Response | Exception]) -> FakeBlingApi:
    """Send this test's requests to a fake API with these answers."""
    fake_api = FakeBlingApi(answers)
    monkeypatch.setattr(bling_client.httpx, "request", fake_api.request)
    return fake_api


def test_active_products_are_read_page_by_page_until_a_short_page(monkeypatch: pytest.MonkeyPatch, pauses: list[float]) -> None:
    """A full page asks for the next one; the short page ends the list without asking for an empty one."""
    fake_api = use_fake_api(monkeypatch, [list_answer(100), list_answer(30)])

    products = fetch_active_products(ACCESS_TOKEN)

    assert len(products) == 130
    assert [request["params"]["pagina"] for request in fake_api.requests] == [1, 2]
    for request in fake_api.requests:
        assert (request["method"], request["path"]) == ("GET", "/produtos")
        assert request["params"]["criterio"] == bling_client.ACTIVE_PRODUCTS
        assert request["headers"] == {"Authorization": "Bearer test-access", "enable-jwt": "1"}


def test_inactive_products_come_from_bling_s_inactive_list(monkeypatch: pytest.MonkeyPatch, pauses: list[float]) -> None:
    """The clean-up list asks Bling for criterio 3, the inactive products."""
    fake_api = use_fake_api(monkeypatch, [list_answer(2)])

    assert len(fetch_inactive_products(ACCESS_TOKEN)) == 2
    assert fake_api.requests[0]["params"]["criterio"] == bling_client.INACTIVE_PRODUCTS


def test_products_by_id_come_in_one_request_filtered_to_active(monkeypatch: pytest.MonkeyPatch, pauses: list[float]) -> None:
    """All ids go in the same request, so a search costs one GET."""
    fake_api = use_fake_api(monkeypatch, [list_answer(2)])

    fetch_active_products_by_id(ACCESS_TOKEN, [11, 12])

    params = fake_api.requests[0]["params"]
    assert params["idsProdutos[]"] == [11, 12]
    assert params["criterio"] == bling_client.ACTIVE_PRODUCTS


def test_no_ids_means_no_request(monkeypatch: pytest.MonkeyPatch, pauses: list[float]) -> None:
    """An empty search does not spend a request."""
    fake_api = use_fake_api(monkeypatch, [])

    assert fetch_active_products_by_id(ACCESS_TOKEN, []) == []
    assert fake_api.requests == []


def test_existing_products_are_looked_up_by_name_and_code_in_every_situation(monkeypatch: pytest.MonkeyPatch, pauses: list[float]) -> None:
    """Before creating, Bling is asked for the name and the exact code, among active, inactive and deleted products."""
    fake_api = use_fake_api(monkeypatch, [list_answer(1), list_answer(1)])

    fetch_products_named(ACCESS_TOKEN, "FITA ISOLANTE")
    fetch_products_with_code(ACCESS_TOKEN, "FT-01")

    name_params, code_params = (request["params"] for request in fake_api.requests)
    assert name_params["nome"] == "FITA ISOLANTE"
    assert code_params["codigos[]"] == ["FT-01"]
    assert name_params["criterio"] == code_params["criterio"] == bling_client.EVERY_PRODUCT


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


def test_a_new_product_is_posted_and_its_id_returned(monkeypatch: pytest.MonkeyPatch, pauses: list[float]) -> None:
    """POST /produtos with the body as it is; Bling answers 201 with the new id."""
    fake_api = use_fake_api(monkeypatch, [httpx.Response(201, json={"data": {"id": 77, "warnings": []}})])

    product_id = create_product(ACCESS_TOKEN, {"nome": "FITA", "tipo": "P"})

    assert product_id == 77
    assert fake_api.requests[0]["method"] == "POST"
    assert fake_api.requests[0]["json"] == {"nome": "FITA", "tipo": "P"}


def test_an_update_patches_only_the_keys_it_gets(monkeypatch: pytest.MonkeyPatch, pauses: list[float]) -> None:
    """PATCH /produtos/{id} with just the changes: Bling keeps every other key."""
    fake_api = use_fake_api(monkeypatch, [httpx.Response(200, json={"data": {"id": 5}})])

    update_product(ACCESS_TOKEN, 5, {"estoque": {"minimo": 3}})

    assert (fake_api.requests[0]["method"], fake_api.requests[0]["path"]) == ("PATCH", "/produtos/5")
    assert fake_api.requests[0]["json"] == {"estoque": {"minimo": 3}}


def test_a_deletion_moves_the_product_to_deleted_and_then_removes_it(monkeypatch: pytest.MonkeyPatch, pauses: list[float]) -> None:
    """Bling only removes a product in the "excluído" situation, so the situation changes first."""
    fake_api = use_fake_api(monkeypatch, [httpx.Response(204), httpx.Response(204)])

    delete_product(ACCESS_TOKEN, 5)

    sent = [(request["method"], request["path"], request["json"]) for request in fake_api.requests]
    assert sent == [("PATCH", "/produtos/5/situacoes", {"situacao": "E"}), ("DELETE", "/produtos/5", None)]


def test_deleting_an_unknown_product_stops_before_the_delete(monkeypatch: pytest.MonkeyPatch, pauses: list[float]) -> None:
    """A 404 on the situation change means there is nothing to delete: no DELETE goes out."""
    fake_api = use_fake_api(monkeypatch, [httpx.Response(404, json={"error": {"type": "RESOURCE_NOT_FOUND"}})])

    with pytest.raises(BlingProductNotFoundError):
        delete_product(ACCESS_TOKEN, 5)
    assert len(fake_api.requests) == 1


def test_a_failed_delete_says_the_product_was_left_among_the_deleted(monkeypatch: pytest.MonkeyPatch, pauses: list[float]) -> None:
    """When only the second step fails, the product is already out of sale, and the error must tell."""
    use_fake_api(monkeypatch, [httpx.Response(204), httpx.Response(500, text="erro")])

    with pytest.raises(BlingRequestError, match="left among Bling's deleted ones"):
        delete_product(ACCESS_TOKEN, 5)


def test_a_refusal_carries_bling_s_message_and_the_reason_of_each_field(monkeypatch: pytest.MonkeyPatch, pauses: list[float]) -> None:
    """A 400 brings Bling's own words; the fields may come as a list of lists, as seen on a real refusal."""
    refusal = {
        "error": {
            "type": "VALIDATION_ERROR",
            "message": "Não foi possível salvar o produto.",
            "description": "Problemas de validação.",
            "fields": [[{"code": 12, "msg": "O código já existe."}], {"code": 13, "msg": "Unidade inválida."}],
        }
    }
    use_fake_api(monkeypatch, [httpx.Response(400, json=refusal)])

    with pytest.raises(BlingRefusedError) as refused:
        create_product(ACCESS_TOKEN, {"nome": "FITA"})
    assert str(refused.value) == "Não foi possível salvar o produto. O código já existe. Unidade inválida."


def test_a_refusal_without_json_shows_the_start_of_the_body(monkeypatch: pytest.MonkeyPatch, pauses: list[float]) -> None:
    """When the body is not Bling's error JSON, its start is the reason."""
    use_fake_api(monkeypatch, [httpx.Response(400, text="bad request")])

    with pytest.raises(BlingRefusedError, match="bad request"):
        update_product(ACCESS_TOKEN, 5, {"preco": 1.0})


def test_a_write_without_an_answer_is_not_sent_again(monkeypatch: pytest.MonkeyPatch, pauses: list[float]) -> None:
    """The network failed: Bling may have created the product, so sending it again could create it twice."""
    fake_api = use_fake_api(monkeypatch, [httpx.ConnectError("no route")])

    with pytest.raises(BlingRequestError, match="unreachable on POST /produtos"):
        create_product(ACCESS_TOKEN, {"nome": "FITA"})
    assert len(fake_api.requests) == 1
