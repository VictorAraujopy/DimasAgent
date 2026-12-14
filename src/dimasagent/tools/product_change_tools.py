"""Tools that write products in Bling (create, update, delete), each only after the person's "sim" to the list.

Every change takes two calls of the same tool. With confirmed=false the tool
reads what it needs and returns the list of what will change, for Dimas to
show; nothing is written. With confirmed=true it writes, but only when two
things hold, neither written by the LLM: the person's message now is "sim"
(it comes from Telegram, in the Requester), and the turn right before this
message called the same tool, unconfirmed, with the same arguments, and got
the list back, not an error (memory keeps tool errors). The "sim" counts by its
place: it is the message right after the list. A second confirmed call in the
same turn does no harm: an update writes the same values, a deleted product
is not found again, and a product is never created when Bling already has one
with its name or code.

After writing, the catalog is read again between two polls, and a deletion
sends the person a spreadsheet of what was deleted, as Bling had it, built in
memory and never written to disk.
"""

import io
import logging
from abc import abstractmethod
from decimal import Decimal
from typing import Annotated

from openpyxl import Workbook
from openpyxl.worksheet.worksheet import Worksheet
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from dimasagent.agent.memory import ConversationMemory, Turn
from dimasagent.bling.bling_auth import BlingAuthorizationLostError, BlingTokenRequestError
from dimasagent.bling.bling_client import BlingProductNotFoundError, BlingRefusedError, BlingRequestError
from dimasagent.bling.product_catalog import ProductCatalog
from dimasagent.bling.product_reader import find_existing_product, read_current_product
from dimasagent.bling.product_schema import CurrentProduct, Dimensions, NewProduct, ProductFields
from dimasagent.bling.product_writer import create_product, delete_product, update_product
from dimasagent.settings import BlingSettings, TelegramSettings
from dimasagent.telegram.telegram_api import TelegramRequestError, send_document
from dimasagent.tools.product_tools import brazilian_price, json_number, reporting_bling_failures
from dimasagent.tools.tool_schema import Requester, Tool, ToolError
from dimasagent.tools.toolbox import is_error_result

LOGGER = logging.getLogger(__name__)

# The "sim" only protects when the person can read the whole list: 20 lines fit a phone screen and one Telegram
# message, and Bling writes one product per request, so 20 writes take about 8 s.
MAX_PRODUCTS_PER_CHANGE = 20
CONFIRMATION_WORD = "sim"
ASK_FOR_YES = 'Responde "sim" pra confirmar.'
CONFIRMED_DESCRIPTION = (
    "false: nothing is written; the tool returns the list to show the person. "
    "true: write it, only right after the person answered sim to that same list."
)
SHOW_AND_WAIT = (
    "Send confirmation_text to the person exactly as it is, and stop. Only if their next message is sim, call this "
    "tool again with the same arguments and confirmed=true. If they answer anything else, write nothing."
)
NOT_CONFIRMED = (
    "the person has not confirmed this change: call this tool with confirmed=false, show the list it returns "
    "and wait for their sim"
)
WRITTEN_NOTE = "Tell the person what was written and what failed, with the reason. Do not call this tool again for this list."
SPREADSHEET_FILE_NAME = "produtos_apagados.xlsx"
SPREADSHEET_CAPTION = "Produtos apagados, como estavam no Bling antes de apagar."
SPREADSHEET_SHEET_TITLE = "Produtos apagados"
# Long texts (descriptions) are cut in the list the person reads; Bling gets them whole.
SHOWN_TEXT_LENGTH = 80
# What each field is called for the person, in the lists and in the spreadsheet, in the order they are shown.
FIELD_LABELS = {
    "name": "nome",
    "code": "código",
    "price": "preço",
    "unit": "unidade",
    "brand": "marca",
    "barcode": "código de barras",
    "package_barcode": "código de barras da embalagem",
    "short_description": "descrição curta",
    "extra_description": "descrição complementar",
    "notes": "observações",
    "net_weight_kg": "peso líquido (kg)",
    "gross_weight_kg": "peso bruto (kg)",
    "dimensions": "dimensões (cm, largura x altura x profundidade)",
    "volumes": "volumes",
    "items_per_box": "itens por caixa",
    "minimum_stock": "estoque mínimo",
    "maximum_stock": "estoque máximo",
    "stock_location": "localização no estoque",
    "ncm": "NCM",
    "cest": "CEST",
    "origin": "origem",
    "condition": "condição",
    "free_shipping": "frete grátis",
}
CONDITION_LABELS = {"not_specified": "não especificada", "new": "novo", "used": "usado"}


