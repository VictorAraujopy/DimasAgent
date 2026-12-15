"""Tests for the quote tools, through the toolbox with arguments written as the LLM writes them."""

import json
from datetime import date
from pathlib import Path

import pytest

from dimasagent.llm.reply_schema import ToolCall
from dimasagent.quotes.quote_store import QuoteStore
from dimasagent.telegram.telegram_api import TelegramRequestError
from dimasagent.tools.quote_tools import ChangeQuoteTool, ReadQuoteTool, SendQuotePdfTool
from dimasagent.tools.tool_schema import Requester
from dimasagent.tools.toolbox import Toolbox
from fake_quotes import (
    CHAT_REQUEST_ID,
    CUSTOMER_CNPJ,
    CUSTOMER_EMAIL,
    OTHER_CHAT_ID,
    RECIPIENT_CHAT_ID,
    FakeSender,
    invented_chat_handoff,
    invented_handoff,
    invented_quote,
)

REQUESTER = Requester(user_id=RECIPIENT_CHAT_ID, name="Teste", chat_id=RECIPIENT_CHAT_ID, message_text="")
OTHER_REQUESTER = Requester(user_id=OTHER_CHAT_ID, name="Outro", chat_id=OTHER_CHAT_ID, message_text="")
REVISION_DATE = date(2026, 12, 20)


class ToolsAtHand:
    """The three quote tools on one store with one delivered quote, AG-1, and a recording sender."""

    def __init__(self, tmp_path: Path, sender: FakeSender | None = None) -> None:
        self.store = QuoteStore(tmp_path / "quotes.db")
        self.sender = sender or FakeSender()
        self.toolbox = Toolbox([
            ReadQuoteTool(self.store),
            ChangeQuoteTool(self.store, self.sender, today=lambda: REVISION_DATE),
            SendQuotePdfTool(self.store, self.sender),
        ])
        self.deliver("<pedido-1@construtora-exemplo.com.br>")

    def deliver(self, message_id: str, subject_words: str = "") -> None:
        """Store a quote for the recipient's chat and mark it delivered."""
        handoff = invented_handoff(message_id)
        if subject_words:
            handoff = handoff.model_copy(update={"email": handoff.email.model_copy(update={"subject": subject_words})})
        self.store.mark_delivered(self.store.add(handoff, RECIPIENT_CHAT_ID))

    def call(self, tool_name: str, arguments: dict, requester: Requester = REQUESTER) -> dict:
        """Call a tool the way the LLM does, and read back the JSON it gets."""
        tool_call = ToolCall(call_id="call-1", tool_name=tool_name, arguments_json=json.dumps(arguments))
        return json.loads(self.toolbox.run(tool_call, requester))


def test_read_quote_gives_numbered_lines_and_no_purchase_or_customer_data(tmp_path: Path) -> None:
    """The LLM gets prices to copy, not what the store would pay, nor the customer's address, e-mail or CNPJ."""
    result = ToolsAtHand(tmp_path).call("read_quote", {"number": 1})

    assert result["number"] == "AG-1"
    assert result["from"] == "someone at construtora-exemplo.com.br"
    assert result["lines"][0] == {
        "line": 1, "description": "DISJ DIN 2P 20A", "quantity": 10, "unit": "UN", "unit_price": "R$ 18,90",
        "line_total": "R$ 189,00", "priced_from": "store catalog", "customer_asked_for": "disjuntor bipolar 20A", "code": "DZ20",
    }
    assert result["lines"][1]["priced_from"] == "online listing plus the store's markup"
    assert result["unpriced_items"] == [{"number": 1, "description": "mola de tração", "quantity": 2, "unit": "UN"}]
    result_text = json.dumps(result, ensure_ascii=False)
    for hidden_text in ["Loja Online Exemplo", "18,37", "exemplo.com/disco", "1.837", CUSTOMER_EMAIL, CUSTOMER_CNPJ, "Rua do Cliente"]:
        assert hidden_text not in result_text


def test_another_chat_cannot_read_the_quote(tmp_path: Path) -> None:
    """Quotes are seen only in the chat they were delivered to."""
    tools = ToolsAtHand(tmp_path)

    assert "no quote AG-1 delivered to this chat" in tools.call("read_quote", {"number": 1}, OTHER_REQUESTER)["error"]
    assert "error" in tools.call("read_quote", {}, OTHER_REQUESTER)


def test_read_quote_by_words_lists_several_and_reads_one(tmp_path: Path) -> None:
    """Words of the subject, sender or items narrow the quotes; with no words, the newest is read."""
    tools = ToolsAtHand(tmp_path)
    tools.deliver("<pedido-2@outra-empresa.com.br>", subject_words="Pedido reforma galpão")

    several = tools.call("read_quote", {"words": "disjuntor"})
    one = tools.call("read_quote", {"words": "galpao"})
    newest = tools.call("read_quote", {})

    assert [summary["number"] for summary in several["quotes"]] == ["AG-2", "AG-1"]
    assert one["number"] == "AG-2" and "lines" in one
    assert newest["number"] == "AG-2"


