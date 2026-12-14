"""Tests for the tools that write products: the list first, the write only after the person's "sim" to that list.

The conversation runs through the real agent, toolbox and memory, with the LLM
replaced by scripted replies and Bling and Telegram by fakes: what is checked
is what reaches Bling.
"""

import io
import json
from decimal import Decimal
from pathlib import Path

import pytest
from openpyxl import load_workbook

from dimasagent.agent import chat_agent
from dimasagent.agent.chat_agent import ChatAgent
from dimasagent.agent.memory import ConversationMemory
from dimasagent.bling.bling_client import BlingProductNotFoundError, BlingRefusedError, BlingRequestError
from dimasagent.bling.product_schema import CurrentProduct, Dimensions, NewProduct, ProductFields, ProductSummary
from dimasagent.llm.reply_schema import AssistantReply, ToolCall
from dimasagent.settings import BlingSettings, TelegramSettings
from dimasagent.telegram.telegram_api import TelegramRequestError
from dimasagent.tools import product_change_tools
from dimasagent.tools.product_change_tools import (
    MAX_PRODUCTS_PER_CHANGE,
    NOT_CONFIRMED,
    CreateProductsTool,
    DeleteProductsArguments,
    DeleteProductsTool,
    UpdateProductsArguments,
    UpdateProductsTool,
    is_yes,
)
from dimasagent.tools.tool_schema import Requester
from dimasagent.tools.toolbox import Toolbox
from fake_settings import bling_settings, llm_settings, telegram_settings

CHAT_ID = 111
FITA_ID = 77
CABO_ID = 78


def fita() -> ProductFields:
    """An invented product as Bling has it now."""
    return ProductFields.model_construct(
        name="FITA ISOLANTE",
        code="FT-19",
        price=Decimal("9.9"),
        dimensions=Dimensions(width_cm=Decimal("2"), height_cm=Decimal("10"), depth_cm=Decimal("10")),
        condition="new",
        free_shipping=False,
    )


def cabo() -> ProductFields:
    """Another invented product, whose name looks like a formula."""
    return ProductFields.model_construct(name='=HYPERLINK("http://exemplo.invalid","CABO")', code="", price=Decimal("3.5"))


class FakeBling:
    """Stands in for the Bling functions the tools call: products kept by id, and every write recorded."""

    def __init__(self) -> None:
        self.products = {FITA_ID: fita(), CABO_ID: cabo()}
        self.writes: list[tuple] = []
        self.failing_reads = 0
        self.refused_ids: set[int] = set()

    def read_current_product(self, settings: BlingSettings, product_id: int) -> CurrentProduct:
        """Return the product as kept here, failing the first reads when the test asks for it."""
        if self.failing_reads > 0:
            self.failing_reads -= 1
            raise BlingRequestError("Bling unreachable on GET /produtos/77: ConnectError")
        if product_id not in self.products:
            raise BlingProductNotFoundError(f"Bling found no product at GET /produtos/{product_id}")
        return CurrentProduct(product_id=product_id, fields=self.products[product_id])

    def find_existing_product(self, settings: BlingSettings, name: str, code: str | None) -> ProductSummary | None:
        """Return the kept product with this name or code, like Bling's filters would."""
        for product_id, fields in self.products.items():
            if fields.name == name or (code and fields.code == code):
                # Bling always answers a code and a price, empty or zero when the product was created without them.
                price = fields.price or Decimal(0)
                return ProductSummary(product_id=product_id, name=fields.name, code=fields.code or "", price=price, available_stock=Decimal(0))
        return None

    def create_product(self, settings: BlingSettings, new_product: NewProduct) -> int:
        """Keep the new product under the next id."""
        product_id = max(self.products) + 1
        self.products[product_id] = new_product
        self.writes.append(("create", new_product.name))
        return product_id

    def update_product(self, settings: BlingSettings, product_id: int, changes: ProductFields) -> None:
        """Record the update, refusing the ids the test chose."""
        if product_id in self.refused_ids:
            raise BlingRefusedError("Não foi possível salvar o produto. O código já existe.")
        self.read_current_product(settings, product_id)
        self.writes.append(("update", product_id, changes))

    def delete_product(self, settings: BlingSettings, product_id: int) -> None:
        """Forget the product and record the deletion."""
        self.read_current_product(settings, product_id)
        del self.products[product_id]
        self.writes.append(("delete", product_id))


