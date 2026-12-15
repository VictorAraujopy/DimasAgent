"""Tests for what Dimas writes about a quote: names, captions, links, the memory note and the changes."""

import html
import re
from decimal import Decimal

from dimasagent.quotes.quote_messages import (
    ALL_FROM_BLING_TEXT,
    DELIVERY_NOTE,
    REST_FROM_BLING_TEXT,
    changes_message,
    changes_text,
    cut,
    delivery_caption_html,
    encoded_url,
    link_html,
    memory_note_turn,
    OPEN_EMAIL_TEXT,
    overdue_request_text,
    pdf_file_name,
    quote_label,
    sources_file_name,
)
from dimasagent.quotes.quote_schema import UnpricedItem
from dimasagent.telegram.telegram_api import MAX_CAPTION_LENGTH
from fake_quotes import CUSTOMER_EMAIL, bling_line, invented_quote, online_line, stored_chat_quote, stored_quote


def visible_text(html_text: str) -> str:
    """What Telegram shows of an HTML text, and counts against its limits: no tags, escapes read back."""
    return html.unescape(re.sub(r"<[^>]+>", "", html_text))


def test_a_quote_is_named_by_number_and_revision() -> None:
    """The first revision has no "rev.": it is the quote as it arrived."""
    assert quote_label(stored_quote(number=12)) == "AG-12"
    assert quote_label(stored_quote(number=12, revision=3)) == "AG-12 rev. 3"
    assert pdf_file_name(stored_quote(number=12, revision=3)) == "Proposta AG-12 rev. 3.pdf"
    assert sources_file_name(stored_quote(number=12)) == "Fontes AG-12.xlsx"


def test_the_delivery_caption_says_what_who_when_and_where_to_open_the_email() -> None:
    """Total, the customer's full address, the time in São Paulo, the subject, the e-mail behind two words, what has no price, the spreadsheet."""
    caption = delivery_caption_html(stored_quote(number=12))

    assert caption.splitlines() == [
        "Orçamento AG-12 · 2 itens · R$ 260,70",
        f"Pedido de {CUSTOMER_EMAIL}, 13/12/2026 às 14:02",
        "Assunto: Cotação material elétrico",
        '<a href="https://mail.google.com/mail/?authuser=loja%40exemplo.com.br#search/rfc822msgid%3Apedido-1">Abrir o e-mail</a>',
        "Sem preço (1): mola de tração",
        "1 produto da pesquisa em Fontes AG-12.xlsx (preço visto + 30%)",
        REST_FROM_BLING_TEXT,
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


def test_the_caption_ends_pointing_to_the_spreadsheet_with_the_markup_and_says_the_rest_came_from_bling() -> None:
    """The breaker from Bling is not counted: only the products found by the online search are in the spreadsheet."""
    two_online = invented_quote(lines=[bling_line(), online_line(), online_line(description="disco fino")], unpriced_items=[])

    caption = delivery_caption_html(stored_quote(quote=two_online, number=12))

    assert caption.splitlines()[-2:] == ["2 produtos da pesquisa em Fontes AG-12.xlsx (preço visto + 30%)", REST_FROM_BLING_TEXT]


def test_a_quote_all_from_the_online_search_says_nothing_of_bling() -> None:
    """No rest to speak of: the sources' line is the last."""
    all_online = invented_quote(lines=[online_line(), online_line(description="disco fino")], unpriced_items=[])

    caption = delivery_caption_html(stored_quote(quote=all_online, number=12))

    assert caption.splitlines()[-1] == "2 produtos da pesquisa em Fontes AG-12.xlsx (preço visto + 30%)"
    assert "Bling" not in caption


def test_only_the_caption_of_a_quote_all_from_bling_says_so() -> None:
    """Such a quote gets no spreadsheet of sources; one without lines has no price to speak of."""
    all_bling = stored_quote(quote=invented_quote(lines=[bling_line()]))
    no_lines = stored_quote(quote=invented_quote(lines=[]))

    assert delivery_caption_html(all_bling).splitlines()[-1] == ALL_FROM_BLING_TEXT
    assert ALL_FROM_BLING_TEXT not in delivery_caption_html(stored_quote())
    assert ALL_FROM_BLING_TEXT not in delivery_caption_html(no_lines)
    assert "da pesquisa" not in delivery_caption_html(all_bling) + delivery_caption_html(no_lines)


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


def test_a_link_hides_its_url_only_when_it_is_https_and_its_text_never_becomes_a_tag() -> None:
    """Anything else, like a javascript: link, stays plain text."""
    assert link_html("https://exemplo.com/a", "Loja <b>") == '<a href="https://exemplo.com/a">Loja &lt;b&gt;</a>'
    assert link_html("javascript:alert(1)", "clique") == "clique"


def test_spaces_and_accents_in_a_link_are_encoded_and_its_escapes_kept() -> None:
    """Google Shopping links carry the search words as they were typed."""
    url = "https://www.google.com.br/search?q=Tela Escorpiões&prds=pid:1|PROD_1,x%20y"
    expected_url = "https://www.google.com.br/search?q=Tela%20Escorpi%C3%B5es&prds=pid:1%7CPROD_1,x%20y"

    assert encoded_url(url) == expected_url
    assert link_html(url, "Loja") == f'<a href="{expected_url.replace("&", "&amp;")}">Loja</a>'


def test_a_cut_ends_between_two_words() -> None:
    """A word cut in half reads worse than one left out; a text that is one long word is still cut."""
    assert cut("Tela Anti Ratos E Escorpiões 1 M X 2 M Máquina De Lavar", 40) == "Tela Anti Ratos E Escorpiões 1 M X 2 M…"
    assert cut("Locker de aço com 16 portas / com pitão", 30) == "Locker de aço com 16 portas…"
    assert cut("A" * 50, 40) == "A" * 40 + "…"
    assert cut("curto", 40) == "curto"


def test_a_chat_quote_says_it_was_asked_here_and_names_no_email() -> None:
    caption_lines = delivery_caption_html(stored_chat_quote()).split("\n")

    assert caption_lines[1] == "Pedido feito aqui no chat, 14/12/2026 às 21:40"
    assert not any(line.startswith("Assunto") or OPEN_EMAIL_TEXT in line for line in caption_lines)


def test_the_memory_note_of_a_chat_quote_says_it_was_asked_here() -> None:
    [person_message, dimas_message] = memory_note_turn(stored_chat_quote())

    assert person_message == {"role": "user", "content": DELIVERY_NOTE}
    assert dimas_message["content"].startswith("Te mandei o orçamento AG-1: o pedido feito aqui no chat em 14/12/2026 às 21:40. 2 itens")


def test_an_overdue_request_is_told_with_its_time_and_what_to_do() -> None:
    chat_request = stored_chat_quote().chat_request

    text = overdue_request_text(chat_request)

    assert text.startswith("O orçamento que você pediu em 14/12/2026 às 21:40 não chegou")
    assert "Pede de novo" in text
