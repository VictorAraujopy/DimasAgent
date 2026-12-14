"""Tests for turning Bling's product JSON into the agent's shapes, with invented products."""

from decimal import Decimal

import pytest
from pydantic import SecretStr

from dimasagent.bling import product_reader
from dimasagent.bling.bling_auth import BlingTokens
from dimasagent.bling.product_reader import (
    details_from,
    fields_from,
    find_existing_product,
    plain_text,
    read_current_products,
    summary_from,
)
from fake_settings import bling_settings


def fake_tokens() -> BlingTokens:
    """Invented tokens that never expire during a test."""
    return BlingTokens(access_token=SecretStr("a"), refresh_token=SecretStr("r"), access_token_expires_at="2030-01-01T00:00:00Z")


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
    monkeypatch.setattr(product_reader, "ensure_fresh_tokens", lambda settings: fake_tokens())
    bling_answer = [raw_list_product(3, "C", 3.0, 1), raw_list_product(1, "A", 1.0, 1)]
    monkeypatch.setattr(product_reader, "fetch_active_products_by_id", lambda access_token, product_ids: bling_answer)

    products = read_current_products(bling_settings(), [1, 2, 3])

    assert [product.product_id for product in products] == [1, 3]


def raw_writable_product(**changes: object) -> dict:
    """An invented product the way GET /produtos/{id} sends it, with every field Dimas may write."""
    raw_product = {
        "id": 77,
        "nome": " FITA  ISOLANTE ",
        "codigo": "FT-19",
        "preco": 9.9,
        "unidade": "UN",
        "marca": "MARCA X",
        "gtin": "",
        "gtinEmbalagem": "",
        "descricaoCurta": "<p>Fita</p>",
        "descricaoComplementar": "",
        "observacoes": "",
        "pesoLiquido": 0.05,
        "pesoBruto": 0,
        "volumes": 1,
        "itensPorCaixa": 0,
        "condicao": 1,
        "freteGratis": False,
        "dimensoes": {"largura": 0.02, "altura": 0.1, "profundidade": 0.1, "unidadeMedida": 0},
        "estoque": {"minimo": 5, "maximo": 0, "crossdocking": 0, "localizacao": "", "saldoVirtualTotal": 8},
        "tributacao": {"ncm": "3919.10.00", "cest": "", "origem": 0},
    }
    return {**raw_product, **changes}


def test_the_writable_fields_come_as_bling_has_them() -> None:
    """The name is cleaned, the NCM loses Bling's dots, and condition 1 is "new"."""
    fields = fields_from(raw_writable_product())

    assert fields.name == "FITA ISOLANTE"
    assert fields.ncm == "39191000"
    assert fields.condition == "new"
    assert fields.price == Decimal("9.9")
    assert fields.short_description == "<p>Fita</p>"


def test_dimensions_saved_in_meters_or_millimeters_are_read_in_centimeters() -> None:
    """Whatever unit the product was saved in, Dimas shows and writes centimeters."""
    in_meters = fields_from(raw_writable_product()).dimensions
    in_millimeters = fields_from(
        raw_writable_product(dimensoes={"largura": 20, "altura": 100, "profundidade": 100, "unidadeMedida": 2})
    ).dimensions

    assert (in_meters.width_cm, in_meters.height_cm, in_meters.depth_cm) == (Decimal("2"), Decimal("10"), Decimal("10"))
    assert in_millimeters == in_meters


def test_an_unknown_condition_code_reads_as_not_specified() -> None:
    """A code Bling may add later does not break reading the product."""
    assert fields_from(raw_writable_product(condicao=9)).condition == "not_specified"


def list_entry(product_id: int, name: str, code: str) -> dict:
    """A product the way Bling's list sends it, for the duplicate check."""
    return raw_list_product(product_id, name, 1.0, 0) | {"codigo": code}


def find_among(monkeypatch: pytest.MonkeyPatch, by_name: list[dict], by_code: list[dict], name: str, code: str | None) -> object:
    """Run the duplicate check where Bling's name and code filters return these products."""
    monkeypatch.setattr(product_reader, "ensure_fresh_tokens", lambda settings: fake_tokens())
    monkeypatch.setattr(product_reader, "fetch_products_named", lambda token, wanted_name: list(by_name))
    monkeypatch.setattr(product_reader, "fetch_products_with_code", lambda token, wanted_code: list(by_code))
    return find_existing_product(bling_settings(), name, code)


def test_a_product_with_the_same_name_is_found_whatever_the_case_and_spaces(monkeypatch: pytest.MonkeyPatch) -> None:
    """Bling's name filter matches the start of names: only the exact name counts."""
    by_name = [list_entry(1, "FITA ISOLANTE 19MM", ""), list_entry(2, "fita  isolante", "")]

    found = find_among(monkeypatch, by_name, [], "FITA ISOLANTE", None)

    assert found.product_id == 2


def test_a_product_with_the_same_code_is_found_even_with_another_name(monkeypatch: pytest.MonkeyPatch) -> None:
    """A code belongs to one product only."""
    found = find_among(monkeypatch, [], [list_entry(3, "OUTRO NOME", "ft-19")], "FITA ISOLANTE", "FT-19")

    assert found.product_id == 3


def test_a_name_that_only_starts_the_same_is_not_a_duplicate(monkeypatch: pytest.MonkeyPatch) -> None:
    """FITA ISOLANTE 19MM does not block creating FITA ISOLANTE."""
    assert find_among(monkeypatch, [list_entry(1, "FITA ISOLANTE 19MM", "")], [], "FITA ISOLANTE", None) is None
