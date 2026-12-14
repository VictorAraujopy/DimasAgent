"""Talk to Dimas in the terminal, with the real Bling and the real LLM, without Telegram.

Same agent as the bot, built by the same function. The log shows each tool the
LLM calls and what each request cost. Tickets open for real when GITHUB_TOKEN
is set, and products are created, changed and deleted in the real Bling, always
after the same "sim" as on Telegram; a deletion sends no spreadsheet here.
Usage, from the project root: uv run python scripts/chat_in_terminal.py
"""

import logging
from pathlib import Path

from dimasagent.agent.chat_agent import ChatAgent
from dimasagent.agent.memory import ConversationMemory
from dimasagent.bling.product_catalog import ProductCatalog
from dimasagent.bot.bot_builder import build_agent
from dimasagent.settings import BlingSettings, LlmSettings, load_github_settings_if_set, load_settings
from dimasagent.tools.tool_schema import Requester

# The terminal is one chat with one person.
TERMINAL_CHAT_ID = 0
TERMINAL_USER_ID = 0
NEW_CONVERSATION_COMMAND = "/novo"
# Its own file: terminal tests stay out of the team's history, and never share a file with the running bot.
TERMINAL_MEMORY_FILE = Path("data/memory/terminal.db")


def main() -> None:
    """Build the agent, read the catalog, then answer what is typed until Ctrl+D."""
    logging.basicConfig(level=logging.WARNING, format="    log: %(message)s")
    logging.getLogger("dimasagent").setLevel(logging.INFO)
    llm_settings = load_settings(LlmSettings)
    bling_settings = load_settings(BlingSettings)
    catalog = ProductCatalog(bling_settings)
    memory = ConversationMemory(TERMINAL_MEMORY_FILE, llm_settings.memory_token_limit)
    # No Telegram settings and no quote tools: the terminal has no chat to send a spreadsheet or a PDF to.
    agent = build_agent(llm_settings, bling_settings, load_github_settings_if_set(), None, catalog, memory, quote_tools=[])
    print("Lendo o catálogo do Bling (uns 30 s)...")
    catalog.refresh_if_old()
    print(f"Pronto: {len(catalog.products)} produtos. Escreva (Ctrl+D sai, {NEW_CONVERSATION_COMMAND} começa outra conversa).")
    chat_until_end_of_input(agent, catalog)


def chat_until_end_of_input(agent: ChatAgent, catalog: ProductCatalog) -> None:
    """Read a line, print Dimas's answer, and repeat until the input ends; the catalog is read again when old, like the bot does."""
    while True:
        try:
            text = input("\nvocê: ").strip()
        except EOFError:
            return
        catalog.refresh_if_old()
        if text == NEW_CONVERSATION_COMMAND:
            agent.start_new_conversation(TERMINAL_CHAT_ID)
            print("(conversa nova)")
        elif text:
            requester = Requester(user_id=TERMINAL_USER_ID, name="terminal", chat_id=TERMINAL_CHAT_ID, message_text=text)
            print(f"dimas: {agent.answer(TERMINAL_CHAT_ID, requester, text)}")


if __name__ == "__main__":
    main()