class CreateProductsArguments(BaseModel):
    """What the LLM sends to create_products."""

    products: list[NewProduct] = Field(min_length=1, max_length=MAX_PRODUCTS_PER_CHANGE, description="The products to create.")
    confirmed: bool = Field(default=False, description=CONFIRMED_DESCRIPTION)


class ProductUpdate(BaseModel):
    """One product and the fields to change in it; the fields left out stay as they are."""

    product_id: int = Field(gt=0, description="The product_id from search_products or list_inactive_products.")
    changes: ProductFields

    @model_validator(mode="after")
    def ensure_something_changes(self) -> "ProductUpdate":
        """Refuse an update that gives no field to change."""
        if not given_field_names(self.changes):
            raise ValueError("give at least one field to change")
        return self


class UpdateProductsArguments(BaseModel):
    """What the LLM sends to update_products."""

    updates: list[ProductUpdate] = Field(min_length=1, max_length=MAX_PRODUCTS_PER_CHANGE)
    confirmed: bool = Field(default=False, description=CONFIRMED_DESCRIPTION)

    @field_validator("updates")
    @classmethod
    def each_product_once(cls, updates: list[ProductUpdate]) -> list[ProductUpdate]:
        """Refuse two updates of the same product: its changes go together in one."""
        ensure_each_product_once([update.product_id for update in updates])
        return updates


class DeleteProductsArguments(BaseModel):
    """What the LLM sends to delete_products."""

    product_ids: list[Annotated[int, Field(gt=0)]] = Field(
        min_length=1, max_length=MAX_PRODUCTS_PER_CHANGE, description="The product_id of each product to delete."
    )
    confirmed: bool = Field(default=False, description=CONFIRMED_DESCRIPTION)

    @field_validator("product_ids")
    @classmethod
    def each_product_once(cls, product_ids: list[int]) -> list[int]:
        """Refuse the same product twice in the list."""
        ensure_each_product_once(product_ids)
        return product_ids


class ProductChangeTool(Tool):
    """A tool that writes in Bling: it shows the change first, and writes only after the person's "sim" to it."""

    def __init__(self, bling_settings: BlingSettings, catalog: ProductCatalog, memory: ConversationMemory) -> None:
        """Write with these Bling settings, mark this catalog outdated after writing, and check the "sim" in this memory."""
        self.bling_settings = bling_settings
        self.catalog = catalog
        self.memory = memory

    def run(self, arguments: BaseModel, requester: Requester) -> dict:
        """Show the change and ask for a yes; after the person's "sim" to that same list, write it."""
        if not arguments.confirmed:
            return {"confirmation_text": self.confirmation_text(arguments), "instruction": SHOW_AND_WAIT}
        ensure_person_confirmed(self.memory, self.name, arguments, requester)
        result = self.write(arguments, requester)
        self.catalog.mark_outdated()
        return {**result, "note": WRITTEN_NOTE}

    @abstractmethod
    def confirmation_text(self, arguments: BaseModel) -> str:
        """Read what the change needs and write, in Portuguese, the list the person confirms."""

    @abstractmethod
    def write(self, arguments: BaseModel, requester: Requester) -> dict:
        """Write the change in Bling, product by product, and say what was written and what failed."""


class CreateProductsTool(ProductChangeTool):
    """Create simple, active products in Bling."""

    name = "create_products"
    description = (
        f"Create products in the store system, up to {MAX_PRODUCTS_PER_CHANGE} at once, each simple and active. A product "
        "whose name or code Bling already has is refused. First call with confirmed=false and show the list it returns; "
        "only after the person answers sim, call again with the same arguments and confirmed=true."
    )
    arguments_shape = CreateProductsArguments

    def confirmation_text(self, arguments: CreateProductsArguments) -> str:
        """Check that none of the products exists yet, then list each one with the fields given."""
        for new_product in arguments.products:
            self.ensure_new(new_product)
        lines = [f"Vou CRIAR {products_count(len(arguments.products))} no Bling (ativos, simples):"]
        for new_product in arguments.products:
            lines.append(f"- {new_product.name}")
            other_fields = [field_name for field_name in given_field_names(new_product) if field_name != "name"]
            lines += [field_line(field_name, getattr(new_product, field_name)) for field_name in other_fields]
        lines.append(ASK_FOR_YES)
        return "\n".join(lines)

    def write(self, arguments: CreateProductsArguments, requester: Requester) -> dict:
        """Create each product that Bling still does not have, keeping the reason of each that failed."""
        created: list[dict] = []
        failed: list[dict] = []
        for new_product in arguments.products:
            try:
                self.ensure_new(new_product)
                product_id = create_product(self.bling_settings, new_product)
            except (ToolError, BlingRequestError, BlingTokenRequestError) as failure:
                failed.append({"name": new_product.name, "reason": failure_reason(failure)})
                continue
            LOGGER.info("product %d created for user %d (%s)", product_id, requester.user_id, requester.name)
            created.append({"product_id": product_id, "name": new_product.name})
        return {"created": created, "failed": failed}

    def ensure_new(self, new_product: NewProduct) -> None:
        """Refuse a product whose name or code Bling already has, in any situation."""
        with reporting_bling_failures():
            existing_product = find_existing_product(self.bling_settings, new_product.name, new_product.code)
        if existing_product is not None:
            raise ToolError(
                f"Bling already has a product with this name or code: {existing_product.name} "
                f"(product_id {existing_product.product_id})"
            )


