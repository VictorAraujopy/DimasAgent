"""Put Dimas together: settings, product catalog, memory, tools, person prompts, the agent and the bot."""

import logging
from datetime import timedelta
from pathlib import Path

from dimasagent.agent.chat_agent import ChatAgent
from dimasagent.agent.memory import MEMORY_FILE, ConversationMemory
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
from dimasagent.tools.history_tool import SearchHistoryTool
from dimasagent.tools.product_change_tools import CreateProductsTool, DeleteProductsTool, UpdateProductsTool
from dimasagent.tools.product_tools import ListInactiveProductsTool, ListStockTool, ProductDetailsTool, SearchProductsTool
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
    agent = build_agent(llm_settings, bling_settings, github_settings, telegram_settings, catalog, MEMORY_FILE)
    message_limiter = RateLimiter(MESSAGES_PER_PERSON_PER_MINUTE, timedelta(minutes=1))
    return TelegramBot(telegram_settings, agent, catalog, message_limiter)


def build_agent(
    llm_settings: LlmSettings,
    bling_settings: BlingSettings,
    github_settings: GitHubSettings | None,
    telegram_settings: TelegramSettings | None,
    catalog: ProductCatalog,
    memory_file: Path,
) -> ChatAgent:
    """Build the agent: each chat's memory in this file, the tools it may call, the prompt for each person, and the LLM."""
    memory = ConversationMemory(memory_file, llm_settings.memory_token_limit)
    toolbox = Toolbox(build_tools(bling_settings, github_settings, telegram_settings, catalog, memory))
    prompts_by_user_id = load_person_prompts()
    return ChatAgent(llm_settings, toolbox, memory, prompts_by_user_id)


def build_tools(
    bling_settings: BlingSettings,
    github_settings: GitHubSettings | None,
    telegram_settings: TelegramSettings | None,
    catalog: ProductCatalog,
    memory: ConversationMemory,
) -> list[Tool]:
    """Return the tools that read and write products, the history search, and tickets when GitHub is set."""
    tools: list[Tool] = [
        SearchProductsTool(catalog, bling_settings),
        ListStockTool(catalog),
        ListInactiveProductsTool(bling_settings),
        ProductDetailsTool(bling_settings),
        CreateProductsTool(bling_settings, catalog, memory),
        UpdateProductsTool(bling_settings, catalog, memory),
        DeleteProductsTool(bling_settings, catalog, memory, telegram_settings),
        SearchHistoryTool(memory),
    ]
    if github_settings is None:
        LOGGER.warning("GITHUB_TOKEN is not set: Dimas runs without the ticket tool")
        return tools
    ticket_limiter = RateLimiter(TICKETS_PER_PERSON_PER_DAY, timedelta(days=1))
    return [*tools, OpenTicketTool(github_settings, ticket_limiter)]
