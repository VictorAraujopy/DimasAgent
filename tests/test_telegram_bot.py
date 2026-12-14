"""Tests for what one incoming message gets back from the bot, with Telegram and the agent replaced by fakes."""

import logging
from datetime import timedelta

import pytest

from dimasagent.attachments.attachment_reader import AttachmentRefusedError
from dimasagent.attachments.attachment_schema import MessageForAgent
from dimasagent.bling.product_catalog import ProductCatalog
from dimasagent.bot import telegram_bot
from dimasagent.bot.rate_limiter import RateLimiter
from dimasagent.bot.telegram_bot import (
    GREETING_TEXT,
    SLOW_DOWN_TEXT,
    TROUBLE_TEXT,
    UNSUPPORTED_MESSAGE_TEXT,
    TelegramBot,
    messages_in,
)
from dimasagent.llm.openrouter_client import AllModelsFailedError
from dimasagent.telegram.telegram_api import TelegramConnectionError
from dimasagent.telegram.update_schema import IncomingMessage, SentFile
from dimasagent.tools.tool_schema import Requester
from fake_settings import bling_settings, telegram_settings

ALLOWED_USER = 111
STRANGER = 999
PHOTO = SentFile(file_id="photo-1", file_name="", mime_type="image/jpeg", file_size=1000)


class FakeAgent:
    """Stands in for ChatAgent: answers with a fixed text or raises the given error, and records what it got."""

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.questions: list[str] = []
        self.images: list[tuple[str, ...]] = []
        self.restarted_chats: list[int] = []

    def answer(self, chat_id: int, requester: Requester, text: str, image_data_urls: tuple[str, ...] = ()) -> str:
        """Record the question and its images, then answer it, or raise."""
        self.questions.append(text)
        self.images.append(image_data_urls)
        if self.error is not None:
            raise self.error
        return "resposta do agente"

    def start_new_conversation(self, chat_id: int) -> None:
        """Record that the chat started over."""
        self.restarted_chats.append(chat_id)


