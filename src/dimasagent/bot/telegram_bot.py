"""The Telegram bot: waits for messages and answers each one, forever.

One loop, one message at a time: wait for messages (long polling), answer each
(a photo or a PDF is read first, see attachments/), and between polls read the
product catalog again when it gets old. A store team sends few messages, so a
second message waits a few seconds for the first one's answer instead of the
code juggling threads around a shared memory.

Only people in TELEGRAM_ALLOWED_USER_IDS, in a private chat with the bot, get
anything back. Anyone else is ignored without an answer (no LLM spent, nothing
confirmed) and logged with their id, so it can be added to the list.
"""

import logging
import time

from dimasagent.agent.chat_agent import ChatAgent
from dimasagent.attachments.attachment_reader import AttachmentRefusedError, message_for_agent
from dimasagent.bling.bling_auth import BlingTokenRequestError
from dimasagent.bling.bling_client import BlingRequestError
from dimasagent.bling.product_catalog import ProductCatalog
from dimasagent.bot.rate_limiter import RateLimiter
from dimasagent.llm.openrouter_client import AllModelsFailedError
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
        self, telegram_settings: TelegramSettings, agent: ChatAgent, catalog: ProductCatalog, message_limiter: RateLimiter
    ) -> None:
        """Answer through this bot, with this agent and catalog, within this per-person message limit."""
        self.telegram_settings = telegram_settings
        self.agent = agent
        self.catalog = catalog
        self.message_limiter = message_limiter

    def run_forever(self) -> None:
        """Say who the bot is, then wait for messages and answer them, one at a time, forever."""
        LOGGER.info("Dimas is up as @%s", get_bot_username(self.telegram_settings))
        if not self.telegram_settings.allowed_user_ids:
            LOGGER.warning("TELEGRAM_ALLOWED_USER_IDS is empty: every message is ignored (the log shows who wrote)")
        offset: int | None = None
        while True:
            self.refresh_catalog_if_old()
            for update in self.receive_updates(offset):
                # The next poll confirms this update, so a message that breaks the bot never comes back.
                offset = update["update_id"] + 1
                self.handle_update(update)

    def refresh_catalog_if_old(self) -> None:
        """Read the catalog again when it is old; on failure keep the old one and try on the next loop."""
        try:
            self.catalog.refresh_if_old()
        except (BlingRequestError, BlingTokenRequestError) as bling_error:
            LOGGER.warning("could not read the product catalog: %s", bling_error)

    def receive_updates(self, offset: int | None) -> list[dict]:
        """Wait for new updates; when Telegram fails, pause a little and return none."""
        try:
            return get_updates(self.telegram_settings, offset)
        except TelegramRequestError as telegram_error:
            LOGGER.warning("could not get updates: %s", telegram_error)
            time.sleep(SECONDS_AFTER_TELEGRAM_FAILURE)
            return []

    def handle_update(self, update: dict) -> None:
        """Answer the message inside one update, logging any failure so one bad message never stops the bot."""
        try:
            message = incoming_message_from(update)
            if message is not None:
                self.answer_message(message)
        except Exception:
            LOGGER.exception("failed to handle update %d", update["update_id"])

    def answer_message(self, message: IncomingMessage) -> None:
        """Check who wrote and what, then send back a command's reply, a refusal, or the agent's answer."""
        if not self.may_talk(message):
            LOGGER.info("ignored a message from user %d (%s): not allowed or not a private chat", message.user_id, message.user_name)
            return
        if message.text is None and message.sent_file is None:
            reply_text = UNSUPPORTED_MESSAGE_TEXT
        elif is_new_conversation_command(message.text):
            self.agent.start_new_conversation(message.chat_id)
            reply_text = GREETING_TEXT
        elif not self.message_limiter.allow(message.user_id):
            reply_text = SLOW_DOWN_TEXT
        else:
            reply_text = self.ask_agent(message)
        send_message(self.telegram_settings, message.chat_id, reply_text)

    def may_talk(self, message: IncomingMessage) -> bool:
        """Tell whether the sender is allowed and writes in a private chat (in a group, others would read the answers)."""
        return message.is_private_chat and message.user_id in self.telegram_settings.allowed_user_ids

    def ask_agent(self, message: IncomingMessage) -> str:
        """Read what the person sent and return the agent's answer; any failure becomes a short reply instead of silence."""
        send_typing(self.telegram_settings, message.chat_id)
        requester = Requester(
            user_id=message.user_id, name=message.user_name, chat_id=message.chat_id, message_text=message.text or ""
        )
        try:
            agent_input = message_for_agent(self.telegram_settings, message)
            return self.agent.answer(message.chat_id, requester, agent_input.text, agent_input.image_data_urls)
        except AttachmentRefusedError as refusal:
            return str(refusal)
        except AllModelsFailedError as models_error:
            LOGGER.error("no model answered: %s", models_error)
            return TROUBLE_TEXT
        except Exception:
            LOGGER.exception("unexpected failure while answering chat %d", message.chat_id)
            return TROUBLE_TEXT


def is_new_conversation_command(text: str | None) -> bool:
    """Tell whether the text is /start or /novo, alone or followed by anything; a photo without caption has no text."""
    if text is None:
        return False
    words = text.strip().lower().split()
    return bool(words) and words[0] in NEW_CONVERSATION_COMMANDS
