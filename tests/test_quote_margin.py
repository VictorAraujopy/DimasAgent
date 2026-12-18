"""Tests for set_quote_margin and the margin read_quote shows, through the toolbox with arguments written as the LLM writes them."""

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from dimasagent.llm.reply_schema import ToolCall
from dimasagent.quotes.quote_changes import QuoteMarginError, apply_margin
from dimasagent.quotes import quote_sender
from dimasagent.quotes.quote_schema import PriceSource, Quote, QuoteLine, to_cents
from dimasagent.quotes.quote_sender import QuoteSender
from dimasagent.quotes.quote_store import QuoteStore, StoredQuote
from dimasagent.quotes.store_profile import StoreProfile
from dimasagent.settings import TelegramSettings
from dimasagent.telegram.telegram_api import TelegramRequestError
from dimasagent.tools.quote_tools import ChangeQuoteTool, ReadQuoteTool, SendQuotePdfTool, SetQuoteMarginTool
from dimasagent.tools.tool_schema import Requester
from dimasagent.tools.toolbox import Toolbox
from fake_settings import telegram_settings
from fake_quotes import (
    OTHER_CHAT_ID,
    RECIPIENT_CHAT_ID,
    STORE,
    FakeSender,
    bling_line,
    invented_handoff,
    invented_quote,
    online_line,
)

REQUESTER = Requester(user_id=RECIPIENT_CHAT_ID, name="Teste", chat_id=RECIPIENT_CHAT_ID, message_text="")
OTHER_REQUESTER = Requester(user_id=OTHER_CHAT_ID, name="Outro", chat_id=OTHER_CHAT_ID, message_text="")
REVISION_DATE = date(2026, 12, 20)
# What the store would pay for one disc, as the fake listing has it: never for the LLM.
DISC_UNIT_COST_TEXTS = ["1.837", "1,837"]


def manual_line_from_online() -> QuoteLine:
    """The disc line after the owner set its price by hand to R$ 2,00: it keeps the listing it came from."""
    return online_line().model_copy(update={"unit_price": Decimal("2.00"), "price_source": PriceSource.MANUAL})


class MarginToolsAtHand:
    """The quote tools, set_quote_margin included, on one store with one delivered quote, AG-1, and a recording sender."""

    def __init__(self, tmp_path: Path, lines: list[QuoteLine] | None = None, sender: FakeSender | None = None) -> None:
        """Store and deliver AG-1 with these lines, by default a breaker from Bling and discs found online."""
        self.store = QuoteStore(tmp_path / "quotes.db")
        self.sender = sender or FakeSender()
        self.toolbox = Toolbox([
            ReadQuoteTool(self.store),
            ChangeQuoteTool(self.store, self.sender, today=lambda: REVISION_DATE),
            SendQuotePdfTool(self.store, self.sender),
            SetQuoteMarginTool(self.store, self.sender, today=lambda: REVISION_DATE),
        ])
        self.store.mark_delivered(self.store.add(invented_handoff(quote=None if lines is None else invented_quote_with(lines)), RECIPIENT_CHAT_ID))

    def call(self, tool_name: str, arguments: dict, requester: Requester = REQUESTER) -> dict:
        """Call a tool the way the LLM does, and read back the JSON it gets."""
        tool_call = ToolCall(call_id="call-1", tool_name=tool_name, arguments_json=json.dumps(arguments))
        return json.loads(self.toolbox.run(tool_call, requester))

    def current_quote(self) -> StoredQuote:
        """Return the latest revision of AG-1 as stored."""
        return self.store.delivered_quote(RECIPIENT_CHAT_ID, 1)


def invented_quote_with(lines: list[QuoteLine]) -> Quote:
    """Return the invented quote with these lines."""
    return invented_quote(lines=lines)


def unit_prices(tools: MarginToolsAtHand) -> list[Decimal]:
    """Return the unit price of each line of AG-1's latest revision."""
    return [line.unit_price for line in tools.current_quote().quote.lines]


def test_read_quote_shows_the_margin_and_never_the_cost(tmp_path: Path) -> None:
    """The LLM can tell the margin of a quote, but still not what the store would pay."""
    tools = MarginToolsAtHand(tmp_path)

    read = tools.call("read_quote", {"number": 1})

    assert read["markup_percent"] == 30
    read_text = json.dumps(read, ensure_ascii=False)
    for cost_text in DISC_UNIT_COST_TEXTS:
        assert cost_text not in read_text
    assert "unit_cost" not in read_text


