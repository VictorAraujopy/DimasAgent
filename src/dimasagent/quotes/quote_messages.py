"""What Dimas writes about a quote, built by code and never by the LLM: its names, captions, memory note and changes.

The captions go straight to Telegram. The delivery's caption is HTML, to hide
the e-mail's long link behind "Abrir o e-mail": every text in it is escaped,
since subjects and descriptions come from outside and must never become tags,
and only https links become links. Where each online price was seen goes in
the same message, as a spreadsheet (sources_sheet.py) the caption points to:
it says what the store would pay, so it never passes through the LLM nor
enters the memory. The memory gets a short note naming only the sender's
domain, the way BudgetAgent masks e-mail addresses before its LLM.
"""

import html
from decimal import Decimal
from urllib.parse import quote
from zoneinfo import ZoneInfo

from dimasagent.agent.memory import Turn
from dimasagent.llm.chat_messages import assistant_message, user_message
from dimasagent.quotes.brazilian_format import money_br, plain_number_br
from dimasagent.quotes.quote_schema import PriceSource, QuoteLine, UnpricedItem
from dimasagent.quotes.quote_store import StoredQuote

# Quotes are dated and timed by the store's clock, whatever time zone the machine runs in.
STORE_TIME_ZONE = ZoneInfo("America/Sao_Paulo")
QUOTE_NUMBER_PREFIX = "AG-"
SENT_AT_FORMAT = "%d/%m/%Y às %H:%M"
# An item's short name in the texts about a quote (the caption's items without price, the list of changes): the PDF has it whole.
SHORT_DESCRIPTION_LENGTH = 40
# These cuts keep a caption's visible text (its link is hidden) under Telegram's 1024 characters.
CAPTION_SUBJECT_LENGTH = 150
CAPTION_UNPRICED_ITEMS = 8
OPEN_EMAIL_TEXT = "Abrir o e-mail"
# What a URL may keep as it is (its structure, and escapes already made); anything else, like the spaces and
# accents Google Shopping leaves in its links, is percent-encoded, or Telegram and Excel may refuse the link.
URL_SAFE_CHARACTERS = ":/?#[]@!$&'()*+,;=%"
ALL_FROM_BLING_TEXT = "Todos os preços deste orçamento saíram do cadastro do Bling."
REST_FROM_BLING_TEXT = "O resto veio do Bling."
DELIVERY_NOTE = (
    "[Automatic notice, not written by the person: the quote summarized in the answer below was just delivered "
    "to this chat as a PDF, with a spreadsheet of where its online prices were seen when it has any. Read it with read_quote.]"
)


def quote_label(stored: StoredQuote) -> str:
    """Name the quote the way the PDF and the chat call it: AG-12, or AG-12 rev. 2 after changes."""
    number_label = f"{QUOTE_NUMBER_PREFIX}{stored.number}"
    if stored.revision == 1:
        return number_label
    return f"{number_label} rev. {stored.revision}"


def pdf_file_name(stored: StoredQuote) -> str:
    """Name the PDF file after the quote: Proposta AG-12.pdf."""
    return f"Proposta {quote_label(stored)}.pdf"


def sources_file_name(stored: StoredQuote) -> str:
    """Name the spreadsheet of sources after the quote: Fontes AG-12.xlsx."""
    return f"Fontes {quote_label(stored)}.xlsx"


def pdf_caption(stored: StoredQuote) -> str:
    """Head every PDF's caption with the quote's name, its number of lines and its total (no outside text: safe as HTML)."""
    quote = stored.quote
    return f"Orçamento {quote_label(stored)} · {item_count_text(len(quote.lines))} · {money_br(quote.items_total)}"


def delivery_caption_html(stored: StoredQuote) -> str:
    """Caption a new quote: name and total, who asked and when, subject, e-mail link, what has no price and where prices came from."""
    caption_lines = [
        pdf_caption(stored),
        html.escape(f"Pedido de {stored.quote.customer_email}, {sent_at_text(stored)}"),
        html.escape(f"Assunto: {cut(stored.email.subject, CAPTION_SUBJECT_LENGTH)}"),
        link_html(stored.email.gmail_link, OPEN_EMAIL_TEXT),
    ]
    if stored.quote.unpriced_items:
        caption_lines.append(html.escape(unpriced_text(stored.quote.unpriced_items)))
    # The end points to the spreadsheet that goes with the PDF, or says why none does.
    if online_lines(stored):
        caption_lines.extend(sources_lines(stored))
    elif stored.quote.lines:
        caption_lines.append(ALL_FROM_BLING_TEXT)
    return "\n".join(caption_lines)