class UpdateProductsTool(ProductChangeTool):
    """Change fields of products in Bling; the fields not given stay as they are."""

    name = "update_products"
    description = (
        f"Change fields of products in the store system, up to {MAX_PRODUCTS_PER_CHANGE} at once; only the fields given "
        "change. First call with confirmed=false and show the list it returns (each field from its value now to the new "
        "one); only after the person answers sim, call again with the same arguments and confirmed=true."
    )
    arguments_shape = UpdateProductsArguments

    def confirmation_text(self, arguments: UpdateProductsArguments) -> str:
        """List each product with each field that changes, from its value now in Bling to the new one."""
        lines = [f"Vou ALTERAR {products_count(len(arguments.updates))} no Bling:"]
        for update in arguments.updates:
            current_product = read_current_or_refuse(self.bling_settings, update.product_id)
            lines.append(f"- {product_line(current_product.fields)}")
            for field_name in given_field_names(update.changes):
                value_now = getattr(current_product.fields, field_name)
                lines.append(change_line(field_name, value_now, getattr(update.changes, field_name)))
        lines.append(ASK_FOR_YES)
        return "\n".join(lines)

    def write(self, arguments: UpdateProductsArguments, requester: Requester) -> dict:
        """Write the changes of each product, keeping the reason of each that failed."""
        updated_product_ids: list[int] = []
        failed: list[dict] = []
        for update in arguments.updates:
            try:
                update_product(self.bling_settings, update.product_id, update.changes)
            except (BlingRequestError, BlingTokenRequestError) as failure:
                failed.append({"product_id": update.product_id, "reason": failure_reason(failure)})
                continue
            changed_fields = ", ".join(given_field_names(update.changes))
            LOGGER.info("product %d updated for user %d (%s): %s", update.product_id, requester.user_id, requester.name, changed_fields)
            updated_product_ids.append(update.product_id)
        return {"updated_product_ids": updated_product_ids, "failed": failed}


