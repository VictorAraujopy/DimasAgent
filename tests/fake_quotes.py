"""Invented quotes, handoffs, a store header and a sender stand-in for the quote tests: no real customer, store or listing."""

from datetime import UTC, datetime
from decimal import Decimal

from dimasagent.quotes.handoff_schema import EmailReference, QuoteHandoff
from dimasagent.quotes.quote_messages import quote_label
from dimasagent.quotes.quote_schema import OnlineSource, PriceSource, Quote, QuoteLine, UnpricedItem
from dimasagent.quotes.quote_store import ChatRequestRecord, StoredQuote
from dimasagent.quotes.store_profile import StoreProfile

RECIPIENT_CHAT_ID = 111
OTHER_CHAT_ID = 222
CHAT_REQUEST_ID = "0123456789abcdef0123456789abcdef"
CUSTOMER_EMAIL = "joao.comprador@construtora-exemplo.com.br"
CUSTOMER_CNPJ = "98765432000110"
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
DISC_LISTING = OnlineSource(
    store="Loja Online Exemplo",
    listing_title="Kit 10 Discos de Corte 4.1/2",
    listing_url="https://exemplo.com/disco",
    listing_price=Decimal("18.37"),
    units_per_listing=10,
    listings_to_buy=3,
    unit_cost=Decimal("1.837"),
)


def bling_line() -> QuoteLine:
    """A store product: 10 breakers at R$ 18,90, R$ 189,00 in all."""
    return QuoteLine(
        requested_description="disjuntor bipolar 20A",
        description="DISJ DIN 2P 20A",
        product_code="DZ20",
        unit="UN",
        quantity=Decimal("10"),
        unit_price=Decimal("18.90"),
        similar_note=None,
        price_source=PriceSource.BLING,
        online_source=None,
    )


def online_line(listing: OnlineSource = DISC_LISTING, description: str = "disco de corte 4.1/2") -> QuoteLine:
    """An item found online: 30 discs at R$ 2,39, R$ 71,70 in all."""
    return QuoteLine(
        requested_description=description,
        description=description,
        product_code=None,
        unit="UN",
        quantity=Decimal("30"),
        unit_price=Decimal("2.39"),
        similar_note=None,
        price_source=PriceSource.ONLINE,
        online_source=listing,
    )


def invented_quote(lines: list[QuoteLine] | None = None, unpriced_items: list[UnpricedItem] | None = None) -> Quote:
    """A quote with the given lines, by default a breaker line and a disc line (R$ 260,70) and a spring without price."""
    if lines is None:
        lines = [bling_line(), online_line()]
    if unpriced_items is None:
        unpriced_items = [UnpricedItem(description="mola de tração", quantity=Decimal("2"), unit="UN")]
    return Quote(
        issued_on=datetime(2026, 12, 13).date(),
        customer_email=CUSTOMER_EMAIL,
        billing_cnpj=CUSTOMER_CNPJ,
        delivery_address="Rua do Cliente, 20",
        markup_percent=Decimal("30"),
        lines=lines,
        unpriced_items=unpriced_items,
    )


def invented_email(message_id: str = "<pedido-1@construtora-exemplo.com.br>", subject: str = "Cotação material elétrico") -> EmailReference:
    """The reference of an invented e-mail, sent on 13/12/2026 at 14:02 in São Paulo."""
    return EmailReference(
        message_id=message_id,
        subject=subject,
        sent_at=datetime(2026, 12, 13, 17, 2, tzinfo=UTC),
        gmail_link="https://mail.google.com/mail/?authuser=loja%40exemplo.com.br#search/rfc822msgid%3Apedido-1",
    )


def invented_handoff(message_id: str = "<pedido-1@construtora-exemplo.com.br>", quote: Quote | None = None) -> QuoteHandoff:
    """What BudgetAgent would hand over for an invented e-mail."""
    return QuoteHandoff(
        schema_version=2,
        kind="quote",
        email=invented_email(message_id),
        chat_request_id=None,
        quote=quote if quote is not None else invented_quote(),
    )


def invented_chat_handoff(request_id: str = CHAT_REQUEST_ID, quote: Quote | None = None) -> QuoteHandoff:
    """What BudgetAgent would hand over for a request typed in the chat: no e-mail, and no customer e-mail in the quote."""
    if quote is None:
        quote = invented_quote().model_copy(update={"customer_email": None, "billing_cnpj": None, "delivery_address": None})
    return QuoteHandoff(schema_version=2, kind="quote", email=None, chat_request_id=request_id, quote=quote)


def stored_quote(quote: Quote | None = None, number: int = 1, revision: int = 1, subject: str = "Cotação material elétrico") -> StoredQuote:
    """A quote as the store would return it, without a store."""
    return StoredQuote(
        number=number,
        email=invented_email(subject=subject),
        chat_request=None,
        chat_id=RECIPIENT_CHAT_ID,
        revision=revision,
        quote=quote if quote is not None else invented_quote(),
    )


def stored_chat_quote(number: int = 1) -> StoredQuote:
    """A quote asked for in the chat on 14/12/2026 at 21:40 in São Paulo, as the store would return it."""
    chat_request = ChatRequestRecord(
        request_id=CHAT_REQUEST_ID, chat_id=RECIPIENT_CHAT_ID, requested_at=datetime(2026, 12, 15, 0, 40, tzinfo=UTC)
    )
    return StoredQuote(
        number=number,
        email=None,
        chat_request=chat_request,
        chat_id=RECIPIENT_CHAT_ID,
        revision=1,
        quote=invented_chat_handoff().quote,
    )


class FakeSender:
    """Stands in for QuoteSender: records what would be sent; each failure given is raised by one send of its kind, in order."""

    def __init__(self, delivery_failures: list[Exception] | None = None, pdf_failures: list[Exception] | None = None) -> None:
        """Fail the first sends of each kind with these errors, in order."""
        self.delivery_failures = list(delivery_failures or [])
        self.pdf_failures = list(pdf_failures or [])
        self.sent: list[tuple[str, int, str]] = []

    def send_delivery(self, chat_id: int, stored: StoredQuote) -> None:
        """Record which quote went out in a new quote's message, or fail like Telegram would."""
        if self.delivery_failures:
            raise self.delivery_failures.pop(0)
        self.sent.append(("delivery", chat_id, quote_label(stored)))

    def send_pdf(self, chat_id: int, stored: StoredQuote, caption_html: str) -> None:
        """Record the PDF's quote name and caption, or fail like Telegram would."""
        if self.pdf_failures:
            raise self.pdf_failures.pop(0)
        self.sent.append(("pdf", chat_id, f"{quote_label(stored)} | {caption_html}"))

    def send_text(self, chat_id: int, text: str) -> None:
        """Record a plain text."""
        self.sent.append(("text", chat_id, text))
