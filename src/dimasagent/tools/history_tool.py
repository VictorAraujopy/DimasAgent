"""Tool that searches what was said in this chat's earlier conversations.

Only the chat of the person asking is searched: nobody reads someone else's
conversations. What comes back is what was said then: prices and stock in it
are old, and the LLM is told to read them again with the product tools.
"""

from pydantic import BaseModel, Field

from dimasagent.agent.memory import ConversationMemory, FoundTurn
from dimasagent.tools.tool_schema import Requester, Tool

# The newest matches are usually the ones meant; more words narrow the search.
HISTORY_RESULTS_PER_SEARCH = 5
# A message can carry a PDF's whole text: five of them must not fill the conversation.
MAX_HISTORY_TEXT_CHARACTERS = 1500
SAID_AT_FORMAT = "%d/%m/%Y %H:%M"


class SearchHistoryArguments(BaseModel):
    """What the LLM sends to search_history."""

    words: str = Field(
        min_length=1,
        max_length=100,
        description="Words said in the earlier conversation, e.g. 'orçamento obra' or 'cabo 10mm'.",
    )


class SearchHistoryTool(Tool):
    """Find what this person and Dimas said in the chat's earlier conversations."""

    name = "search_history"
    description = (
        "Search what this person and you said in earlier conversations of this chat, by words of the person's "
        "message or of your answer; every word must start a word of the text, accents and case do not matter. "
        f"Returns when it was said, the message and your answer, the newest {HISTORY_RESULTS_PER_SEARCH} first. "
        "Prices and stock in it are old: read them again with the product tools."
    )
    arguments_shape = SearchHistoryArguments

    def __init__(self, memory: ConversationMemory) -> None:
        """Search in this memory."""
        self.memory = memory

    def run(self, arguments: SearchHistoryArguments, requester: Requester) -> dict:
        """Find the chat's turns with the words and return the newest ones."""
        found_turns = self.memory.search(requester.chat_id, arguments.words)
        result = {
            "total_found": len(found_turns),
            "turns": [turn_for_llm(found_turn) for found_turn in found_turns[:HISTORY_RESULTS_PER_SEARCH]],
        }
        if len(found_turns) > HISTORY_RESULTS_PER_SEARCH:
            result["note"] = "Only the newest are above: search again with more words to find an older one."
        return result


def turn_for_llm(found_turn: FoundTurn) -> dict:
    """Write one found turn the way the LLM reads it, in the local time and with long texts cut."""
    return {
        "said_at": found_turn.created_at.astimezone().strftime(SAID_AT_FORMAT),
        "person_said": cut(found_turn.person_message),
        "you_answered": cut(found_turn.answer),
    }


def cut(text: str) -> str:
    """Cut a text at MAX_HISTORY_TEXT_CHARACTERS, marking the cut."""
    if len(text) <= MAX_HISTORY_TEXT_CHARACTERS:
        return text
    return text[:MAX_HISTORY_TEXT_CHARACTERS] + "…"
