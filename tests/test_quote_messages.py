"""Tests for what Dimas writes about a quote: names, captions, sources, the memory note and the changes."""

import html
import re
from decimal import Decimal

from dimasagent.quotes.quote_messages import (
    ALL_FROM_BLING_TEXT,
    DELIVERY_NOTE,
    REST_FROM_BLING_TEXT,
    SOURCE_LINES_PER_MESSAGE,
    changes_message,
    changes_text,
    cut,
    delivery_caption_html,
    memory_note_turn,
    pdf_file_name,
    quote_label,
    source_messages,
)
from dimasagent.quotes.quote_schema import UnpricedItem
from dimasagent.telegram.telegram_api import MAX_CAPTION_LENGTH
from fake_quotes import CUSTOMER_EMAIL, DISC_LISTING, bling_line, invented_quote, online_line, stored_quote


def visible_text(html_text: str) -> str:
    """What Telegram shows of an HTML text, and counts against its limits: no tags, escapes read back."""
    return html.unescape(re.sub(r"<[^>]+>", "", html_text))


def test_a_quote_is_named_by_number_and_revision() -> None:
    """The first revision has no "rev.": it is the quote as it arrived."""
    assert quote_label(stored_quote(number=12)) == "AG-12"
    assert quote_label(stored_quote(number=12, revision=3)) == "AG-12 rev. 3"
    assert pdf_file_name(stored_quote(number=12, revision=3)) == "Proposta AG-12 rev. 3.pdf"


def test_the_delivery_caption_says_what_who_when_and_where_to_open_the_email() -> None:
    """Total, the customer's full address, the time in São Paulo, the subject, the e-mail behind two words and what has no price."""
    caption = delivery_caption_html(stored_quote(number=12))

    assert caption.splitlines() == [
        "Orçamento AG-12 · 2 itens · R$ 260,70",
        f"Pedido de {CUSTOMER_EMAIL}, 13/12/2026 às 14:02",
        "Assunto: Cotação material elétrico",
        '<a href="https://mail.google.com/mail/?authuser=loja%40exemplo.com.br#search/rfc822msgid%3Apedido-1">Abrir o e-mail</a>',
        "Sem preço (1): mola de tração",
    ]


def test_the_caption_stays_within_telegrams_limit_with_the_link_whole() -> None:
    """A huge subject and many items without price are cut, never the link; Telegram counts only the visible text."""
    many_unpriced = [UnpricedItem(description=f"item sem preço número {number} " * 5, quantity=Decimal(1), unit="UN") for number in range(30)]
    stored = stored_quote(quote=invented_quote(unpriced_items=many_unpriced), subject="Cotação " * 100)

    caption = delivery_caption_html(stored)

    assert len(visible_text(caption)) <= MAX_CAPTION_LENGTH
    assert f'href="{stored.email.gmail_link}"' in caption
    assert "e mais 22" in caption


def test_outside_text_in_the_caption_never_becomes_a_tag() -> None:
    """The subject and the items without price come from the customer's e-mail."""
    unpriced = [UnpricedItem(description="mola <i>", quantity=Decimal(1), unit="UN")]
    stored = stored_quote(quote=invented_quote(unpriced_items=unpriced), subject='Cotação <a href="https://golpe.example">')

    caption = delivery_caption_html(stored)

    assert "Assunto: Cotação &lt;a href=&quot;https://golpe.example&quot;&gt;" in caption
    assert "Sem preço (1): mola &lt;i&gt;" in caption


def test_sources_name_the_store_over_the_listing_link_with_the_price_seen() -> None:
    """The line number is the quote's, so the owner finds the line on the PDF; the listing itself is behind the link."""
    [message] = source_messages(stored_quote())

    assert message.splitlines() == [
        "<b>Fontes dos itens da internet</b> (no orçamento: preço visto + 30%)",
        '2. disco de corte 4.1/2: <a href="https://exemplo.com/disco">Loja Online Exemplo</a>, R$ 18,37 por 10 UN (comprar 3)',
        REST_FROM_BLING_TEXT,
    ]


