"""Tests for reading the configuration, one settings class per service."""

import pytest
from pydantic import ValidationError

from dimasagent.settings import GitHubSettings, LlmSettings, QuoteSettings
from fake_settings import telegram_settings


def test_model_list_is_split_and_blanks_are_skipped() -> None:
    """A comma-separated list becomes the models in order, without the empty entries."""
    settings = LlmSettings.model_validate({
        "OPENROUTER_API_KEY": "test-key",
        "CHAT_LLM_MODELS": "vendor/a, vendor/b,",
        "MEMORY_TOKEN_LIMIT": "1000",
    })

    assert settings.models == ["vendor/a", "vendor/b"]


def test_allowed_user_ids_become_numbers() -> None:
    """Comma-separated ids become a set of numbers, spaces around them ignored."""
    settings = telegram_settings(allowed_user_ids="111, 222")

    assert settings.allowed_user_ids == frozenset({111, 222})


def test_no_allowed_user_ids_means_nobody() -> None:
    """An empty list is valid: the bot then answers nobody."""
    settings = telegram_settings(allowed_user_ids="")

    assert settings.allowed_user_ids == frozenset()


def test_an_allowed_user_id_that_is_not_a_number_stops_the_start() -> None:
    """A typo in the list is caught at startup, not ignored."""
    with pytest.raises(ValidationError):
        telegram_settings(allowed_user_ids="111,abc")


def test_github_repository_must_be_owner_slash_name() -> None:
    """A full URL instead of owner/name is refused at startup."""
    with pytest.raises(ValidationError):
        GitHubSettings.model_validate({"GITHUB_TOKEN": "t", "GITHUB_ISSUES_REPO": "https://github.com/someone/tickets"})


def test_the_quote_recipient_must_be_a_user_id() -> None:
    """A username or a typo in QUOTE_RECIPIENT_USER_ID stops the start instead of sending quotes nowhere."""
    assert QuoteSettings.model_validate({"QUOTE_RECIPIENT_USER_ID": "111"}).recipient_user_id == 111
    with pytest.raises(ValidationError):
        QuoteSettings.model_validate({"QUOTE_RECIPIENT_USER_ID": "@fulano"})
