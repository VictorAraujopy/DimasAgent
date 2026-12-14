"""Deliver the quotes BudgetAgent hands over: the bot calls this between two polls, in its one loop.

Two steps: take the files waiting in the inbox folder into the quote store,
then send each quote what it still lacks, in two sends. First the PDF with its
caption, which makes the quote delivered and leaves a short note in the chat's
memory, so the conversation knows the quote exists; then the message with where
the online prices were seen. Each send is marked as soon as Telegram takes it,
so after a failure the next loop repeats only the send that failed: nothing is
lost, and a PDF already in the chat never comes again, unless Dimas stops right
between sending it and marking it. When Telegram fails, the rest waits for the
next loop; any other failure is logged and the next quote goes on.
"""

import logging
from pathlib import Path

from dimasagent.agent.memory import ConversationMemory
from dimasagent.quotes.quote_inbox import QUOTE_INBOX_FOLDER, create_inbox_folder, receive_waiting_quotes
from dimasagent.quotes.quote_messages import delivery_caption_html, memory_note_turn, quote_label
from dimasagent.quotes.quote_sender import QuoteSender
from dimasagent.quotes.quote_store import QuoteStore, StoredQuote
from dimasagent.telegram.telegram_api import TelegramRequestError

LOGGER = logging.getLogger(__name__)


class QuoteDelivery:
    """Takes handed-over quotes from the inbox folder to the recipient's chat."""

    def __init__(
        self,
        store: QuoteStore,
        sender: QuoteSender,
        memory: ConversationMemory,
        recipient_chat_id: int,
        inbox_folder: Path = QUOTE_INBOX_FOLDER,
    ) -> None:
        """Deliver to this chat, from this folder (created when missing), keeping quotes in this store and notes in this memory."""
        create_inbox_folder(inbox_folder)
        self.store = store
        self.sender = sender
        self.memory = memory
        self.recipient_chat_id = recipient_chat_id
        self.inbox_folder = inbox_folder

    def deliver_waiting_quotes(self) -> None:
        """Store the quotes waiting in the folder, then send each quote what it still lacks, oldest first."""
        receive_waiting_quotes(self.store, self.inbox_folder, self.recipient_chat_id)
        for stored in self.store.quotes_to_send():
            try:
                self.deliver(stored)
            except TelegramRequestError as telegram_error:
                LOGGER.warning("could not deliver quote %s, trying again on the next loop: %s", quote_label(stored), telegram_error)
                return
            except Exception:
                LOGGER.exception("failed to deliver quote %s", quote_label(stored))

    def deliver(self, stored: StoredQuote) -> None:
        """Send the PDF, unless it already reached the chat on an earlier loop, then the sources."""
        if not stored.delivered:
            self.deliver_pdf(stored)
        self.deliver_sources(stored)
        LOGGER.info("quote %s delivered to chat %d", quote_label(stored), stored.chat_id)

    def deliver_pdf(self, stored: StoredQuote) -> None:
        """Send the PDF with its caption, mark the quote delivered, then keep the note in the chat's memory."""
        self.sender.send_pdf(stored.chat_id, stored, delivery_caption_html(stored))
        # Marked before the note: if keeping the note fails, the PDF must still not go again.
        self.store.mark_delivered(stored.number)
        self.memory.add_turn(stored.chat_id, memory_note_turn(stored))

    def deliver_sources(self, stored: StoredQuote) -> None:
        """Send where the online prices were seen, and mark it sent."""
        self.sender.send_sources(stored.chat_id, stored)
        self.store.mark_sources_sent(stored.number)