def test_outside_text_never_becomes_a_tag_and_only_https_becomes_a_link() -> None:
    """Listing titles and descriptions come from the internet and from the customer's e-mail."""
    hostile_listing = DISC_LISTING.model_copy(
        update={"listing_title": '<a href="https://golpe.example">clique</a>', "store": "Loja <b>", "listing_url": "javascript:alert(1)"}
    )
    stored = stored_quote(quote=invented_quote(lines=[online_line(hostile_listing, description="cabo <i>")], unpriced_items=[]))

    [message] = source_messages(stored)

    assert "golpe" not in message
    assert "Loja &lt;b&gt;" in message and "cabo &lt;i&gt;" in message
    assert "javascript" not in message


def test_many_online_lines_are_split_into_messages_with_the_header_first() -> None:
    """Telegram takes at most 4096 characters per message."""
    online_lines = [online_line(description=f"item {number}") for number in range(SOURCE_LINES_PER_MESSAGE + 5)]
    stored = stored_quote(quote=invented_quote(lines=online_lines, unpriced_items=[]))

    messages = source_messages(stored)

    assert len(messages) == 2
    assert messages[0].startswith("<b>Fontes")
    assert len(messages[0].splitlines()) == SOURCE_LINES_PER_MESSAGE + 1
    assert REST_FROM_BLING_TEXT not in messages[-1]


def test_a_quote_without_online_lines_says_so_and_one_without_lines_says_nothing() -> None:
    """Every price from the catalog is still worth one line; no lines at all, none."""
    all_bling = stored_quote(quote=invented_quote(lines=[bling_line()]))
    no_lines = stored_quote(quote=invented_quote(lines=[]))

    assert source_messages(all_bling) == [ALL_FROM_BLING_TEXT]
    assert source_messages(no_lines) == []


def test_the_memory_note_names_the_senders_domain_and_no_purchase_data() -> None:
    """The memory goes to the LLM: no customer address, no store or price seen online."""
    person_message, answer = memory_note_turn(stored_quote(number=12))

    assert person_message == {"role": "user", "content": DELIVERY_NOTE}
    assert answer["role"] == "assistant"
    assert answer["content"] == (
        "Te mandei o orçamento AG-12: pedido de alguém de construtora-exemplo.com.br, 13/12/2026 às 14:02, "
        'assunto "Cotação material elétrico". 2 itens, total R$ 260,70. Sem preço (1): mola de tração.'
    )
    assert "joao.comprador" not in answer["content"] and "Loja Online Exemplo" not in answer["content"]


def test_the_changes_are_listed_with_the_total_before_and_after() -> None:
    """The revision's name heads the list sent to the person."""
    revision_changes_text = changes_text(["linha 2 (disco): tirada do orçamento"], Decimal("260.70"), Decimal("189.00"))

    message = changes_message(stored_quote(number=12, revision=2), revision_changes_text)

    assert message == "Mudanças no AG-12 rev. 2:\n- linha 2 (disco): tirada do orçamento\nTotal: R$ 260,70 → R$ 189,00"


def test_spaces_and_accents_in_a_link_are_encoded_and_its_escapes_kept() -> None:
    """Google Shopping links carry the search words as they were typed."""
    listing = DISC_LISTING.model_copy(update={"listing_url": "https://www.google.com.br/search?q=Tela Escorpiões&prds=pid:1|PROD_1,x%20y"})
    stored = stored_quote(quote=invented_quote(lines=[online_line(listing)], unpriced_items=[]))

    [message] = source_messages(stored)

    assert '<a href="https://www.google.com.br/search?q=Tela%20Escorpi%C3%B5es&amp;prds=pid:1%7CPROD_1,x%20y">' in message


def test_a_cut_ends_between_two_words() -> None:
    """A word cut in half reads worse than one left out; a text that is one long word is still cut."""
    assert cut("Tela Anti Ratos E Escorpiões 1 M X 2 M Máquina De Lavar", 40) == "Tela Anti Ratos E Escorpiões 1 M X 2 M…"
    assert cut("Locker de aço com 16 portas / com pitão", 30) == "Locker de aço com 16 portas…"
    assert cut("A" * 50, 40) == "A" * 40 + "…"
    assert cut("curto", 40) == "curto"
