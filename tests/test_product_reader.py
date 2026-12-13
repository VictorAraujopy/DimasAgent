"""Tests for turning Bling's product JSON into the agent's shapes, with invented products."""

from decimal import Decimal

import pytest
from pydantic import SecretStr

from dimasagent.bling import product_reader
from dimasagent.bling.bling_auth import BlingTokens
from dimasagent.bling.product_reader import details_from, plain_text, read_current_products, summary_from
from fake_settings import bling_settings


def raw_list_product(product_id: int, name: str, price: float, stock: float) -> dict:
    """A product the way Bling's product list sends it."""
    return {
        "id": product_id,
        "nome": name,
        "codigo": "",
        "preco": price,
        "precoCusto": 1.0,
        "estoque": {"saldoVirtualTotal": stock},
        "tipo": "P",
        "situacao": "A",
        "formato": "S",
        "descricaoCurta": "",
        "imagemURL": "",
    }


def raw_full_product() -> dict:
    """An invented product the way GET /produtos/{id} sends it, cost and supplier included."""
    return {
        "id": 77,
        "nome": "  TOMADA  2P+T 10A  BRANCA ",
        "codigo": "TOM10",
        "preco": 12.9,
        "unidade": "UN",
        "marca": "MARCA X ",
        "gtin": "7890000000001",
        "descricaoCurta": "<p>Tomada <b>padrão</b> &amp; segura</p>",
        "descricaoComplementar": "",
        "situacao": "A",
        "estoque": {"minimo": 5, "maximo": 0, "crossdocking": 0, "localizacao": "Corredor 3", "saldoVirtualTotal": 8},
        "tributacao": {"ncm": "8536.69.90"},
        "fornecedor": {"precoCusto": 6.1, "contato": {"nome": "FORNECEDOR INVENTADO LTDA"}},
    }


def test_a_list_product_gets_a_clean_name_and_an_exact_price() -> None:
    """Stray spaces go away, an empty code stays empty, and 12.9 stays exactly 12.9."""
    summary = summary_from(raw_list_product(1, " CABO  FLEX 2,5MM ", 12.9, -3))

    assert summary.name == "CABO FLEX 2,5MM"
    assert summary.code == ""
    assert summary.price == Decimal("12.9")
    assert summary.available_stock == Decimal("-3")


def test_details_keep_what_the_team_asks_and_drop_purchase_data() -> None:
    """HTML becomes plain text, the brand loses its trailing space, and no cost or supplier gets through."""
    details = details_from(raw_full_product(), {"saldoFisicoTotal": 10, "saldoVirtualTotal": 8})

    assert details.name == "TOMADA 2P+T 10A BRANCA"
    assert details.brand == "MARCA X"
    assert details.short_description == "Tomada padrão & segura"
    assert details.physical_stock == Decimal("10")
    assert details.available_stock == Decimal("8")
    assert details.stock_location == "Corredor 3"
    assert details.active is True
    assert "6.1" not in details.model_dump_json()
    assert "FORNECEDOR" not in details.model_dump_json()


def test_a_long_description_is_cut() -> None:
    """Descriptions go to the LLM, so they are kept short."""
    description = plain_text("x" * 5000)

    assert len(description) == product_reader.MAX_DESCRIPTION_LENGTH + 1
    assert description.endswith("…")


def test_current_products_keep_the_search_order_and_drop_inactive_ones(monkeypatch: pytest.MonkeyPatch) -> None:
    """Bling answers in its own order and leaves inactive products out; the search order is kept."""
    fake_tokens = BlingTokens(access_token=SecretStr("a"), refresh_token=SecretStr("r"), access_token_expires_at="2030-01-01T00:00:00Z")
    monkeypatch.setattr(product_reader, "ensure_fresh_tokens", lambda settings: fake_tokens)
    bling_answer = [raw_list_product(3, "C", 3.0, 1), raw_list_product(1, "A", 1.0, 1)]
    monkeypatch.setattr(product_reader, "fetch_active_products_by_id", lambda access_token, product_ids: bling_answer)

    products = read_current_products(bling_settings(), [1, 2, 3])

    assert [product.product_id for product in products] == [1, 3]
