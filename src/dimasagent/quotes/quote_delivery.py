"""Deliver the quotes BudgetAgent hands over: the bot calls this between two polls, in its one loop.

Two steps: take the files waiting in the inbox folder into the quote store,
then send each quote not delivered yet, in one message: its PDF and, when it
has online lines, the spreadsheet of where their prices were seen, under one
caption. Once Telegram takes the message the quote is marked delivered, and
only then a short note goes into the chat's memory, so the conversation knows
the quote exists. When the send fails nothing is marked, and the next loop
sends the whole message again: nothing is lost, and a quote already in the
chat never comes again, unless Dimas stops right between sending it and marking
it. When Telegram fails, the rest waits for the next loop; any other failure is
logged and the next quote goes on.
"""

import logging
from pathlib import Path

from dimasagent.agent.memory import ConversationMemory
from dimasagent.quotes.quote_inbox import QUOTE_INBOX_FOLDER, create_inbox_folder, receive_waiting_quotes
from dimasagent.quotes.quote_messages import memory_note_turn, quote_label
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
        """Send the quote in one message, mark it delivered, then keep the note in the chat's memory."""
        self.sender.send_delivery(stored.chat_id, stored)
        # Marked before the note: if keeping the note fails, the quote must still not go again.
        self.store.mark_delivered(stored.number)
        self.memory.add_turn(stored.chat_id, memory_note_turn(stored))
        LOGGER.info("quote %s delivered to chat %d", quote_label(stored), stored.chat_id)
