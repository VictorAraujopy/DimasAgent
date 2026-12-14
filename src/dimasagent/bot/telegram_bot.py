"""The Telegram bot: waits for messages and answers each one, forever.

One loop, one message at a time: wait for messages (long polling), answer each
(a photo or a PDF is read first, see attachments/), and between polls read the
product catalog again when it gets old and deliver the quotes BudgetAgent
handed over (see quotes/quote_delivery.py), if quotes are on. Photos and files sent together arrive
as separate messages and are answered once, together (see albums.py). A store team sends few messages, so a
second message waits a few seconds for the first one's answer instead of the
code juggling threads around a shared memory.

Only people in TELEGRAM_ALLOWED_USER_IDS, in a private chat with the bot, get
anything back. Anyone else is ignored without an answer (no LLM spent, nothing
confirmed) and logged with their id, so it can be added to the list.
"""

import logging
import time

from dimasagent.agent.chat_agent import ChatAgent
from dimasagent.attachments.attachment_reader import AttachmentRefusedError, messages_for_agent
from dimasagent.bling.bling_auth import BlingTokenRequestError
from dimasagent.bling.bling_client import BlingRequestError
from dimasagent.bling.product_catalog import ProductCatalog
from dimasagent.bot.albums import grouped_by_album, with_rest_of_albums
from dimasagent.bot.rate_limiter import RateLimiter
from dimasagent.llm.openrouter_client import AllModelsFailedError
from dimasagent.quotes.quote_delivery import QuoteDelivery
from dimasagent.settings import TelegramSettings
from dimasagent.telegram.telegram_api import TelegramRequestError, get_bot_username, get_updates, send_message, send_typing
from dimasagent.telegram.update_schema import IncomingMessage, incoming_message_from
from dimasagent.tools.tool_schema import Requester

LOGGER = logging.getLogger(__name__)

SECONDS_AFTER_TELEGRAM_FAILURE = 5
NEW_CONVERSATION_COMMANDS = {"/start", "/novo"}
GREETING_TEXT = (
    "Oi! Eu sou o Dimas, assistente da equipe da loja. Consulto produtos, preços e estoque, crio, altero e apago "
    "produtos (sempre com a sua confirmação), leio foto e PDF, e abro um ticket pro desenvolvedor quando algo não "
    "funciona. Comecei uma conversa nova: o que você precisa?"
)
UNSUPPORTED_MESSAGE_TEXT = "Por enquanto eu entendo texto, foto e PDF."
SLOW_DOWN_TEXT = "Muitas mensagens em pouco tempo. Espera um minutinho e manda de novo?"
TROUBLE_TEXT = "Tive um problema pra responder agora. Tenta de novo daqui a pouco?"


