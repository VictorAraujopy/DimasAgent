"""Settings with invented credentials, one builder per service, for the tests."""

from dimasagent.settings import BlingSettings, GitHubSettings, LlmSettings, TelegramSettings

FIRST_MODEL = "vendor/first-model"
SECOND_MODEL = "vendor/second-model"
FAKE_BOT_TOKEN = "123456:test-bot-token"


def llm_settings(memory_token_limit: int = 32000) -> LlmSettings:
    """LLM settings with two invented models, tried in order."""
    return LlmSettings.model_validate({
        "OPENROUTER_API_KEY": "test-key",
        "CHAT_LLM_MODELS": f"{FIRST_MODEL},{SECOND_MODEL}",
        "MEMORY_TOKEN_LIMIT": str(memory_token_limit),
    })


def bling_settings() -> BlingSettings:
    """Bling settings with invented app credentials."""
    return BlingSettings.model_validate({"BLING_CLIENT_ID": "test-client-id", "BLING_CLIENT_SECRET": "test-client-secret"})


def telegram_settings(allowed_user_ids: str = "111") -> TelegramSettings:
    """Telegram settings with an invented token and the given allowed users."""
    return TelegramSettings.model_validate({
        "TELEGRAM_BOT_TOKEN": FAKE_BOT_TOKEN,
        "TELEGRAM_ALLOWED_USER_IDS": allowed_user_ids,
    })


def github_settings() -> GitHubSettings:
    """GitHub settings with an invented token and repository."""
    return GitHubSettings.model_validate({"GITHUB_TOKEN": "test-github-token", "GITHUB_ISSUES_REPO": "someone/tickets"})