class FakeCatalog:
    """Stands in for ProductCatalog: only counts how often it was told it is outdated."""

    def __init__(self) -> None:
        self.times_marked_outdated = 0

    def mark_outdated(self) -> None:
        """Count the call."""
        self.times_marked_outdated += 1


class FakeTelegram:
    """Stands in for send_document: keeps every file sent, or fails when the test asks for it."""

    def __init__(self) -> None:
        self.sent_files: list[dict] = []
        self.failing = False

    def send_document(self, settings: TelegramSettings, chat_id: int, file_name: str, file_content: bytes, caption: str) -> None:
        """Keep the file, or fail like Telegram down."""
        if self.failing:
            raise TelegramRequestError("Telegram unreachable on sendDocument: ConnectError")
        self.sent_files.append({"chat_id": chat_id, "file_name": file_name, "file_content": file_content})


class ScriptedLlm:
    """Stands in for request_reply: hands out prepared replies and keeps the conversation each request carried."""

    def __init__(self) -> None:
        self.replies: list[AssistantReply] = []
        self.conversations: list[list[dict]] = []

    def request_reply(self, settings: object, messages: list[dict], tools: list[dict]) -> AssistantReply:
        """Record the conversation and return the next prepared reply."""
        self.conversations.append(list(messages))
        return self.replies.pop(0)


class Store:
    """The agent with the writing tools, wired to fake Bling, Telegram and LLM, and what each fake saw."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, telegram: TelegramSettings | None) -> None:
        self.bling = FakeBling()
        self.catalog = FakeCatalog()
        self.telegram = FakeTelegram()
        self.llm = ScriptedLlm()
        for function_name in ("read_current_product", "find_existing_product", "create_product", "update_product", "delete_product"):
            monkeypatch.setattr(product_change_tools, function_name, getattr(self.bling, function_name))
        monkeypatch.setattr(product_change_tools, "send_document", self.telegram.send_document)
        monkeypatch.setattr(chat_agent, "request_reply", self.llm.request_reply)
        self.memory = ConversationMemory(tmp_path / "memory.db", token_limit=10_000)
        tools = [
            CreateProductsTool(bling_settings(), self.catalog, self.memory),
            UpdateProductsTool(bling_settings(), self.catalog, self.memory),
            DeleteProductsTool(bling_settings(), self.catalog, self.memory, telegram),
        ]
        self.agent = ChatAgent(llm_settings(), Toolbox(tools), self.memory, {})

    def turn(self, person_says: str, tool_name: str, arguments: dict) -> dict:
        """The person says something, the LLM calls the tool once and then answers; return what the tool gave back."""
        tool_call = ToolCall(call_id=f"call-{len(self.llm.conversations)}", tool_name=tool_name, arguments_json=json.dumps(arguments))
        self.llm.replies += [AssistantReply(text="", tool_calls=[tool_call]), AssistantReply(text="ok", tool_calls=[])]
        requester = Requester(user_id=111, name="Teste", chat_id=CHAT_ID, message_text=person_says)
        self.agent.answer(CHAT_ID, requester, person_says)
        return json.loads(self.llm.conversations[-1][-1]["content"])

    def chat(self, person_says: str) -> None:
        """The person says something and the LLM answers with text only."""
        self.llm.replies.append(AssistantReply(text="ok", tool_calls=[]))
        self.agent.answer(CHAT_ID, Requester(user_id=111, name="Teste", chat_id=CHAT_ID, message_text=person_says), person_says)


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Store:
    """A store on Telegram: deletions send the spreadsheet."""
    return Store(monkeypatch, tmp_path, telegram_settings())


NEW_PRICE = {"updates": [{"product_id": FITA_ID, "changes": {"price": "10.90"}}]}


def test_the_first_call_only_shows_the_change_and_writes_nothing(store: Store) -> None:
    """confirmed=false reads the product and lists each field from its value now to the new one."""
    result = store.turn("muda o preço da fita pra 10,90", "update_products", {**NEW_PRICE, "confirmed": False})

    assert "FITA ISOLANTE (código FT-19) - R$ 9,90" in result["confirmation_text"]
    assert "preço: R$ 9,90 → R$ 10,90" in result["confirmation_text"]
    assert result["confirmation_text"].endswith('Responde "sim" pra confirmar.')
    assert store.bling.writes == []
    assert store.catalog.times_marked_outdated == 0


def test_a_sim_right_after_the_list_writes_it(store: Store) -> None:
    """The person's sim to that same list: the change goes to Bling and the catalog is read again."""
    store.turn("muda o preço da fita pra 10,90", "update_products", {**NEW_PRICE, "confirmed": False})

    result = store.turn("Sim.", "update_products", {**NEW_PRICE, "confirmed": True})

    assert store.bling.writes == [("update", FITA_ID, ProductFields(price=Decimal("10.90")))]
    assert result["updated_product_ids"] == [FITA_ID]
    assert store.catalog.times_marked_outdated == 1


