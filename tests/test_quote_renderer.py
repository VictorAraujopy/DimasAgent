"""Tests for printing the quote to PDF, with an invented store and quote."""

import io
from datetime import date
from decimal import Decimal

import pytest
from pypdf import PdfReader
from weasyprint import URLFetcher

from dimasagent.quotes.quote_renderer import ALLOWED_URL_PROTOCOLS, quote_page_html, render_quote_pdf
from dimasagent.quotes.quote_schema import OnlineSource, PriceSource, Quote, QuoteLine
from dimasagent.quotes.store_profile import StoreProfile

# The smallest valid PNG: one transparent pixel.
ONE_PIXEL_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
)
STORE = StoreProfile(
    legal_name="Loja Exemplo Ltda",
    street_address="Rua Exemplo, 10",
    postal_code="01234567",
    city="Cidade Exemplo",
    state="SP",
    phone="(11) 0000-0000",
    cnpj="12.345.678/0001-90",
    logo_png=ONE_PIXEL_PNG,
)
# Customer text with a tag, as an email could bring it.
TAGGED_DESCRIPTION = '<img src="http://127.0.0.1/rastreio.png">cabo'
LISTING = OnlineSource(
    store="Loja Online Exemplo",
    listing_title="Cabo Exemplo 100 unidades",
    listing_url="https://exemplo.com/cabo",
    listing_price=Decimal("111.54"),
    units_per_listing=100,
    listings_to_buy=20,
    unit_cost=Decimal("1.1154"),
)
QUOTE = Quote(
    issued_on=date(2026, 12, 14),
    customer_email="compras@exemplo.com.br",
    billing_cnpj="98765432000110",
    delivery_address="Rua do Cliente, 20",
    markup_percent=Decimal("30"),
    lines=[
        QuoteLine(
            requested_description=TAGGED_DESCRIPTION,
            description=TAGGED_DESCRIPTION,
            product_code=None,
            unit="UN",
            quantity=Decimal("2000"),
            unit_price=Decimal("1.45"),
            similar_note="Marca Y no lugar de marca X",
            price_source=PriceSource.ONLINE,
            online_source=LISTING,
        )
    ],
    unpriced_items=[],
)


def test_pdf_shows_the_number_customer_lines_and_total() -> None:
    pdf_bytes = render_quote_pdf(QUOTE, "AG-12 rev. 2", STORE)
    pdf_text = PdfReader(io.BytesIO(pdf_bytes)).pages[0].extract_text()

    assert pdf_bytes.startswith(b"%PDF")
    assert "Proposta Nº AG-12 rev. 2" in pdf_text
    assert "CNPJ: 98.765.432/0001-10" in pdf_text
    assert "2.900,00" in pdf_text
    assert "Similar: Marca Y no lugar de marca X" in pdf_text


def test_customer_text_is_escaped_so_it_never_becomes_a_tag() -> None:
    page_html = quote_page_html(QUOTE, "AG-12", STORE)

    assert "<img src=\"http://127.0.0.1" not in page_html
    assert "&lt;img src=&#34;http://127.0.0.1/rastreio.png&#34;&gt;cabo" in page_html


def test_only_data_urls_may_be_loaded() -> None:
    url_fetcher = URLFetcher(allowed_protocols=ALLOWED_URL_PROTOCOLS)

    with pytest.raises(ValueError, match="disallowed protocol"):
        url_fetcher.fetch("http://127.0.0.1/rastreio.png")
    with pytest.raises(ValueError, match="disallowed protocol"):
        url_fetcher.fetch("file:///etc/passwd")


def test_pdf_never_shows_where_an_online_price_was_seen() -> None:
    pdf_bytes = render_quote_pdf(QUOTE, "AG-12", STORE)
    pdf_text = PdfReader(io.BytesIO(pdf_bytes)).pages[0].extract_text()

    assert "Loja Online Exemplo" not in pdf_text
    assert "111,54" not in pdf_text


def test_a_quote_asked_in_the_chat_shows_no_email_line() -> None:
    chat_quote = QUOTE.model_copy(update={"customer_email": None, "billing_cnpj": None, "delivery_address": None})

    pdf_text = PdfReader(io.BytesIO(render_quote_pdf(chat_quote, "AG-3", STORE))).pages[0].extract_text()

    assert "Proposta Nº AG-3" in pdf_text
    assert "E-mail" not in pdf_text
    assert "2.900,00" in pdf_text