@pytest.fixture
def sent_texts(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Replace sending with a record of the texts sent; typing is ignored."""
    texts: list[str] = []
    monkeypatch.setattr(telegram_bot, "send_message", lambda settings, chat_id, text: texts.append(text))
    monkeypatch.setattr(telegram_bot, "send_typing", lambda settings, chat_id: None)
    return texts


def message(text: str | None, user_id: int = ALLOWED_USER, private: bool = True, sent_file: SentFile | None = None) -> IncomingMessage:
    """An incoming message from the given person, with an optional photo or document."""
    return IncomingMessage(
        chat_id=user_id, is_private_chat=private, user_id=user_id, user_name="Ana", text=text, sent_file=sent_file
    )


def bot_with(agent: FakeAgent, messages_per_minute: int = 10) -> TelegramBot:
    """A bot where only ALLOWED_USER may talk; its catalog is never read in these tests."""
    limiter = RateLimiter(messages_per_minute, timedelta(minutes=1))
    return TelegramBot(telegram_settings(allowed_user_ids=str(ALLOWED_USER)), agent, ProductCatalog(bling_settings()), limiter)


def test_an_allowed_person_gets_the_agent_answer(sent_texts: list[str]) -> None:
    """The text goes to the agent and its answer goes back."""
    agent = FakeAgent()

    bot_with(agent).answer_messages([message("tem fita?")])

    assert agent.questions == ["tem fita?"]
    assert sent_texts == ["resposta do agente"]


def test_a_stranger_gets_nothing_and_costs_nothing(sent_texts: list[str]) -> None:
    """No answer, no LLM call."""
    agent = FakeAgent()

    bot_with(agent).answer_messages([message("tem fita?", user_id=STRANGER)])

    assert agent.questions == []
    assert sent_texts == []


def test_an_allowed_person_in_a_group_is_ignored(sent_texts: list[str]) -> None:
    """Others in the group would read prices and stock."""
    bot_with(FakeAgent()).answer_messages([message("tem fita?", private=False)])

    assert sent_texts == []


def test_start_and_novo_begin_a_new_conversation(sent_texts: list[str]) -> None:
    """Both commands start a new conversation and greet."""
    agent = FakeAgent()
    bot = bot_with(agent)

    bot.answer_messages([message("/start")])
    bot.answer_messages([message("/novo")])

    assert agent.restarted_chats == [ALLOWED_USER, ALLOWED_USER]
    assert sent_texts == [GREETING_TEXT, GREETING_TEXT]
    assert agent.questions == []


def test_a_sticker_or_voice_gets_told_what_is_understood(sent_texts: list[str]) -> None:
    """No text and no photo or document: the agent is not called."""
    agent = FakeAgent()

    bot_with(agent).answer_messages([message(None)])

    assert sent_texts == [UNSUPPORTED_MESSAGE_TEXT]
    assert agent.questions == []


def test_a_photo_reaches_the_agent_as_an_image(sent_texts: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """What the attachment reader returns is what the agent gets."""
    read_photo = MessageForAgent(text="que peca e essa?", image_data_urls=("data:image/jpeg;base64,AAAA",))
    monkeypatch.setattr(telegram_bot, "messages_for_agent", lambda settings, sent_together: read_photo)
    agent = FakeAgent()

    bot_with(agent).answer_messages([message("que peca e essa?", sent_file=PHOTO)])

    assert agent.questions == ["que peca e essa?"]
    assert agent.images == [("data:image/jpeg;base64,AAAA",)]
    assert sent_texts == ["resposta do agente"]


def test_a_refused_file_gets_the_reason_and_costs_no_llm(sent_texts: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """The refusal is the answer, and the agent is not called."""

    def refuse(settings: object, sent_together: list[IncomingMessage]) -> MessageForAgent:
        raise AttachmentRefusedError("Esse tipo de arquivo eu ainda não leio.")

    monkeypatch.setattr(telegram_bot, "messages_for_agent", refuse)
    agent = FakeAgent()

    bot_with(agent).answer_messages([message(None, sent_file=PHOTO)])

    assert sent_texts == ["Esse tipo de arquivo eu ainda não leio."]
    assert agent.questions == []


def test_too_many_messages_get_asked_to_slow_down(sent_texts: list[str]) -> None:
    """Over the limit, the agent is not called."""
    agent = FakeAgent()
    bot = bot_with(agent, messages_per_minute=1)

    bot.answer_messages([message("primeira")])
    bot.answer_messages([message("segunda")])

    assert agent.questions == ["primeira"]
    assert sent_texts == ["resposta do agente", SLOW_DOWN_TEXT]


@pytest.mark.parametrize("error", [AllModelsFailedError("all failed"), KeyError("bug")], ids=["models-down", "bug"])
def test_a_failing_agent_still_gets_the_person_an_answer(sent_texts: list[str], error: Exception) -> None:
    """Never silence: the person gets a short apology."""
    bot_with(FakeAgent(error=error)).answer_messages([message("tem fita?")])

    assert sent_texts == [TROUBLE_TEXT]


def album_photo(number: int, caption: str | None = None) -> IncomingMessage:
    """One photo of an album sent by ALLOWED_USER; Telegram puts the caption on one photo only."""
    photo = SentFile(file_id=f"photo-{number}", file_name="", mime_type="image/jpeg", file_size=1000)
    return IncomingMessage(
        chat_id=ALLOWED_USER, is_private_chat=True, user_id=ALLOWED_USER, user_name="Ana", text=caption, sent_file=photo, media_group_id="a"
    )


def read_as_images(settings: object, sent_together: list[IncomingMessage]) -> MessageForAgent:
    """Stand in for the attachment reader: each photo becomes an invented image, and the captions the text."""
    captions = [photo.text for photo in sent_together if photo.text]
    images = tuple(f"data:image/jpeg;base64,{photo.sent_file.file_id}" for photo in sent_together if photo.sent_file)
    return MessageForAgent(text="\n\n".join(captions), image_data_urls=images)


def test_an_album_gets_one_answer_about_all_its_photos(sent_texts: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """Three photos sent together: one call to the agent with the three images, and one answer."""
    monkeypatch.setattr(telegram_bot, "messages_for_agent", read_as_images)
    agent = FakeAgent()

    bot_with(agent).answer_messages([album_photo(1, "quais sao essas?"), album_photo(2), album_photo(3)])

    assert agent.questions == ["quais sao essas?"]
    assert agent.images == [("data:image/jpeg;base64,photo-1", "data:image/jpeg;base64,photo-2", "data:image/jpeg;base64,photo-3")]
    assert sent_texts == ["resposta do agente"]


def test_an_album_counts_once_in_the_message_limit(sent_texts: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """Ten photos are one thing sent, not ten messages: they do not use up the person's minute."""
    monkeypatch.setattr(telegram_bot, "messages_for_agent", read_as_images)
    agent = FakeAgent()
    bot = bot_with(agent, messages_per_minute=2)

    bot.answer_messages([album_photo(number) for number in range(1, 11)])
    bot.answer_messages([message("e o preco?")])

    assert sent_texts == ["resposta do agente", "resposta do agente"]


def test_updates_without_a_readable_message_are_skipped_without_stopping_the_rest() -> None:
    """An update of another kind, or one that breaks the reading, never keeps the others from being answered."""
    text_update = {"update_id": 3, "message": {"chat": {"id": 1, "type": "private"}, "from": {"id": 1}, "text": "oi"}}
    updates = [{"update_id": 1, "edited_message": {}}, {"update_id": 2, "message": {"from": {"id": 1}}}, text_update]

    messages = messages_in(updates)

    assert [read_message.text for read_message in messages] == ["oi"]


def test_typing_that_fails_does_not_cost_the_answer(sent_texts: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """"typing..." is only a courtesy: when Telegram refuses it, the agent still answers."""

    def failing_typing(settings: object, chat_id: int) -> None:
        raise TelegramConnectionError("Telegram unreachable on sendChatAction: ConnectError after 0.1 s")

    monkeypatch.setattr(telegram_bot, "send_typing", failing_typing)
    agent = FakeAgent()

    bot_with(agent).answer_messages([message("tem fita?")])

    assert agent.questions == ["tem fita?"]
    assert sent_texts == ["resposta do agente"]


class BrokenQuoteDelivery:
    """A quote delivery that always fails, like one whose inbox folder cannot be read."""

    def deliver_waiting_quotes(self) -> None:
        """Fail."""
        raise OSError("permission denied")


def test_a_failing_quote_delivery_is_logged_and_the_bot_goes_on(caplog: pytest.LogCaptureFixture) -> None:
    """Quotes are an extra: their failure must never stop the bot from answering."""
    caplog.set_level(logging.ERROR, logger=telegram_bot.__name__)
    limiter = RateLimiter(10, timedelta(minutes=1))
    bot = TelegramBot(
        telegram_settings(allowed_user_ids=str(ALLOWED_USER)), FakeAgent(), ProductCatalog(bling_settings()), limiter, BrokenQuoteDelivery()
    )

    bot.deliver_waiting_quotes()

    assert "failed to deliver the waiting quotes" in caplog.text