class DeleteProductsTool(ProductChangeTool):
    """Delete products from Bling for good, and send the person a spreadsheet of what was deleted."""

    name = "delete_products"
    description = (
        f"Delete products from the store system for good, up to {MAX_PRODUCTS_PER_CHANGE} at once; it cannot be undone. "
        "First call with confirmed=false and show the list it returns; only after the person answers sim, call again "
        "with the same product_ids and confirmed=true. The person then gets a spreadsheet of what was deleted."
    )
    arguments_shape = DeleteProductsArguments

    def __init__(
        self, bling_settings: BlingSettings, catalog: ProductCatalog, memory: ConversationMemory, telegram_settings: TelegramSettings | None
    ) -> None:
        """Like the other writing tools, plus the bot that sends the spreadsheet; None (the terminal) sends none."""
        super().__init__(bling_settings, catalog, memory)
        self.telegram_settings = telegram_settings

    def confirmation_text(self, arguments: DeleteProductsArguments) -> str:
        """List each product that will be deleted, as Bling has it now."""
        lines = [f"Vou APAGAR de vez {products_count(len(arguments.product_ids))} do Bling. Não tem como desfazer:"]
        for product_id in arguments.product_ids:
            current_product = read_current_or_refuse(self.bling_settings, product_id)
            lines.append(f"- {product_line(current_product.fields)}")
        if self.telegram_settings is not None:
            lines.append("Depois te mando uma planilha com tudo o que foi apagado.")
        lines.append(ASK_FOR_YES)
        return "\n".join(lines)

    def write(self, arguments: DeleteProductsArguments, requester: Requester) -> dict:
        """Delete the products, then send the person the spreadsheet of the ones deleted."""
        deleted_products, failed = self.delete_each(arguments.product_ids, requester)
        result: dict = {"deleted": [product.fields.name for product in deleted_products], "failed": failed}
        if deleted_products:
            result["spreadsheet_sent"] = self.send_spreadsheet(deleted_products, requester.chat_id)
        return result

    def delete_each(self, product_ids: list[int], requester: Requester) -> tuple[list[CurrentProduct], list[dict]]:
        """Delete the products one by one, keeping each as it was before, and the reason of each that failed."""
        deleted_products: list[CurrentProduct] = []
        failed: list[dict] = []
        for product_id in product_ids:
            try:
                product_before = read_current_product(self.bling_settings, product_id)
                delete_product(self.bling_settings, product_id)
            except (BlingRequestError, BlingTokenRequestError) as failure:
                failed.append({"product_id": product_id, "reason": failure_reason(failure)})
                continue
            LOGGER.info("product %d deleted for user %d (%s)", product_id, requester.user_id, requester.name)
            deleted_products.append(product_before)
        return deleted_products, failed

    def send_spreadsheet(self, deleted_products: list[CurrentProduct], chat_id: int) -> bool:
        """Send the spreadsheet of the deleted products to the chat, and tell whether it went."""
        if self.telegram_settings is None:
            return False
        try:
            spreadsheet = spreadsheet_of(deleted_products)
            send_document(self.telegram_settings, chat_id, SPREADSHEET_FILE_NAME, spreadsheet, SPREADSHEET_CAPTION)
        except TelegramRequestError as telegram_error:
            LOGGER.warning("could not send the spreadsheet of deleted products: %s", telegram_error)
            return False
        return True


def ensure_person_confirmed(memory: ConversationMemory, tool_name: str, arguments: BaseModel, requester: Requester) -> None:
    """Refuse to write unless the person's message is "sim" and the turn right before it showed this same change."""
    previous_turn = memory.last_turn(requester.chat_id)
    if is_yes(requester.message_text) and previous_turn is not None and change_was_shown(previous_turn, tool_name, arguments):
        return
    LOGGER.warning("chat %d: %s was called confirmed without a sim to that same list", requester.chat_id, tool_name)
    raise ToolError(NOT_CONFIRMED)


def is_yes(message_text: str) -> bool:
    """Tell whether the person answered just "sim"; case, spaces and a final period or exclamation mark do not matter."""
    return message_text.strip().rstrip(".!").strip().casefold() == CONFIRMATION_WORD


def change_was_shown(turn: Turn, tool_name: str, arguments: BaseModel) -> bool:
    """Tell whether the turn called this tool unconfirmed with the same change, and that call got the list, not an error."""
    calls_that_failed = failed_call_ids(turn)
    for tool_call in tool_calls_in(turn):
        if tool_call["id"] in calls_that_failed or tool_call["function"]["name"] != tool_name:
            continue
        if is_same_change_unconfirmed(tool_call["function"]["arguments"], arguments):
            return True
    return False


def tool_calls_in(turn: Turn) -> list[dict]:
    """Return every tool call the LLM made in a turn, in order."""
    return [tool_call for message in turn if message["role"] == "assistant" for tool_call in message.get("tool_calls", [])]


def failed_call_ids(turn: Turn) -> set[str]:
    """Return the ids of the tool calls of a turn that got an error back."""
    return {message["tool_call_id"] for message in turn if message["role"] == "tool" and is_error_result(message["content"])}


def is_same_change_unconfirmed(shown_arguments_json: str, arguments: BaseModel) -> bool:
    """Tell whether the arguments of an earlier call were unconfirmed and asked for exactly this change."""
    try:
        shown_arguments = type(arguments).model_validate_json(shown_arguments_json)
    except ValidationError:
        return False
    same_change = shown_arguments.model_dump(exclude={"confirmed"}) == arguments.model_dump(exclude={"confirmed"})
    return not shown_arguments.confirmed and same_change


def ensure_each_product_once(product_ids: list[int]) -> None:
    """Refuse a list that names the same product twice."""
    if len(set(product_ids)) != len(product_ids):
        raise ValueError("each product_id may appear only once")


def read_current_or_refuse(bling_settings: BlingSettings, product_id: int) -> CurrentProduct:
    """Read a product as Bling has it now, refusing an id Bling does not have."""
    with reporting_bling_failures():
        try:
            return read_current_product(bling_settings, product_id)
        except BlingProductNotFoundError as not_found_error:
            raise ToolError(f"there is no product with id {product_id}") from not_found_error


