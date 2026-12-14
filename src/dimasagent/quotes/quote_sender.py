"""Send a quote's PDF and the texts about it to a chat: what the delivery and the quote tools share.

The PDF is printed from the stored quote at the moment it is sent, under the
quote's name (AG-12, or AG-12 rev. 2), with the store's header from data/store/.
"""

from dimasagent.quotes.quote_messages import pdf_file_name, quote_label, source_messages
from dimasagent.quotes.quote_renderer import render_quote_pdf
from dimasagent.quotes.quote_store import StoredQuote
from dimasagent.quotes.store_profile import StoreProfile
from dimasagent.settings import TelegramSettings
from dimasagent.telegram.telegram_api import send_document_with_html_caption, send_html_message, send_message


class QuoteSender:
    """Prints quotes with the store's header and sends them, and what goes with them, through the bot."""

    def __init__(self, telegram_settings: TelegramSettings, store_profile: StoreProfile) -> None:
        """Send through this bot, printing under this store's header."""
        self.telegram_settings = telegram_settings
        self.store_profile = store_profile

    def send_pdf(self, chat_id: int, stored: StoredQuote, caption_html: str) -> None:
        """Print the quote's revision to PDF and send it to the chat under the caption, written in Telegram's HTML."""
        pdf_content = render_quote_pdf(stored.quote, quote_label(stored), self.store_profile)
        send_document_with_html_caption(self.telegram_settings, chat_id, pdf_file_name(stored), pdf_content, caption_html)

    def send_sources(self, chat_id: int, stored: StoredQuote) -> None:
        """Send where each online price of the quote was seen, straight from the code to the chat."""
        for message_html in source_messages(stored):
            send_html_message(self.telegram_settings, chat_id, message_html)

    def send_text(self, chat_id: int, text: str) -> None:
        """Send a plain text written by the code, like the list of a revision's changes."""
        send_message(self.telegram_settings, chat_id, text)