def test_the_llm_cannot_confirm_without_asking(store: Store) -> None:
    """A confirmed call in the same turn as the request: the person's message is the request, not a sim."""
    result = store.turn("muda o preço da fita pra 10,90", "update_products", {**NEW_PRICE, "confirmed": True})

    assert result == {"error": NOT_CONFIRMED}
    assert store.bling.writes == []


@pytest.mark.parametrize("answer", ["sim, mas muda pra 11", "não", "pode", "s"])
def test_anything_but_a_plain_sim_writes_nothing(store: Store, answer: str) -> None:
    """Even when the LLM takes the answer for a yes, only "sim" lets the write through."""
    store.turn("muda o preço da fita pra 10,90", "update_products", {**NEW_PRICE, "confirmed": False})

    result = store.turn(answer, "update_products", {**NEW_PRICE, "confirmed": True})

    assert result == {"error": NOT_CONFIRMED}
    assert store.bling.writes == []


def test_a_sim_to_one_list_does_not_confirm_another(store: Store) -> None:
    """The person confirmed R$ 10,90; a confirmed call with R$ 1,09 was never shown."""
    store.turn("muda o preço da fita pra 10,90", "update_products", {**NEW_PRICE, "confirmed": False})
    other_price = {"updates": [{"product_id": FITA_ID, "changes": {"price": "1.09"}}]}

    result = store.turn("sim", "update_products", {**other_price, "confirmed": True})

    assert result == {"error": NOT_CONFIRMED}
    assert store.bling.writes == []


def test_a_sim_to_an_update_does_not_confirm_a_deletion(store: Store) -> None:
    """The list shown was of another tool."""
    store.turn("muda o preço da fita pra 10,90", "update_products", {**NEW_PRICE, "confirmed": False})

    result = store.turn("sim", "delete_products", {"product_ids": [FITA_ID], "confirmed": True})

    assert result == {"error": NOT_CONFIRMED}
    assert store.bling.writes == []


def test_a_sim_after_an_error_confirms_nothing(store: Store) -> None:
    """Bling failed while reading the product: no list was shown, so the sim answers the error."""
    store.bling.failing_reads = 1
    shown = store.turn("muda o preço da fita pra 10,90", "update_products", {**NEW_PRICE, "confirmed": False})
    assert "error" in shown

    result = store.turn("sim", "update_products", {**NEW_PRICE, "confirmed": True})

    assert result == {"error": NOT_CONFIRMED}
    assert store.bling.writes == []


def test_a_late_sim_confirms_nothing(store: Store) -> None:
    """The sim counts only as the message right after the list."""
    store.turn("muda o preço da fita pra 10,90", "update_products", {**NEW_PRICE, "confirmed": False})
    store.chat("antes, quanto tem de estoque?")

    result = store.turn("sim", "update_products", {**NEW_PRICE, "confirmed": True})

    assert result == {"error": NOT_CONFIRMED}
    assert store.bling.writes == []


def test_a_sim_in_a_new_conversation_confirms_nothing(store: Store) -> None:
    """After /start the list shown belongs to the old conversation."""
    store.turn("muda o preço da fita pra 10,90", "update_products", {**NEW_PRICE, "confirmed": False})
    store.agent.start_new_conversation(CHAT_ID)

    result = store.turn("sim", "update_products", {**NEW_PRICE, "confirmed": True})

    assert result == {"error": NOT_CONFIRMED}
    assert store.bling.writes == []


@pytest.mark.parametrize(("message_text", "means_yes"), [("sim", True), ("Sim", True), (" SIM! ", True), ("sim.", True), ("simm", False), ("sim sim", False), ("", False)])
def test_only_the_word_sim_is_a_yes(message_text: str, means_yes: bool) -> None:
    """Case, spaces and a final period or exclamation mark do not matter; anything else does."""
    assert is_yes(message_text) is means_yes