def test_change_quote_saves_a_revision_and_sends_its_pdf_and_the_list(tmp_path: Path) -> None:
    """The person gets the revised PDF and the code's list; the LLM gets only the new total."""
    tools = ToolsAtHand(tmp_path)
    changes = [{"kind": "set_price", "line_number": 2, "unit_price": 2.0}, {"kind": "remove_line", "line_number": 1}]

    result = tools.call("change_quote", {"number": 1, "changes": changes})

    assert (result["saved_as"], result["items_total"]) == ("AG-1 rev. 2", "R$ 60,00")
    revised = tools.store.delivered_quote(RECIPIENT_CHAT_ID, 1)
    assert (revised.revision, revised.quote.issued_on) == (2, REVISION_DATE)
    pdf_entry, text_entry = tools.sender.sent
    assert pdf_entry == ("pdf", RECIPIENT_CHAT_ID, "AG-1 rev. 2 | Orçamento AG-1 rev. 2 · 1 item · R$ 60,00")
    assert text_entry == (
        "text",
        RECIPIENT_CHAT_ID,
        "Mudanças no AG-1 rev. 2:\n"
        "- linha 2 (disco de corte 4.1/2): preço un. R$ 2,39 → R$ 2,00\n"
        "- linha 1 (DISJ DIN 2P 20A): tirada do orçamento\n"
        "Total: R$ 260,70 → R$ 60,00",
    )


def test_a_change_that_cannot_apply_changes_and_sends_nothing(tmp_path: Path) -> None:
    """The LLM learns why, and the quote stays as it was."""
    tools = ToolsAtHand(tmp_path)

    result = tools.call("change_quote", {"number": 1, "changes": [{"kind": "remove_line", "line_number": 9}]})

    assert result["error"].startswith("nothing was changed: there is no line 9")
    assert tools.store.delivered_quote(RECIPIENT_CHAT_ID, 1).revision == 1
    assert tools.sender.sent == []


def test_when_sending_fails_the_change_is_kept_and_the_llm_is_told(tmp_path: Path) -> None:
    """The revision is saved: the person can ask for its PDF again."""
    tools = ToolsAtHand(tmp_path, FakeSender(pdf_failures=[TelegramRequestError("Telegram unreachable")]))

    result = tools.call("change_quote", {"number": 1, "changes": [{"kind": "remove_line", "line_number": 1}]})

    assert "saved as AG-1 rev. 2, but sending the PDF failed" in result["error"]
    assert tools.store.delivered_quote(RECIPIENT_CHAT_ID, 1).revision == 2


def test_send_quote_pdf_sends_the_revision_asked_for(tmp_path: Path) -> None:
    """An older revision stays available after a change."""
    tools = ToolsAtHand(tmp_path)
    tools.call("change_quote", {"number": 1, "changes": [{"kind": "remove_line", "line_number": 1}]})
    tools.sender.sent.clear()

    result = tools.call("send_quote_pdf", {"number": 1, "revision": 1})

    assert result["sent"] == "AG-1"
    assert tools.sender.sent == [("pdf", RECIPIENT_CHAT_ID, "AG-1 | Orçamento AG-1 · 2 itens · R$ 260,70")]


@pytest.mark.parametrize("changes", [[], [{"kind": "remove_line", "line_number": 1}] * 21])
def test_a_change_call_takes_one_to_twenty_changes(tmp_path: Path, changes: list[dict]) -> None:
    """More than 20 would be too long a list for the person to check."""
    result = ToolsAtHand(tmp_path).call("change_quote", {"number": 1, "changes": changes})

    assert result["error"].startswith("invalid arguments: changes")


def test_the_store_keeps_the_quote_the_tools_read(tmp_path: Path) -> None:
    """The quote read back is the one handed over: nothing lost on the way through SQLite."""
    tools = ToolsAtHand(tmp_path)

    assert tools.store.delivered_quote(RECIPIENT_CHAT_ID, 1).quote == invented_quote()


def test_read_quote_of_a_chat_quote_says_it_was_asked_here_and_finds_it_by_its_items(tmp_path: Path) -> None:
    """A quote with no e-mail has no sender nor subject: the LLM reads that it came from this chat."""
    tools = ToolsAtHand(tmp_path)
    tools.store.add_chat_request(CHAT_REQUEST_ID, RECIPIENT_CHAT_ID)
    tools.store.mark_delivered(tools.store.add(invented_chat_handoff(), RECIPIENT_CHAT_ID))

    result = tools.call("read_quote", {"number": 2})

    assert result["from"] == "this chat, through build_quote"
    assert "subject" not in result
    assert tools.call("read_quote", {"words": "disco"})["total_found"] == 2
