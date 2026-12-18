"""Put Dimas together: settings, product catalog, memory, quotes, tools, person prompts, the agent and the bot."""

import logging
from datetime import timedelta
from typing import NamedTuple

from dimasagent.agent.chat_agent import ChatAgent
from dimasagent.agent.memory import MEMORY_FILE, ConversationMemory
from dimasagent.agent.person_prompts import load_person_prompts
from dimasagent.bling.product_catalog import ProductCatalog
from dimasagent.bot.rate_limiter import RateLimiter
from dimasagent.bot.telegram_bot import TelegramBot
from dimasagent.quotes.quote_delivery import QuoteDelivery
from dimasagent.quotes.quote_sender import QuoteSender
from dimasagent.quotes.quote_store import QUOTES_FILE, QuoteStore
from dimasagent.quotes.store_profile import load_store_profile
from dimasagent.settings import (
    MESSAGES_PER_PERSON_PER_MINUTE,
    TICKETS_PER_PERSON_PER_DAY,
    BlingSettings,
    GitHubSettings,
    LlmSettings,
    QuoteSettings,
    TelegramSettings,
    load_github_settings_if_set,
    load_quote_settings_if_set,
    load_settings,
)
from dimasagent.tools.build_quote_tool import BuildQuoteTool
from dimasagent.tools.history_tool import SearchHistoryTool
from dimasagent.tools.product_change_tools import CreateProductsTool, DeleteProductsTool, UpdateProductsTool
from dimasagent.tools.product_tools import ListInactiveProductsTool, ListStockTool, ProductDetailsTool, SearchProductsTool
from dimasagent.tools.quote_tools import ChangeQuoteTool, ReadQuoteTool, SendQuotePdfTool, SetQuoteMarginTool
from dimasagent.tools.ticket_tool import OpenTicketTool
from dimasagent.tools.tool_schema import Tool
from dimasagent.tools.toolbox import Toolbox

LOGGER = logging.getLogger(__name__)


class QuoteRecipientNotAllowedError(ValueError):
    """QUOTE_RECIPIENT_USER_ID is not one of TELEGRAM_ALLOWED_USER_IDS."""


class QuoteParts(NamedTuple):
    """What quotes add to Dimas: the delivery the bot runs between polls, and the tools the LLM may call."""

    delivery: QuoteDelivery | None
    tools: list[Tool]


def build_bot() -> TelegramBot:
    """Load every setting and build the bot with the agent, the catalog and, when a recipient is set, the quote delivery."""
    llm_settings = load_settings(LlmSettings)
    bling_settings = load_settings(BlingSettings)
    telegram_settings = load_settings(TelegramSettings)
    github_settings = load_github_settings_if_set()
    catalog = ProductCatalog(bling_settings)
    memory = ConversationMemory(MEMORY_FILE, llm_settings.memory_token_limit)
    quote_parts = build_quote_parts(load_quote_settings_if_set(), telegram_settings, memory)
    agent = build_agent(llm_settings, bling_settings, github_settings, telegram_settings, catalog, memory, quote_parts.tools)
    message_limiter = RateLimiter(MESSAGES_PER_PERSON_PER_MINUTE, timedelta(minutes=1))
    return TelegramBot(telegram_settings, agent, catalog, message_limiter, quote_parts.delivery)


def build_quote_parts(
    quote_settings: QuoteSettings | None, telegram_settings: TelegramSettings, memory: ConversationMemory
) -> QuoteParts:
    """Build the quote delivery and tools for the recipient in QUOTE_RECIPIENT_USER_ID, or nothing when it is not set."""
    if quote_settings is None:
        LOGGER.warning("QUOTE_RECIPIENT_USER_ID is not set: Dimas runs without quotes")
        return QuoteParts(delivery=None, tools=[])
    if quote_settings.recipient_user_id not in telegram_settings.allowed_user_ids:
        raise QuoteRecipientNotAllowedError("QUOTE_RECIPIENT_USER_ID must be one of TELEGRAM_ALLOWED_USER_IDS")
    quote_store = QuoteStore(QUOTES_FILE)
    # Loaded at startup: a missing store header stops Dimas now, not when the first quote arrives.
    quote_sender = QuoteSender(telegram_settings, load_store_profile())
    # In a private chat with the bot, the chat id is the person's user id.
    delivery = QuoteDelivery(quote_store, quote_sender, memory, recipient_chat_id=quote_settings.recipient_user_id)
    tools: list[Tool] = [
        ReadQuoteTool(quote_store),
        ChangeQuoteTool(quote_store, quote_sender),
        SendQuotePdfTool(quote_store, quote_sender),
        SetQuoteMarginTool(quote_store, quote_sender),
    ]
    if quote_settings.request_folder is None:
        LOGGER.warning("QUOTE_REQUEST_DIR is not set: build_quote stays off")
    else:
        tools.append(BuildQuoteTool(quote_store, quote_settings.request_folder))
    return QuoteParts(delivery=delivery, tools=tools)


def build_agent(
    llm_settings: LlmSettings,
    bling_settings: BlingSettings,
    github_settings: GitHubSettings | None,
    telegram_settings: TelegramSettings | None,
    catalog: ProductCatalog,
    memory: ConversationMemory,
    quote_tools: list[Tool],
) -> ChatAgent:
    """Build the agent: each chat's memory, the tools it may call, the prompt for each person, and the LLM."""
    toolbox = Toolbox(build_tools(bling_settings, github_settings, telegram_settings, catalog, memory, quote_tools))
    prompts_by_user_id = load_person_prompts()
    return ChatAgent(llm_settings, toolbox, memory, prompts_by_user_id)


def build_tools(
    bling_settings: BlingSettings,
    github_settings: GitHubSettings | None,
    telegram_settings: TelegramSettings | None,
    catalog: ProductCatalog,
    memory: ConversationMemory,
    quote_tools: list[Tool],
) -> list[Tool]:
    """Return the tools that read and write products, the history search, the quote tools, and tickets when GitHub is set."""
    tools: list[Tool] = [
        SearchProductsTool(catalog, bling_settings),
        ListStockTool(catalog),
        ListInactiveProductsTool(bling_settings),
        ProductDetailsTool(bling_settings),
        CreateProductsTool(bling_settings, catalog, memory),
        UpdateProductsTool(bling_settings, catalog, memory),
        DeleteProductsTool(bling_settings, catalog, memory, telegram_settings),
        SearchHistoryTool(memory),
        *quote_tools,
    ]
    if github_settings is None:
        LOGGER.warning("GITHUB_TOKEN is not set: Dimas runs without the ticket tool")
        return tools
    ticket_limiter = RateLimiter(TICKETS_PER_PERSON_PER_DAY, timedelta(days=1))
    return [*tools, OpenTicketTool(github_settings, ticket_limiter)]
