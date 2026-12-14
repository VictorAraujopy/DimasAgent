"""What Dimas writes about a quote, built by code and never by the LLM: its name, captions, sources, memory note and changes.

The caption and the sources go straight to Telegram. The sources say where each
online price was seen, and so what the store would pay: they never pass
through the LLM nor enter the memory (purchase data stays out of the LLM). The
memory gets a short note naming only the sender's domain, the way BudgetAgent
masks e-mail addresses before its LLM. The caption and the sources are HTML, to
hide each long link behind a few words (the e-mail's behind "Abrir o e-mail",
each listing's behind its store's name): every text in them is escaped, since
subjects, descriptions and store names come from outside and must never become
tags, and only https links become links.
"""

import html
from decimal import Decimal
from urllib.parse import quote
from zoneinfo import ZoneInfo

from dimasagent.agent.memory import Turn
from dimasagent.llm.chat_messages import assistant_message, user_message
from dimasagent.quotes.brazilian_format import money_br, plain_number_br
from dimasagent.quotes.quote_schema import OnlineSource, PriceSource, QuoteLine, UnpricedItem
from dimasagent.quotes.quote_store import StoredQuote

# Quotes are dated and timed by the store's clock, whatever time zone the machine runs in.
STORE_TIME_ZONE = ZoneInfo("America/Sao_Paulo")
QUOTE_NUMBER_PREFIX = "AG-"
SENT_AT_FORMAT = "%d/%m/%Y às %H:%M"
# An item's short name in every message about a quote (caption, sources, list of changes): the PDF has it whole.
SHORT_DESCRIPTION_LENGTH = 40
# These cuts keep a caption's visible text (its link is hidden) under Telegram's 1024 characters.
CAPTION_SUBJECT_LENGTH = 150
CAPTION_UNPRICED_ITEMS = 8
# A source line shows at most ~150 characters (item and store cut, link hidden): 20 of them stay well under Telegram's 4096.
SOURCE_LINES_PER_MESSAGE = 20
STORE_NAME_LENGTH = 30
NO_STORE_NAME = "loja sem nome"
OPEN_EMAIL_TEXT = "Abrir o e-mail"
# What a URL may keep as it is (its structure, and escapes already made); anything else, like the spaces and
# accents Google Shopping leaves in its links, is percent-encoded, or Telegram may refuse the link.
URL_SAFE_CHARACTERS = ":/?#[]@!$&'()*+,;=%"
ALL_FROM_BLING_TEXT = "Todos os preços deste orçamento saíram do cadastro do Bling."
REST_FROM_BLING_TEXT = "Os outros itens saíram do cadastro do Bling."
DELIVERY_NOTE = (
    "[Automatic notice, not written by the person: the quote summarized in the answer below was just delivered "
    "to this chat as a PDF, followed by where its online prices were seen. Read it with read_quote.]"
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


def pdf_caption(stored: StoredQuote) -> str:
    """Head every PDF's caption with the quote's name, its number of lines and its total (no outside text: safe as HTML)."""
    quote = stored.quote
    return f"Orçamento {quote_label(stored)} · {item_count_text(len(quote.lines))} · {money_br(quote.items_total)}"


def delivery_caption_html(stored: StoredQuote) -> str:
    """Caption a newly delivered quote: name and total, who asked and when, the subject, the e-mail behind a link, what has no price."""
    caption_lines = [
        pdf_caption(stored),
        html.escape(f"Pedido de {stored.quote.customer_email}, {sent_at_text(stored)}"),
        html.escape(f"Assunto: {cut(stored.email.subject, CAPTION_SUBJECT_LENGTH)}"),
        link_html(stored.email.gmail_link, OPEN_EMAIL_TEXT),
    ]
    if stored.quote.unpriced_items:
        caption_lines.append(html.escape(unpriced_text(stored.quote.unpriced_items)))
    return "\n".join(caption_lines)


def source_messages(stored: StoredQuote) -> list[str]:
    """Write where each online line's price was seen, as HTML messages of at most SOURCE_LINES_PER_MESSAGE lines."""
    numbered_lines = list(enumerate(stored.quote.lines, start=1))
    online_lines = [(number, line) for number, line in numbered_lines if line.price_source == PriceSource.ONLINE]
    if not numbered_lines:
        return []
    if not online_lines:
        return [ALL_FROM_BLING_TEXT]
    source_lines = [source_line_html(number, line) for number, line in online_lines]
    message_chunks = [
        source_lines[start : start + SOURCE_LINES_PER_MESSAGE] for start in range(0, len(source_lines), SOURCE_LINES_PER_MESSAGE)
    ]
    message_chunks[0].insert(0, sources_header_html(stored))
    if len(online_lines) < len(numbered_lines):
        message_chunks[-1].append(REST_FROM_BLING_TEXT)
    return ["\n".join(chunk) for chunk in message_chunks]


def sources_header_html(stored: StoredQuote) -> str:
    """Say what follows and how the sale price came from the price seen."""
    markup_text = plain_number_br(stored.quote.markup_percent)
    return f"<b>Fontes dos itens da internet</b> (no orçamento: preço visto + {markup_text}%)"


def source_line_html(line_number: int, line: QuoteLine) -> str:
    """Write one online line's source: the item's short name, the store with the listing behind its name, the listing's price."""
    source = line.online_source
    item_text = html.escape(cut(line.description, SHORT_DESCRIPTION_LENGTH))
    store_link = link_html(source.listing_url, cut(source.store or NO_STORE_NAME, STORE_NAME_LENGTH))
    price_text = html.escape(listing_price_text(source, line.unit))
    return f"{line_number}. {item_text}: {store_link}, {price_text}"


def link_html(url: str, text: str) -> str:
    """Write the text as a link to the URL when the URL is https, as plain text otherwise; both escaped."""
    escaped_text = html.escape(text)
    if not url.startswith("https://"):
        return escaped_text
    encoded_url = quote(url, safe=URL_SAFE_CHARACTERS)
    return f'<a href="{html.escape(encoded_url)}">{escaped_text}</a>'


def listing_price_text(source: OnlineSource, unit: str) -> str:
    """Say what one listing costs and, for a kit or a roll, how much it holds and how many to buy: R$ 18,37 por 10 UN (comprar 3)."""
    listing_price = money_br(source.listing_price)
    if source.units_per_listing == 1:
        return f"{listing_price} por {unit}"
    return f"{listing_price} por {source.units_per_listing} {unit} (comprar {source.listings_to_buy})"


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
