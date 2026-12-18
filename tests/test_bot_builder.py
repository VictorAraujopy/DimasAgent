"""Tests for putting the quote parts together, without files or network."""

from pathlib import Path

import pytest

from dimasagent.agent.memory import ConversationMemory
from dimasagent.bot import bot_builder
from dimasagent.bot.bot_builder import QuoteRecipientNotAllowedError, build_quote_parts
from dimasagent.settings import QuoteSettings
from fake_quotes import STORE
from fake_settings import telegram_settings


def test_without_a_recipient_quotes_stay_off(tmp_path: Path) -> None:
    """No delivery between polls and no quote tools for the LLM."""
    memory = ConversationMemory(tmp_path / "memory.db", token_limit=10_000)

    quote_parts = build_quote_parts(None, telegram_settings(allowed_user_ids="111"), memory)

    assert (quote_parts.delivery, quote_parts.tools) == (None, [])


def test_a_recipient_outside_the_allowed_list_stops_the_start(tmp_path: Path) -> None:
    """Quotes carry customer data and purchase prices: they go only to someone the bot already talks to."""
    memory = ConversationMemory(tmp_path / "memory.db", token_limit=10_000)
    quote_settings = QuoteSettings.model_validate({"QUOTE_RECIPIENT_USER_ID": "999"})

    with pytest.raises(QuoteRecipientNotAllowedError, match="TELEGRAM_ALLOWED_USER_IDS"):
        build_quote_parts(quote_settings, telegram_settings(allowed_user_ids="111"), memory)


@pytest.mark.parametrize(("request_folder", "has_build_quote"), [(None, False), ("chat_requests", True)])
def test_build_quote_is_on_only_with_budgetagents_request_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request_folder: str | None, has_build_quote: bool
) -> None:
    """Without QUOTE_REQUEST_DIR the LLM never gets a tool whose requests would go nowhere."""
    # The quote store and inbox use paths relative to the working folder: here, the test's own.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(bot_builder, "load_store_profile", lambda: STORE)
    memory = ConversationMemory(tmp_path / "memory.db", token_limit=10_000)
    setting_values = {"QUOTE_RECIPIENT_USER_ID": "111"}
    if request_folder is not None:
        setting_values["QUOTE_REQUEST_DIR"] = request_folder

    quote_parts = build_quote_parts(QuoteSettings.model_validate(setting_values), telegram_settings(allowed_user_ids="111"), memory)

    tool_names = [tool.name for tool in quote_parts.tools]
    assert ("build_quote" in tool_names) == has_build_quote
    assert {"read_quote", "change_quote", "send_quote_pdf", "set_quote_margin"} <= set(tool_names)