def sources_lines(stored: StoredQuote) -> list[str]:
    """Point the caption to the spreadsheet of sources, with the markup added, and say the rest came from Bling when it did."""
    online_count = len(online_lines(stored))
    product_word = "produto" if online_count == 1 else "produtos"
    markup_text = plain_number_br(stored.quote.markup_percent)
    # No outside text in these lines: safe as HTML.
    lines = [f"{online_count} {product_word} da pesquisa em {sources_file_name(stored)} (preço visto + {markup_text}%)"]
    if online_count < len(stored.quote.lines):
        lines.append(REST_FROM_BLING_TEXT)
    return lines


def online_lines(stored: StoredQuote) -> list[tuple[int, QuoteLine]]:
    """Return the lines priced from an online listing, each with its number on the PDF."""
    numbered_lines = enumerate(stored.quote.lines, start=1)
    return [(number, line) for number, line in numbered_lines if line.price_source == PriceSource.ONLINE]


def link_html(url: str, text: str) -> str:
    """Write the text as a link to the URL when the URL is https, as plain text otherwise; both escaped."""
    escaped_text = html.escape(text)
    if not url.startswith("https://"):
        return escaped_text
    return f'<a href="{html.escape(encoded_url(url))}">{escaped_text}</a>'


def encoded_url(url: str) -> str:
    """Percent-encode what a URL may not carry as it is (spaces, accents), keeping its structure and the escapes it has."""
    return quote(url, safe=URL_SAFE_CHARACTERS)


def memory_note_turn(stored: StoredQuote) -> Turn:
    """Return the turn memory keeps for a delivered quote: a notice in the person's place, and a summary as Dimas's answer."""
    return [user_message(DELIVERY_NOTE), assistant_message(memory_note_text(stored))]


def memory_note_text(stored: StoredQuote) -> str:
    """Summarize a delivered quote in Portuguese, naming only the sender's domain."""
    quote = stored.quote
    note = (
        f"Te mandei o orçamento {quote_label(stored)}: pedido de alguém de {sender_domain(quote.customer_email)}, "
        f'{sent_at_text(stored)}, assunto "{cut(stored.email.subject, CAPTION_SUBJECT_LENGTH)}". '
        f"{item_count_text(len(quote.lines))}, total {money_br(quote.items_total)}."
    )
    if quote.unpriced_items:
        note = f"{note} {unpriced_text(quote.unpriced_items)}."
    return note


def changes_text(change_texts: list[str], total_before: Decimal, total_after: Decimal) -> str:
    """List the changes of one revision, one per line, then the total before and after them."""
    change_lines = [f"- {change_text}" for change_text in change_texts]
    total_line = f"Total: {money_br(total_before)} → {money_br(total_after)}"
    return "\n".join([*change_lines, total_line])


def changes_message(stored: StoredQuote, revision_changes_text: str) -> str:
    """Head the list of changes with the name of the revision they made."""
    return f"Mudanças no {quote_label(stored)}:\n{revision_changes_text}"


def unpriced_text(items: list[UnpricedItem]) -> str:
    """Say which items have no price, only the first few when there are many: Sem preço (2): mola, selo."""
    shown_items = [cut(item.description, SHORT_DESCRIPTION_LENGTH) for item in items[:CAPTION_UNPRICED_ITEMS]]
    hidden_count = len(items) - len(shown_items)
    if hidden_count:
        shown_items.append(f"e mais {hidden_count}")
    return f"Sem preço ({len(items)}): {', '.join(shown_items)}"


def sent_at_text(stored: StoredQuote) -> str:
    """Say when the customer sent the e-mail, on the store's clock: 13/12/2026 às 14:02."""
    return stored.email.sent_at.astimezone(STORE_TIME_ZONE).strftime(SENT_AT_FORMAT)


def sender_domain(email_address: str) -> str:
    """Return what comes after the @ (the company, usually), leaving out the part that often is a person's name."""
    return email_address.rpartition("@")[2]


def item_count_text(count: int) -> str:
    """Write a number of lines in Portuguese: 1 item, 20 itens."""
    if count == 1:
        return "1 item"
    return f"{count} itens"


def cut(text: str, max_length: int) -> str:
    """Cut a text at max_length characters, between two words when there is a space near the end, marking the cut."""
    if len(text) <= max_length:
        return text
    kept_text = text[:max_length]
    # Only a space in the second half counts: a text that is one long word is still cut inside it.
    last_space = kept_text.rfind(" ", max_length // 2)
    if last_space != -1:
        kept_text = kept_text[:last_space]
    return kept_text.rstrip(" ,;:/-") + "…"
