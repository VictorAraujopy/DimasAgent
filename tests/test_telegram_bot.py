"""Tests for what one incoming message gets back from the bot, with Telegram and the agent replaced by fakes."""

from datetime import timedelta

import pytest

from dimasagent.bling.product_catalog import ProductCatalog
from dimasagent.bot import telegram_bot
from dimasagent.bot.rate_limiter import RateLimiter
from dimasagent.bot.telegram_bot import GREETING_TEXT, ONLY_TEXT_TEXT, SLOW_DOWN_TEXT, TROUBLE_TEXT, TelegramBot
from dimasagent.llm.openrouter_client import AllModelsFailedError
from dimasagent.telegram.update_schema import IncomingMessage
from dimasagent.tools.tool_schema import Requester
from fake_settings import bling_settings, telegram_settings

ALLOWED_USER = 111
STRANGER = 999


class FakeAgent:
    """Stands in for ChatAgent: answers with a fixed text or raises the given error, and records what it got."""

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.questions: list[str] = []
        self.forgotten_chats: list[int] = []

    def answer(self, chat_id: int, requester: Requester, text: str) -> str:
        """Record the question and answer it, or raise."""
        self.questions.append(text)
        if self.error is not None:
            raise self.error
        return "resposta do agente"

    def forget(self, chat_id: int) -> None:
        """Record that the chat started over."""
        self.forgotten_chats.append(chat_id)


@pytest.fixture
def sent_texts(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Replace sending with a record of the texts sent; typing is ignored."""
    texts: list[str] = []
    monkeypatch.setattr(telegram_bot, "send_message", lambda settings, chat_id, text: texts.append(text))
    monkeypatch.setattr(telegram_bot, "send_typing", lambda settings, chat_id: None)
    return texts


def message(text: str | None, user_id: int = ALLOWED_USER, private: bool = True) -> IncomingMessage:
    """An incoming message from the given person."""
    return IncomingMessage(chat_id=user_id, is_private_chat=private, user_id=user_id, user_name="Ana", text=text)


def bot_with(agent: FakeAgent, messages_per_minute: int = 10) -> TelegramBot:
    """A bot where only ALLOWED_USER may talk; its catalog is never read in these tests."""
    limiter = RateLimiter(messages_per_minute, timedelta(minutes=1))
    return TelegramBot(telegram_settings(allowed_user_ids=str(ALLOWED_USER)), agent, ProductCatalog(bling_settings()), limiter)


def test_an_allowed_person_gets_the_agent_answer(sent_texts: list[str]) -> None:
    """The text goes to the agent and its answer goes back."""
    agent = FakeAgent()

    bot_with(agent).answer_message(message("tem fita?"))

    assert agent.questions == ["tem fita?"]
    assert sent_texts == ["resposta do agente"]


def test_a_stranger_gets_nothing_and_costs_nothing(sent_texts: list[str]) -> None:
    """No answer, no LLM call."""
    agent = FakeAgent()

    bot_with(agent).answer_message(message("tem fita?", user_id=STRANGER))

    assert agent.questions == []
    assert sent_texts == []


def test_an_allowed_person_in_a_group_is_ignored(sent_texts: list[str]) -> None:
    """Others in the group would read prices and stock."""
    bot_with(FakeAgent()).answer_message(message("tem fita?", private=False))

    assert sent_texts == []


def test_start_and_novo_begin_a_new_conversation(sent_texts: list[str]) -> None:
    """Both commands clear the chat's memory and greet."""
    agent = FakeAgent()
    bot = bot_with(agent)

    bot.answer_message(message("/start"))
    bot.answer_message(message("/novo"))

    assert agent.forgotten_chats == [ALLOWED_USER, ALLOWED_USER]
    assert sent_texts == [GREETING_TEXT, GREETING_TEXT]
    assert agent.questions == []


def test_a_photo_gets_a_notice(sent_texts: list[str]) -> None:
    """Only text is understood for now."""
    bot_with(FakeAgent()).answer_message(message(None))

    assert sent_texts == [ONLY_TEXT_TEXT]


def test_too_many_messages_get_asked_to_slow_down(sent_texts: list[str]) -> None:
    """Over the limit, the agent is not called."""
    agent = FakeAgent()
    bot = bot_with(agent, messages_per_minute=1)

    bot.answer_message(message("primeira"))
    bot.answer_message(message("segunda"))

    assert agent.questions == ["primeira"]
    assert sent_texts == ["resposta do agente", SLOW_DOWN_TEXT]


@pytest.mark.parametrize("error", [AllModelsFailedError("all failed"), KeyError("bug")], ids=["models-down", "bug"])
def test_a_failing_agent_still_gets_the_person_an_answer(sent_texts: list[str], error: Exception) -> None:
    """Never silence: the person gets a short apology."""
    bot_with(FakeAgent(error=error)).answer_message(message("tem fita?"))

    assert sent_texts == [TROUBLE_TEXT]