@pytest.mark.parametrize(
    ("margins", "expected_disc_prices"),
    [
        ([0], ["1.84"]),
        ([15], ["2.11"]),
        ([15, 30], ["2.11", "2.39"]),
        ([0, 15, 30], ["1.84", "2.11", "2.39"]),
    ],
)
def test_online_lines_are_repriced_from_their_cost_without_rounding_drift(
    tmp_path: Path, margins: list[int], expected_disc_prices: list[str]
) -> None:
    """Each new margin prices the online line from its unit cost, so going back to 30 gives back the first price."""
    tools = MarginToolsAtHand(tmp_path)

    for margin, expected_price in zip(margins, expected_disc_prices, strict=True):
        tools.call("set_quote_margin", {"number": 1, "margin_percent": margin})
        assert unit_prices(tools)[1] == Decimal(expected_price)


def test_the_first_price_is_the_one_budgetagent_computed_at_30(tmp_path: Path) -> None:
    """The fake online line starts at cost plus 30%, the way BudgetAgent priced it."""
    assert online_line().unit_price == to_cents(Decimal("1.837") * Decimal("1.3"))


def test_bling_and_manual_lines_keep_their_price_and_are_named_as_kept(tmp_path: Path) -> None:
    """Only lines still priced online follow the margin; a manual line keeps its price even with its listing kept."""
    tools = MarginToolsAtHand(tmp_path, lines=[bling_line(), online_line(), manual_line_from_online()])

    result = tools.call("set_quote_margin", {"number": 1, "margin_percent": 0})

    assert result["saved_as"] == "AG-1 rev. 2"
    stored = tools.current_quote()
    assert unit_prices(tools) == [Decimal("18.90"), Decimal("1.84"), Decimal("2.00")]
    assert [line.price_source for line in stored.quote.lines] == [PriceSource.BLING, PriceSource.ONLINE, PriceSource.MANUAL]
    assert stored.quote.lines[2].online_source is not None
    changes_message = tools.sender.sent[1][2]
    assert "linha 1 do Bling ficou com o preço do cadastro" in changes_message
    assert "linha 3 com preço definido à mão ficou com esse preço" in changes_message


def test_the_new_margin_is_saved_as_a_revision_and_sent_with_pdf_spreadsheet_and_changes(tmp_path: Path) -> None:
    """The revision keeps the new margin, and the person gets the PDF with the sources spreadsheet, then the changes."""
    tools = MarginToolsAtHand(tmp_path)

    result = tools.call("set_quote_margin", {"number": 1, "margin_percent": 15})

    stored = tools.current_quote()
    assert (stored.revision, stored.quote.markup_percent, stored.quote.issued_on) == (2, Decimal("15"), REVISION_DATE)
    assert result == {
        "saved_as": "AG-1 rev. 2",
        "margin_before_percent": 30,
        "margin_percent": 15,
        "items_total": "R$ 252,30",
        "note": result["note"],
    }
    assert tools.sender.sent == [
        ("delivery", RECIPIENT_CHAT_ID, "AG-1 rev. 2"),
        (
            "text",
            RECIPIENT_CHAT_ID,
            "Mudanças no AG-1 rev. 2:\n"
            "- margem sobre os preços da internet: 30% → 15%\n"
            "- linha 2 (disco de corte 4.1/2): preço un. R$ 2,39 → R$ 2,11\n"
            "- linha 1 do Bling ficou com o preço do cadastro\n"
            "Total: R$ 260,70 → R$ 252,30",
        ),
    ]
    assert tools.call("read_quote", {"number": 1})["markup_percent"] == 15


def test_the_tool_result_and_the_changes_never_show_the_cost(tmp_path: Path) -> None:
    """Neither the LLM nor the list of changes gets what the store would pay."""
    tools = MarginToolsAtHand(tmp_path)

    result = tools.call("set_quote_margin", {"number": 1, "margin_percent": 0})

    sent_texts = json.dumps([result, tools.sender.sent], ensure_ascii=False)
    for cost_text in DISC_UNIT_COST_TEXTS:
        assert cost_text not in sent_texts
    assert "unit_cost" not in sent_texts


@pytest.mark.parametrize("margin", [-1, -0.5, "abc", None])
def test_a_negative_or_invalid_margin_changes_nothing(tmp_path: Path, margin: object) -> None:
    """A margin is a number of percent, zero or more."""
    tools = MarginToolsAtHand(tmp_path)

    result = tools.call("set_quote_margin", {"number": 1, "margin_percent": margin})

    assert result["error"].startswith("invalid arguments: margin_percent")
    assert tools.current_quote().revision == 1
    assert tools.sender.sent == []


