"""Send a quote's PDF, its spreadsheet of sources and the texts about it to a chat: what the delivery and the quote tools share.

The PDF is printed from the stored quote at the moment it is sent, under the
quote's name (AG-12, or AG-12 rev. 2), with the store's header from data/store/.
A new quote goes in one message: its PDF and, when it has online lines, the
spreadsheet of where their prices were seen, under one caption.
"""

from dimasagent.quotes.quote_messages import delivery_caption_html, online_lines, pdf_file_name, quote_label, sources_file_name
from dimasagent.quotes.quote_renderer import render_quote_pdf
from dimasagent.quotes.quote_store import StoredQuote
from dimasagent.quotes.sources_sheet import sources_sheet
from dimasagent.quotes.store_profile import StoreProfile
from dimasagent.settings import TelegramSettings
from dimasagent.telegram.telegram_api import send_document_with_html_caption, send_documents_with_html_caption, send_message


class QuoteSender:
    """Prints quotes with the store's header and sends them, and what goes with them, through the bot."""

    def __init__(self, telegram_settings: TelegramSettings, store_profile: StoreProfile) -> None:
        """Send through this bot, printing under this store's header."""
        self.telegram_settings = telegram_settings
        self.store_profile = store_profile

    def send_delivery(self, chat_id: int, stored: StoredQuote) -> None:
        """Send a new quote in one message: its PDF and, when it has online lines, the spreadsheet of sources, under the delivery caption."""
        caption_html = delivery_caption_html(stored)
        if not online_lines(stored):
            self.send_pdf(chat_id, stored, caption_html)
            return
        pdf_document = (pdf_file_name(stored), self.printed_pdf(stored))
        sheet_document = (sources_file_name(stored), sources_sheet(stored))
        send_documents_with_html_caption(self.telegram_settings, chat_id, [pdf_document, sheet_document], caption_html)

    def send_pdf(self, chat_id: int, stored: StoredQuote, caption_html: str) -> None:
        """Print the quote's revision to PDF and send it to the chat under the caption, written in Telegram's HTML."""
        pdf_content = self.printed_pdf(stored)
        send_document_with_html_caption(self.telegram_settings, chat_id, pdf_file_name(stored), pdf_content, caption_html)

    def printed_pdf(self, stored: StoredQuote) -> bytes:
        """Print the quote's revision to PDF, under its name and with the store's header."""
        return render_quote_pdf(stored.quote, quote_label(stored), self.store_profile)

    def send_text(self, chat_id: int, text: str) -> None:
        """Send a plain text written by the code, like the list of a revision's changes."""
        send_message(self.telegram_settings, chat_id, text)