def test_each_product_is_written_on_its_own_and_failures_keep_bling_s_reason(store: Store) -> None:
    """Bling refused one product: the other one is still written, and the reason goes back to the person."""
    store.bling.refused_ids = {CABO_ID}
    both = {"updates": [{"product_id": CABO_ID, "changes": {"code": "FT-19"}}, {"product_id": FITA_ID, "changes": {"unit": "RL"}}]}
    store.turn("muda os dois", "update_products", {**both, "confirmed": False})

    result = store.turn("sim", "update_products", {**both, "confirmed": True})

    assert result["updated_product_ids"] == [FITA_ID]
    assert result["failed"] == [{"product_id": CABO_ID, "reason": "Bling refused it: Não foi possível salvar o produto. O código já existe."}]


def test_a_new_product_is_listed_with_its_fields_and_created_after_the_sim(store: Store) -> None:
    """The list names each field in Portuguese; after the sim the product is created once."""
    new_products = {"products": [{"name": "DISJUNTOR 20A", "price": "15", "condition": "new", "free_shipping": True}]}
    shown = store.turn("cadastra o disjuntor", "create_products", {**new_products, "confirmed": False})
    assert "DISJUNTOR 20A\n  preço: R$ 15,00\n  condição: novo\n  frete grátis: sim" in shown["confirmation_text"]

    result = store.turn("sim", "create_products", {**new_products, "confirmed": True})

    assert result["created"] == [{"product_id": CABO_ID + 1, "name": "DISJUNTOR 20A"}]
    assert store.bling.writes == [("create", "DISJUNTOR 20A")]


def test_a_product_bling_already_has_is_not_offered_for_creation(store: Store) -> None:
    """Same code as the fita: refused before any list is shown."""
    result = store.turn("cadastra", "create_products", {"products": [{"name": "FITA NOVA", "code": "FT-19"}], "confirmed": False})

    assert result == {"error": f"Bling already has a product with this name or code: FITA ISOLANTE (product_id {FITA_ID})"}


def test_a_confirmed_creation_repeated_in_the_same_turn_does_not_create_twice(store: Store) -> None:
    """The LLM calls the confirmed creation twice after one sim: Bling already has the product, so the second fails."""
    confirmed_json = json.dumps({"products": [{"name": "DISJUNTOR 20A"}], "confirmed": True})
    store.turn("cadastra o disjuntor", "create_products", {"products": [{"name": "DISJUNTOR 20A"}], "confirmed": False})
    twice = [ToolCall(call_id=f"repeat-{number}", tool_name="create_products", arguments_json=confirmed_json) for number in (1, 2)]
    store.llm.replies += [AssistantReply(text="", tool_calls=twice), AssistantReply(text="ok", tool_calls=[])]

    store.agent.answer(CHAT_ID, Requester(user_id=111, name="Teste", chat_id=CHAT_ID, message_text="sim"), "sim")

    second_result = json.loads(store.llm.conversations[-1][-1]["content"])
    assert store.bling.writes == [("create", "DISJUNTOR 20A")]
    assert second_result["failed"][0]["reason"].startswith("Bling already has a product with this name or code")


def test_a_deletion_sends_the_spreadsheet_of_what_was_deleted(store: Store) -> None:
    """After the sim both products are deleted, and the person gets one row per product, as Bling had it."""
    both = {"product_ids": [FITA_ID, CABO_ID]}
    shown = store.turn("apaga a fita e o cabo", "delete_products", {**both, "confirmed": False})
    assert "Não tem como desfazer" in shown["confirmation_text"]

    result = store.turn("sim", "delete_products", {**both, "confirmed": True})

    assert store.bling.writes == [("delete", FITA_ID), ("delete", CABO_ID)]
    assert result["spreadsheet_sent"] is True
    sent_file = store.telegram.sent_files[0]
    assert (sent_file["chat_id"], sent_file["file_name"]) == (CHAT_ID, "produtos_apagados.xlsx")
    rows = list(load_workbook(io.BytesIO(sent_file["file_content"])).active.iter_rows(values_only=True))
    assert rows[0][:4] == ("ID no Bling", "nome", "código", "preço")
    assert rows[1][:4] == (FITA_ID, "FITA ISOLANTE", "FT-19", 9.9)