class TelegramBot:
    """Receives the Telegram messages and sends back what each one gets."""

    def __init__(
        self,
        telegram_settings: TelegramSettings,
        agent: ChatAgent,
        catalog: ProductCatalog,
        message_limiter: RateLimiter,
        quote_delivery: QuoteDelivery | None = None,
    ) -> None:
        """Answer through this bot, with this agent and catalog, within this per-person message limit; deliver quotes when given a delivery."""
        self.telegram_settings = telegram_settings
        self.agent = agent
        self.catalog = catalog
        self.message_limiter = message_limiter
        self.quote_delivery = quote_delivery

    def run_forever(self) -> None:
        """Say who the bot is, then wait for messages and answer them, one at a time, forever."""
        LOGGER.info("Dimas is up as @%s", get_bot_username(self.telegram_settings))
        if not self.telegram_settings.allowed_user_ids:
            LOGGER.warning("TELEGRAM_ALLOWED_USER_IDS is empty: every message is ignored (the log shows who wrote)")
        offset: int | None = None
        while True:
            self.refresh_catalog_if_old()
            self.deliver_waiting_quotes()
            updates = self.receive_updates(offset)
            if updates:
                # The next poll confirms these updates, so a message that breaks the bot never comes back.
                offset = updates[-1]["update_id"] + 1
            for sent_together in grouped_by_album(messages_in(updates)):
                self.handle_messages(sent_together)

    def refresh_catalog_if_old(self) -> None:
        """Read the catalog again when it is old; on failure keep the old one and try on the next loop."""
        try:
            self.catalog.refresh_if_old()
        except (BlingRequestError, BlingTokenRequestError) as bling_error:
            LOGGER.warning("could not read the product catalog: %s", bling_error)

    def deliver_waiting_quotes(self) -> None:
        """Deliver the quotes waiting, when quotes are on; a failure is logged and never stops the bot."""
        if self.quote_delivery is None:
            return
        try:
            self.quote_delivery.deliver_waiting_quotes()
        except Exception:
            LOGGER.exception("failed to deliver the waiting quotes")

    def receive_updates(self, offset: int | None) -> list[dict]:
        """Wait for new updates, and for the rest of any album they start; when Telegram fails, pause a little and return none."""
        try:
            updates = get_updates(self.telegram_settings, offset)
        except TelegramRequestError as telegram_error:
            LOGGER.warning("could not get updates: %s", telegram_error)
            time.sleep(SECONDS_AFTER_TELEGRAM_FAILURE)
            return []
        return with_rest_of_albums(self.telegram_settings, updates)

    def handle_messages(self, sent_together: list[IncomingMessage]) -> None:
        """Answer what a person sent at once, logging any failure so one bad message never stops the bot."""
        try:
            self.answer_messages(sent_together)
        except Exception:
            LOGGER.exception("failed to answer chat %d", sent_together[0].chat_id)

    def answer_messages(self, sent_together: list[IncomingMessage]) -> None:
        """Check who wrote and what, then send back a command's reply, a refusal, or one agent answer for all of it."""
        first_message = sent_together[0]
        if not self.may_talk(first_message):
            LOGGER.info(
                "ignored a message from user %d (%s): not allowed or not a private chat", first_message.user_id, first_message.user_name
            )
            return
        if all(message.text is None and message.sent_file is None for message in sent_together):
            reply_text = UNSUPPORTED_MESSAGE_TEXT
        elif is_new_conversation_command(first_message.text):
            self.agent.start_new_conversation(first_message.chat_id)
            reply_text = GREETING_TEXT
        elif not self.message_limiter.allow(first_message.user_id):
            reply_text = SLOW_DOWN_TEXT
        else:
            reply_text = self.ask_agent(sent_together)
        send_message(self.telegram_settings, first_message.chat_id, reply_text)

    def may_talk(self, message: IncomingMessage) -> bool:
        """Tell whether the sender is allowed and writes in a private chat (in a group, others would read the answers)."""
        return message.is_private_chat and message.user_id in self.telegram_settings.allowed_user_ids

    def ask_agent(self, sent_together: list[IncomingMessage]) -> str:
        """Read what the person sent and return the agent's answer; any failure becomes a short reply instead of silence."""
        first_message = sent_together[0]
        self.show_typing(first_message.chat_id)
        if len(sent_together) > 1:
            LOGGER.info("chat %d: an album of %d messages, answered once", first_message.chat_id, len(sent_together))
        requester = Requester(
            user_id=first_message.user_id,
            name=first_message.user_name,
            chat_id=first_message.chat_id,
            message_text=typed_text(sent_together),
        )
        try:
            agent_input = messages_for_agent(self.telegram_settings, sent_together)
            return self.agent.answer(first_message.chat_id, requester, agent_input.text, agent_input.image_data_urls)
        except AttachmentRefusedError as refusal:
            return str(refusal)
        except AllModelsFailedError as models_error:
            LOGGER.error("no model answered: %s", models_error)
            return TROUBLE_TEXT
        except Exception:
            LOGGER.exception("unexpected failure while answering chat %d", first_message.chat_id)
            return TROUBLE_TEXT


    def show_typing(self, chat_id: int) -> None:
        """Show "typing..." in the chat; when Telegram fails, go on without it, since the answer is what matters."""
        try:
            send_typing(self.telegram_settings, chat_id)
        except TelegramRequestError as telegram_error:
            LOGGER.warning("could not show typing in chat %d: %s", chat_id, telegram_error)


def messages_in(updates: list[dict]) -> list[IncomingMessage]:
    """Read the message of each update, skipping updates without one, and logging any that cannot be read."""
    messages: list[IncomingMessage] = []
    for update in updates:
        try:
            message = incoming_message_from(update)
        except Exception:
            LOGGER.exception("could not read update %d", update["update_id"])
            continue
        if message is not None:
            messages.append(message)
    return messages


def typed_text(sent_together: list[IncomingMessage]) -> str:
    """Return what the person typed (texts and captions), without the files' content."""
    return "\n".join(message.text for message in sent_together if message.text)


def is_new_conversation_command(text: str | None) -> bool:
    """Tell whether the text is /start or /novo, alone or followed by anything; a photo without caption has no text."""
    if text is None:
        return False
    words = text.strip().lower().split()
    return bool(words) and words[0] in NEW_CONVERSATION_COMMANDS
