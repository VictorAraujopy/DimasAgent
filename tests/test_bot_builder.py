"""Tests for putting the quote parts together, without files or network."""

from pathlib import Path

import pytest

from dimasagent.agent.memory import ConversationMemory
from dimasagent.bot.bot_builder import QuoteRecipientNotAllowedError, build_quote_parts
from dimasagent.settings import QuoteSettings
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