def test_a_name_that_looks_like_a_formula_stays_text_in_the_spreadsheet(store: Store) -> None:
    """A product name starting with "=" must never run as a formula when the spreadsheet is opened."""
    store.turn("apaga o cabo", "delete_products", {"product_ids": [CABO_ID], "confirmed": False})
    store.turn("sim", "delete_products", {"product_ids": [CABO_ID], "confirmed": True})

    sheet = load_workbook(io.BytesIO(store.telegram.sent_files[0]["file_content"])).active

    assert sheet.cell(row=2, column=2).data_type == "s"
    assert sheet.cell(row=2, column=2).value == cabo().name


def test_dimensions_condition_and_yes_no_are_written_for_people_in_the_spreadsheet(store: Store) -> None:
    """The spreadsheet is for the team: "2 x 10 x 10", "novo", "não"."""
    store.turn("apaga a fita", "delete_products", {"product_ids": [FITA_ID], "confirmed": False})
    store.turn("sim", "delete_products", {"product_ids": [FITA_ID], "confirmed": True})

    rows = list(load_workbook(io.BytesIO(store.telegram.sent_files[0]["file_content"])).active.iter_rows(values_only=True))
    row_by_header = dict(zip(rows[0], rows[1]))

    assert row_by_header["dimensões (cm, largura x altura x profundidade)"] == "2 x 10 x 10"
    assert row_by_header["condição"] == "novo"
    assert row_by_header["frete grátis"] == "não"


def test_telegram_down_does_not_undo_the_deletion(store: Store) -> None:
    """The products are gone either way: the result says the spreadsheet did not go."""
    store.telegram.failing = True
    store.turn("apaga a fita", "delete_products", {"product_ids": [FITA_ID], "confirmed": False})

    result = store.turn("sim", "delete_products", {"product_ids": [FITA_ID], "confirmed": True})

    assert result["deleted"] == ["FITA ISOLANTE"]
    assert result["spreadsheet_sent"] is False


def test_the_terminal_deletes_without_promising_a_spreadsheet(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """No Telegram settings: the list says nothing of a spreadsheet, and none is sent."""
    terminal = Store(monkeypatch, tmp_path, None)
    shown = terminal.turn("apaga a fita", "delete_products", {"product_ids": [FITA_ID], "confirmed": False})
    assert "planilha" not in shown["confirmation_text"]

    result = terminal.turn("sim", "delete_products", {"product_ids": [FITA_ID], "confirmed": True})

    assert result["spreadsheet_sent"] is False
    assert terminal.telegram.sent_files == []


def test_a_product_already_deleted_is_reported_not_written(store: Store) -> None:
    """Between the list and the sim someone deleted it in Bling: it fails with a reason the person understands."""
    store.turn("apaga a fita", "delete_products", {"product_ids": [FITA_ID], "confirmed": False})
    del store.bling.products[FITA_ID]

    result = store.turn("sim", "delete_products", {"product_ids": [FITA_ID], "confirmed": True})

    assert result["deleted"] == []
    assert result["failed"] == [{"product_id": FITA_ID, "reason": "Bling has no product with this id (it may have been deleted already)"}]
    assert "spreadsheet_sent" not in result


@pytest.mark.parametrize(
    "bad_arguments",
    [
        {"updates": [{"product_id": FITA_ID, "changes": {}}]},
        {"updates": [{"product_id": FITA_ID, "changes": {"price": "1"}}, {"product_id": FITA_ID, "changes": {"unit": "UN"}}]},
        {"updates": [{"product_id": number, "changes": {"price": "1"}} for number in range(1, MAX_PRODUCTS_PER_CHANGE + 2)]},
    ],
)
def test_updates_that_change_nothing_repeat_a_product_or_are_too_many_are_refused(bad_arguments: dict) -> None:
    """The LLM gets the problem back before anything is read or shown."""
    with pytest.raises(ValueError):
        UpdateProductsArguments.model_validate(bad_arguments)


def test_the_same_product_twice_in_a_deletion_is_refused() -> None:
    """Each id once: the list the person reads has no repeated line."""
    with pytest.raises(ValueError):
        DeleteProductsArguments.model_validate({"product_ids": [FITA_ID, FITA_ID]})
