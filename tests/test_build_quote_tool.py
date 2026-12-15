"""Tests for build_quote: the request is recorded for the chat and written for BudgetAgent, in the test's own folders."""

import json
import stat
from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from dimasagent.agent.memory import current_utc_time
from dimasagent.quotes.quote_store import QuoteStore
from dimasagent.tools.build_quote_tool import MAX_ITEMS_PER_REQUEST, BuildQuoteArguments, BuildQuoteTool
from dimasagent.tools.tool_schema import Requester, ToolError

REQUESTER = Requester(user_id=111, name="Teste", chat_id=111, message_text="monta um orçamento de 10 lâmpadas e 5 disjuntores")
ITEMS = [
    {"description": "lâmpada tubular led 120cm 6500K", "quantity": 10, "unit": "un"},
    {"description": "disjuntor bipolar 20A", "quantity": 5, "notes": "não aceita similar"},
]


def tool_in(tmp_path: Path, request_folder_exists: bool = True) -> tuple[BuildQuoteTool, QuoteStore, Path]:
    """The tool on a fresh store, with BudgetAgent's request folder in the test's folder."""
    request_folder = tmp_path / "chat_requests"
    if request_folder_exists:
        request_folder.mkdir(mode=0o700)
    store = QuoteStore(tmp_path / "quotes.db")
    return BuildQuoteTool(store, request_folder), store, request_folder


def test_the_items_go_to_budgetagent_and_the_request_is_recorded_for_this_chat(tmp_path: Path) -> None:
    tool, store, request_folder = tool_in(tmp_path)

    result = tool.run(BuildQuoteArguments.model_validate({"items": ITEMS}), REQUESTER)

    [request_path] = list(request_folder.iterdir())
    written = json.loads(request_path.read_text())
    assert request_path.name == f"request-{written['request_id']}.json"
    assert stat.S_IMODE(request_path.stat().st_mode) == 0o600
    assert (written["schema_version"], written["kind"]) == (1, "chat_request")
    assert written["items"] == [
        {"description": "lâmpada tubular led 120cm 6500K", "quantity": 10, "unit": "UN", "notes": None},
        {"description": "disjuntor bipolar 20A", "quantity": 5, "unit": "UN", "notes": "não aceita similar"},
    ]
    assert store.chat_request(written["request_id"]).chat_id == REQUESTER.chat_id
    assert result["items_sent"] == 2


def test_when_budgetagent_cannot_be_reached_the_llm_is_told_and_no_notice_comes_later(tmp_path: Path) -> None:
    tool, store, request_folder = tool_in(tmp_path, request_folder_exists=False)

    with pytest.raises(ToolError, match="could not be reached"):
        tool.run(BuildQuoteArguments.model_validate({"items": ITEMS}), REQUESTER)

    assert not request_folder.exists()
    store.clock = lambda: current_utc_time() + timedelta(days=1)
    assert store.overdue_chat_requests(timedelta(minutes=15)) == []


@pytest.mark.parametrize("item_count", [0, MAX_ITEMS_PER_REQUEST + 1])
def test_a_request_takes_one_to_the_most_items(item_count: int) -> None:
    item = {"description": "disjuntor 20A", "quantity": 1}

    with pytest.raises(ValidationError):
        BuildQuoteArguments.model_validate({"items": [item] * item_count})
