"""Every setting of the agent: the environment (one class per outside service) and the fixed limits.

Locally the values come from the .env file; in Docker, from the compose file.
Each part of the agent gets only the settings of the service it talks to, so
the Bling code never holds the OpenRouter key. A missing or invalid value
stops the agent at startup with the variable's name.
"""

import os
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

DOTENV_PATH = ".env"
# "owner/name", as in github.com/owner/name
GITHUB_REPOSITORY_PATTERN = r"^[A-Za-z0-9-]+/[A-Za-z0-9._-]+$"

# Fixed limits, not in .env: each message costs LLM calls, so they protect the OpenRouter key from a loop or abuse.
# A person typing fast sends a few messages per minute; a stuck client, many more.
MESSAGES_PER_PERSON_PER_MINUTE = 10
# A question rarely needs more than a search, a second search and a detail before the answer.
MAX_LLM_ROUNDS_PER_MESSAGE = 6
TICKETS_PER_PERSON_PER_DAY = 5
# Files a person sends; Telegram lets a bot download up to 20 MB. A photo arrives shrunk by Telegram (well
# under 1 MB); an image sent as a file can be far bigger, and it travels to the LLM a third bigger, as base64.
MAX_IMAGE_MEGABYTES = 5
# A quote or an invoice has a few hundred KB; a bigger PDF is mostly pictures, with little text to read.
MAX_PDF_MEGABYTES = 10


class LlmSettings(BaseModel):
    """How to reach the LLM, which models to try, and how much conversation it gets."""

    # The environment holds many unrelated variables (PATH, HOME...): ignore them.
    model_config = ConfigDict(extra="ignore", frozen=True)

    api_key: SecretStr = Field(alias="OPENROUTER_API_KEY", min_length=1)
    models: list[str] = Field(alias="CHAT_LLM_MODELS", min_length=1)
    memory_token_limit: int = Field(alias="MEMORY_TOKEN_LIMIT", gt=0)

    @field_validator("models", mode="before")
    @classmethod
    def split_model_list(cls, comma_separated_models: str) -> list[str]:
        """Turn "model-a,model-b" into ["model-a", "model-b"], skipping blanks."""
        return split_comma_separated(comma_separated_models)


class BlingSettings(BaseModel):
    """The credentials of Dimas's own Bling app."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    client_id: str = Field(alias="BLING_CLIENT_ID", min_length=1)
    client_secret: SecretStr = Field(alias="BLING_CLIENT_SECRET", min_length=1)


class TelegramSettings(BaseModel):
    """The bot token and the people allowed to talk to the bot."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    bot_token: SecretStr = Field(alias="TELEGRAM_BOT_TOKEN", min_length=1)
    # Empty is allowed: the bot then answers nobody and logs who tried, to fill this list.
    allowed_user_ids: frozenset[int] = Field(alias="TELEGRAM_ALLOWED_USER_IDS")

    @field_validator("allowed_user_ids", mode="before")
    @classmethod
    def split_user_ids(cls, comma_separated_ids: str) -> list[str]:
        """Turn "111,222" into ["111", "222"]; Pydantic then checks that each one is a number."""
        return split_comma_separated(comma_separated_ids)


class GitHubSettings(BaseModel):
    """The token and the repository where tickets become issues."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    token: SecretStr = Field(alias="GITHUB_TOKEN", min_length=1)
    issues_repository: str = Field(alias="GITHUB_ISSUES_REPO", pattern=GITHUB_REPOSITORY_PATTERN)


class QuoteSettings(BaseModel):
    """Who gets the quotes BudgetAgent builds from e-mails, and where quote requests typed in the chat go."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    # One person, in their private chat with the bot.
    recipient_user_id: int = Field(alias="QUOTE_RECIPIENT_USER_ID")
    # BudgetAgent's folder for the quote requests typed in the chat (build_quote); without it, that tool stays off.
    request_folder: Path | None = Field(default=None, alias="QUOTE_REQUEST_DIR")


def split_comma_separated(comma_separated_values: str) -> list[str]:
    """Split "a, b,,c" into ["a", "b", "c"]."""
    values = [value.strip() for value in comma_separated_values.split(",")]
    return [value for value in values if value]


def load_settings[SettingsClass: BaseModel](settings_class: type[SettingsClass]) -> SettingsClass:
    """Load the .env file when there is one, then validate the environment into the given settings class."""
    load_dotenv(DOTENV_PATH)
    return settings_class.model_validate(dict(os.environ))


def load_github_settings_if_set() -> GitHubSettings | None:
    """Return the GitHub settings, or None when no GitHub token was set and tickets stay off."""
    load_dotenv(DOTENV_PATH)
    if not os.environ.get("GITHUB_TOKEN"):
        return None
    return load_settings(GitHubSettings)


def load_quote_settings_if_set() -> QuoteSettings | None:
    """Return the quote settings, or None when no recipient was set and quotes stay off."""
    load_dotenv(DOTENV_PATH)
    if not os.environ.get("QUOTE_RECIPIENT_USER_ID"):
        return None
    return load_settings(QuoteSettings)