@pytest.mark.parametrize("lines", [[bling_line()], [bling_line(), manual_line_from_online()]])
def test_a_quote_without_online_lines_gets_no_revision(tmp_path: Path, lines: list[QuoteLine]) -> None:
    """With no line whose price follows the margin, nothing is saved or sent, and the LLM learns why."""
    tools = MarginToolsAtHand(tmp_path, lines=lines)

    result = tools.call("set_quote_margin", {"number": 1, "margin_percent": 0})

    assert result["error"].startswith("nothing was changed: this quote has no line priced online")
    assert tools.current_quote().revision == 1
    assert tools.sender.sent == []


def test_another_chat_cannot_change_the_margin(tmp_path: Path) -> None:
    """Quotes are changed only in the chat they were delivered to."""
    tools = MarginToolsAtHand(tmp_path)

    result = tools.call("set_quote_margin", {"number": 1, "margin_percent": 0}, OTHER_REQUESTER)

    assert "no quote AG-1 delivered to this chat" in result["error"]
    assert tools.current_quote().revision == 1


def test_when_sending_fails_the_new_margin_is_kept_and_the_llm_is_told(tmp_path: Path) -> None:
    """The revision is saved: the person can ask for its PDF again."""
    tools = MarginToolsAtHand(tmp_path)
    tools.sender.delivery_failures.append(TelegramRequestError("Telegram unreachable"))

    result = tools.call("set_quote_margin", {"number": 1, "margin_percent": 0})

    assert "saved as AG-1 rev. 2, but sending the revised quote failed" in result["error"]
    assert tools.current_quote().revision == 2


def test_apply_margin_refuses_a_quote_with_no_online_line() -> None:
    """The recalculation itself refuses, so no caller can save a revision that changes nothing."""
    with pytest.raises(QuoteMarginError):
        apply_margin(invented_quote_with([bling_line()]), Decimal("0"), REVISION_DATE)



class RecordedTelegramSends:
    """Stands in for the PDF printer and the document sends: keeps the files of each message that would have gone out."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Replace the printer, both senders of documents and the text sender for this test."""
        self.messages: list[list[str]] = []
        monkeypatch.setattr(quote_sender, "render_quote_pdf", self.print_fake_pdf)
        monkeypatch.setattr(quote_sender, "send_document_with_html_caption", self.record_one_document)
        monkeypatch.setattr(quote_sender, "send_documents_with_html_caption", self.record_documents)
        monkeypatch.setattr(quote_sender, "send_message", self.record_text)

    def print_fake_pdf(self, quote: Quote, quote_label: str, store_profile: StoreProfile) -> bytes:
        """Skip printing: the PDF itself is tested with the renderer."""
        return b"%PDF-fake"

    def record_one_document(
        self, settings: TelegramSettings, chat_id: int, file_name: str, file_content: bytes, caption_html: str
    ) -> None:
        """Keep the name of a document sent alone."""
        self.messages.append([file_name])

    def record_documents(
        self, settings: TelegramSettings, chat_id: int, documents: list[tuple[str, bytes]], caption_html: str
    ) -> None:
        """Keep the names of documents sent together, as one message."""
        self.messages.append([file_name for file_name, _ in documents])

    def record_text(self, settings: TelegramSettings, chat_id: int, text: str) -> None:
        """Keep that a plain text went out."""
        self.messages.append(["text"])


def test_the_real_sender_sends_the_revised_pdf_and_the_updated_spreadsheet_together(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A margin revision goes out as its PDF and the spreadsheet of sources in one message, then the changes."""
    telegram = RecordedTelegramSends(monkeypatch)
    store = QuoteStore(tmp_path / "quotes.db")
    store.mark_delivered(store.add(invented_handoff(), RECIPIENT_CHAT_ID))
    margin_tool = SetQuoteMarginTool(store, QuoteSender(telegram_settings(), STORE), today=lambda: REVISION_DATE)

    answer = Toolbox([margin_tool]).run(
        ToolCall(call_id="call-1", tool_name="set_quote_margin", arguments_json='{"number": 1, "margin_percent": 0}'), REQUESTER
    )

    assert "error" not in answer
    assert telegram.messages == [["Proposta AG-1 rev. 2.pdf", "Fontes AG-1 rev. 2.xlsx"], ["text"]]

