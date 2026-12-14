"""Tests for turning the agent's product fields into Bling's JSON, and for the rules of those fields."""

from decimal import Decimal

import pytest
from pydantic import SecretStr, ValidationError

from dimasagent.bling import product_writer
from dimasagent.bling.bling_auth import BlingTokens
from dimasagent.bling.product_reader import fields_from
from dimasagent.bling.product_schema import Dimensions, NewProduct, ProductFields
from dimasagent.bling.product_writer import bling_body_of, create_product, update_product
from fake_settings import bling_settings


def every_field() -> ProductFields:
    """Invented values for every field Dimas may write."""
    return ProductFields(
        name="FITA ISOLANTE 19MM",
        code="FT-19",
        price=Decimal("9.9"),
        unit="UN",
        brand="3M",
        barcode="7890000000001",
        package_barcode="17890000000008",
        short_description="Fita isolante",
        extra_description="Antichama",
        notes="Comprar com o fornecedor B",
        net_weight_kg=Decimal("0.05"),
        gross_weight_kg=Decimal("0.06"),
        dimensions=Dimensions(width_cm=Decimal("2"), height_cm=Decimal("10"), depth_cm=Decimal("10")),
        volumes=1,
        items_per_box=Decimal("10"),
        minimum_stock=Decimal("5"),
        maximum_stock=Decimal("50"),
        stock_location="Corredor 2",
        ncm="3919.10.00",
        cest="",
        origin=0,
        condition="new",
        free_shipping=False,
    )


def test_only_the_given_fields_go_to_bling() -> None:
    """A field left as None stays out of the body, so PATCH keeps what Bling has."""
    body = bling_body_of(ProductFields(price=Decimal("12.5")))

    assert body == {"preco": 12.5}


def test_nested_fields_go_inside_their_bling_object() -> None:
    """Stock fields go in "estoque" and fiscal ones in "tributacao", side by side when both are given."""
    body = bling_body_of(ProductFields(minimum_stock=Decimal("3"), stock_location="A1", ncm="85362000", origin=0))

    assert body == {"estoque": {"minimo": 3.0, "localizacao": "A1"}, "tributacao": {"ncm": "85362000", "origem": 0}}


def test_dimensions_go_together_in_centimeters_and_condition_as_bling_s_code() -> None:
    """The three sides travel with Bling's centimeter unit, and "new" becomes Bling's code 1."""
    fields = ProductFields(dimensions=Dimensions(width_cm=Decimal("2"), height_cm=Decimal("3"), depth_cm=Decimal("4")), condition="new")

    body = bling_body_of(fields)

    assert body == {"dimensoes": {"largura": 2.0, "altura": 3.0, "profundidade": 4.0, "unidadeMedida": 1}, "condicao": 1}


def test_a_brand_called_new_is_not_taken_for_a_condition() -> None:
    """The condition codes are used only for the condition field."""
    assert bling_body_of(ProductFields(brand="new")) == {"marca": "new"}


def test_what_is_written_reads_back_the_same() -> None:
    """Every field goes to the Bling key the reader reads it from: no field is lost or swapped on the way."""
    fields = every_field()
    raw_product = {
        "id": 1,
        **bling_body_of(fields),
        "estoque": {**bling_body_of(fields)["estoque"], "crossdocking": 0, "saldoVirtualTotal": 0},
        "tributacao": {**bling_body_of(fields)["tributacao"]},
    }

    assert fields_from(raw_product) == fields


def test_a_new_product_is_simple_physical_and_active(monkeypatch: pytest.MonkeyPatch) -> None:
    """The fixed Bling fields go with the ones given, and the id Bling returns comes back."""
    sent_bodies: list[dict] = []
    monkeypatch.setattr(product_writer, "ensure_fresh_tokens", lambda settings: fake_tokens())
    monkeypatch.setattr(product_writer.bling_client, "create_product", lambda token, body: sent_bodies.append(body) or 55)

    product_id = create_product(bling_settings(), NewProduct(name="FITA", price=Decimal("2")))

    assert product_id == 55
    assert sent_bodies == [{"tipo": "P", "formato": "S", "situacao": "A", "nome": "FITA", "preco": 2.0}]


def test_an_update_sends_only_the_changes(monkeypatch: pytest.MonkeyPatch) -> None:
    """The product id and just the changed keys reach the client."""
    sent: list[tuple[int, dict]] = []
    monkeypatch.setattr(product_writer, "ensure_fresh_tokens", lambda settings: fake_tokens())
    monkeypatch.setattr(product_writer.bling_client, "update_product", lambda token, product_id, body: sent.append((product_id, body)))

    update_product(bling_settings(), 9, ProductFields(stock_location="B2"))

    assert sent == [(9, {"estoque": {"localizacao": "B2"}})]


@pytest.mark.parametrize("ncm", ["8536.20.00", "85362000", " 85362000 "])
def test_an_ncm_is_kept_as_its_eight_digits(ncm: str) -> None:
    """Dots and spaces go away; Bling gets only the digits."""
    assert ProductFields(ncm=ncm).ncm == "85362000"


@pytest.mark.parametrize("bad_value", [{"ncm": "8536"}, {"cest": "12.345"}, {"barcode": "123"}, {"price": "12.999"}, {"price": "-1"}])
def test_values_bling_would_take_wrongly_are_refused(bad_value: dict) -> None:
    """A short fiscal code, a broken barcode, a third decimal in a price or a negative price never reach Bling."""
    with pytest.raises(ValidationError):
        ProductFields.model_validate(bad_value)


def test_an_empty_text_is_accepted_to_clear_a_field() -> None:
    """An empty NCM or barcode clears it in Bling."""
    fields = ProductFields(ncm="", barcode="")

    assert (fields.ncm, fields.barcode) == ("", "")


def test_a_new_product_needs_a_name_and_unknown_fields_are_refused() -> None:
    """Bling demands a name; a field Dimas does not write (cost) is refused instead of ignored."""
    with pytest.raises(ValidationError):
        NewProduct.model_validate({"price": "2"})
    with pytest.raises(ValidationError):
        ProductFields.model_validate({"cost_price": "2"})


def fake_tokens() -> BlingTokens:
    """Invented tokens that never expire during a test."""
    return BlingTokens(access_token=SecretStr("a"), refresh_token=SecretStr("r"), access_token_expires_at="2099-01-01T00:00:00+00:00")