def failure_reason(failure: Exception) -> str:
    """Say why one product was not written, in words the LLM can pass on to the person."""
    if isinstance(failure, BlingProductNotFoundError):
        return "Bling has no product with this id (it may have been deleted already)"
    if isinstance(failure, BlingRefusedError):
        return f"Bling refused it: {failure}"
    if isinstance(failure, BlingAuthorizationLostError):
        LOGGER.error("Bling authorization lost, run scripts/bling_authorize.py: %s", failure)
        return "the access to the store system was lost: the developer must reconnect it"
    if isinstance(failure, ToolError):
        return str(failure)
    LOGGER.warning("Bling failed on a write: %s", failure)
    return f"the store system did not answer as expected, check in Bling whether it was done ({failure})"


def given_field_names(fields: ProductFields) -> list[str]:
    """Return the names of the fields that were given (not None), in the order the person reads them."""
    return [field_name for field_name in FIELD_LABELS if getattr(fields, field_name) is not None]


def products_count(count: int) -> str:
    """Write "1 produto" or "3 produtos"."""
    if count == 1:
        return "1 produto"
    return f"{count} produtos"


def product_line(fields: ProductFields) -> str:
    """Write a product the way the lists name it: name, code when it has one, and price."""
    code_part = f" (código {fields.code})" if fields.code else ""
    return f"{fields.name}{code_part} - {brazilian_price(fields.price)}"


def field_line(field_name: str, value: object) -> str:
    """Write one field of a new product: "  preço: R$ 9,90"."""
    return f"  {FIELD_LABELS[field_name]}: {shown(field_name, value)}"


def change_line(field_name: str, value_now: object, new_value: object) -> str:
    """Write one field that changes: "  preço: R$ 9,90 → R$ 10,90"."""
    return f"  {FIELD_LABELS[field_name]}: {shown(field_name, value_now)} → {shown(field_name, new_value)}"


def shown(field_name: str, value: object) -> str:
    """Write a field's value the way the person reads it in the list, cutting a long text."""
    if value is None or value == "":
        return "(vazio)"
    if field_name == "price":
        return brazilian_price(value)
    text = readable(field_name, value)
    if len(text) <= SHOWN_TEXT_LENGTH:
        return text
    return text[:SHOWN_TEXT_LENGTH] + "…"


def readable(field_name: str, value: object) -> str:
    """Write a value as text: condition and yes/no in Portuguese, dimensions as "10 x 5 x 3", numbers with a comma."""
    if field_name == "condition":
        return CONDITION_LABELS[value]
    if isinstance(value, bool):
        return "sim" if value else "não"
    if isinstance(value, Dimensions):
        return " x ".join(brazilian_number(side) for side in (value.width_cm, value.height_cm, value.depth_cm))
    if isinstance(value, Decimal):
        return brazilian_number(value)
    return str(value)


def brazilian_number(quantity: Decimal) -> str:
    """Write a quantity with a decimal comma: 2.5 becomes "2,5", and 5 stays "5"."""
    return str(json_number(quantity)).replace(".", ",")


def spreadsheet_of(deleted_products: list[CurrentProduct]) -> bytes:
    """Build, in memory, the spreadsheet of the deleted products: one row each, one column per field, as Bling had them."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = SPREADSHEET_SHEET_TITLE
    write_row(sheet, 1, ["ID no Bling", *FIELD_LABELS.values()])
    for row_number, product in enumerate(deleted_products, start=2):
        field_values = [cell_value(field_name, getattr(product.fields, field_name)) for field_name in FIELD_LABELS]
        write_row(sheet, row_number, [product.product_id, *field_values])
    file_in_memory = io.BytesIO()
    workbook.save(file_in_memory)
    return file_in_memory.getvalue()


def write_row(sheet: Worksheet, row_number: int, values: list) -> None:
    """Write one row; text is marked as text, so a name starting with "=" never becomes a formula."""
    for column_number, value in enumerate(values, start=1):
        cell = sheet.cell(row=row_number, column=column_number, value=value)
        if isinstance(value, str):
            cell.data_type = "s"


def cell_value(field_name: str, value: object) -> object:
    """Write a field's value the way the spreadsheet keeps it: numbers stay numbers, the rest becomes text."""
    if value is None:
        return None
    if isinstance(value, bool) or isinstance(value, Dimensions) or field_name == "condition":
        return readable(field_name, value)
    return value
