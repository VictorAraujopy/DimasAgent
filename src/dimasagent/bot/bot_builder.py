"""Put Dimas together: settings, product catalog, tools, memory, person prompts, the agent and the bot."""

import logging
from datetime import timedelta

from dimasagent.agent.chat_agent import ChatAgent
from dimasagent.agent.memory import ConversationMemory
from dimasagent.agent.person_prompts import load_person_prompts
from dimasagent.bling.product_catalog import ProductCatalog
from dimasagent.bot.rate_limiter import RateLimiter
from dimasagent.bot.telegram_bot import TelegramBot
from dimasagent.settings import (
    MESSAGES_PER_PERSON_PER_MINUTE,
    TICKETS_PER_PERSON_PER_DAY,
    BlingSettings,
    GitHubSettings,
    LlmSettings,
    TelegramSettings,
    load_github_settings_if_set,
    load_settings,
)
from dimasagent.tools.product_tools import ListStockTool, ProductDetailsTool, SearchProductsTool
from dimasagent.tools.ticket_tool import OpenTicketTool
from dimasagent.tools.tool_schema import Tool
from dimasagent.tools.toolbox import Toolbox

LOGGER = logging.getLogger(__name__)


def build_bot() -> TelegramBot:
    """Load every setting and build the bot with the agent and the catalog it uses."""
    llm_settings = load_settings(LlmSettings)
    bling_settings = load_settings(BlingSettings)
    telegram_settings = load_settings(TelegramSettings)
    github_settings = load_github_settings_if_set()
    catalog = ProductCatalog(bling_settings)
    agent = build_agent(llm_settings, bling_settings, github_settings, catalog)
    message_limiter = RateLimiter(MESSAGES_PER_PERSON_PER_MINUTE, timedelta(minutes=1))
    return TelegramBot(telegram_settings, agent, catalog, message_limiter)


def build_agent(
    llm_settings: LlmSettings, bling_settings: BlingSettings, github_settings: GitHubSettings | None, catalog: ProductCatalog
) -> ChatAgent:
    """Build the agent: the tools it may call, each chat's memory, the prompt for each person, and the LLM."""
    toolbox = Toolbox(build_tools(bling_settings, github_settings, catalog))
    memory = ConversationMemory(llm_settings.memory_token_limit)
    prompts_by_user_id = load_person_prompts()
    return ChatAgent(llm_settings, toolbox, memory, prompts_by_user_id)


def build_tools(bling_settings: BlingSettings, github_settings: GitHubSettings | None, catalog: ProductCatalog) -> list[Tool]:
    """Return the product tools, plus the ticket tool when GitHub is configured."""
    product_tools: list[Tool] = [
        SearchProductsTool(catalog, bling_settings),
        ListStockTool(catalog),
        ProductDetailsTool(bling_settings),
    ]
    if github_settings is None:
        LOGGER.warning("GITHUB_TOKEN is not set: Dimas runs without the ticket tool")
        return product_tools
    ticket_limiter = RateLimiter(TICKETS_PER_PERSON_PER_DAY, timedelta(days=1))
    return [*product_tools, OpenTicketTool(github_settings, ticket_limiter)]
