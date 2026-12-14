"""The spreadsheet of where each online price of a quote was seen: what the owner needs to buy the items.

It goes to the chat in the same message as the PDF, sent by the code, and never
passes through the LLM nor enters the memory: it says what the store would pay.
One row per online line, numbered like the PDF, with the listing's whole title
and link, then a row of totals: what buying everything costs and what the quote
sells it for. Values are written already computed, never as formulas, since
phone viewers do not compute formulas and would show empty cells. Titles and
store names come from the internet, so every text goes in as text
(dimasagent.spreadsheet), and only https links become clickable.
"""

from decimal import Decimal

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from dimasagent.quotes.quote_messages import encoded_url, online_lines
from dimasagent.quotes.quote_schema import QuoteLine
from dimasagent.quotes.quote_store import StoredQuote
from dimasagent.spreadsheet import workbook_bytes, write_row

SHEET_TITLE = "Fontes"
# Each column's title and width in characters, in the order of a row.
COLUMNS = (
    ("Linha", 7),
    ("Item", 40),
    ("Loja", 22),
    ("Anúncio", 50),
    ("Link", 60),
    ("Preço do anúncio", 17),
    ("Qtd por anúncio", 16),
    ("Comprar (anúncios)", 19),
    ("Custo da compra", 17),
    ("Preço no orçamento", 19),
    ("Qtd", 8),
    ("Unid.", 7),
    ("Total no orçamento", 19),
)
MONEY_COLUMNS = ("Preço do anúncio", "Custo da compra", "Preço no orçamento", "Total no orçamento")
MONEY_FORMAT = '"R$" #,##0.00'
TOTAL_LABEL = "Total"
NO_STORE_NAME = "loja sem nome"
# Excel refuses a link longer than this; a longer one stays in its cell as text only.
EXCEL_MAX_LINK_LENGTH = 2079
BOLD = Font(bold=True)


def sources_sheet(stored: StoredQuote) -> bytes:
    """Build, in memory, the spreadsheet of the quote's online lines, with a row of totals at the end."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = SHEET_TITLE
    write_row(sheet, 1, [title for title, _ in COLUMNS])
    numbered_lines = online_lines(stored)
    for row_number, (line_number, line) in enumerate(numbered_lines, start=2):
        write_row(sheet, row_number, source_row(line_number, line))
        make_link_clickable(sheet, row_number, line.online_source.listing_url)
    total_row_number = len(numbered_lines) + 2
    write_row(sheet, total_row_number, total_row([line for _, line in numbered_lines]))
    format_sheet(sheet, total_row_number)
    return workbook_bytes(workbook)


def source_row(line_number: int, line: QuoteLine) -> list:
    """One online line: what it is, where it was seen and for how much, what buying it costs and what the quote sells it for."""
    source = line.online_source
    return [
        line_number,
        line.description,
        source.store or NO_STORE_NAME,
        source.listing_title,
        encoded_url(source.listing_url),
        source.listing_price,
        source.units_per_listing,
        source.listings_to_buy,
        purchase_cost(line),
        line.unit_price,
        line.quantity,
        line.unit,
        line.line_total,
    ]


def total_row(lines: list[QuoteLine]) -> list:
    """The last row: what buying every online item costs and what the quote sells them all for."""
    row: list = [None] * len(COLUMNS)
    row[column_number("Item") - 1] = TOTAL_LABEL
    row[column_number("Custo da compra") - 1] = sum((purchase_cost(line) for line in lines), Decimal(0))
    row[column_number("Total no orçamento") - 1] = sum((line.line_total for line in lines), Decimal(0))
    return row


def purchase_cost(line: QuoteLine) -> Decimal:
    """What buying an online line's listings costs the store: the listing's price times how many to buy."""
    return line.online_source.listing_price * line.online_source.listings_to_buy


def make_link_clickable(sheet: Worksheet, row_number: int, url: str) -> None:
    """Turn the row's link cell into a link when the URL is https and short enough for Excel; otherwise it stays text."""
    link = encoded_url(url)
    if not link.startswith("https://") or len(link) > EXCEL_MAX_LINK_LENGTH:
        return
    link_cell = sheet.cell(row=row_number, column=column_number("Link"))
    link_cell.hyperlink = link
    link_cell.style = "Hyperlink"


def format_sheet(sheet: Worksheet, total_row_number: int) -> None:
    """Bold titles and item names that stay on screen while scrolling, readable widths, money as R$ and bold totals."""
    for column_index, (_, width) in enumerate(COLUMNS, start=1):
        sheet.column_dimensions[get_column_letter(column_index)].width = width
    for title in MONEY_COLUMNS:
        for row_number in range(2, total_row_number + 1):
            sheet.cell(row=row_number, column=column_number(title)).number_format = MONEY_FORMAT
    for cell in [*sheet[1], *sheet[total_row_number]]:
        cell.font = BOLD
    # Freezing at C2 keeps the titles' row and the columns Linha and Item in view, so a row scrolled sideways still says its item.
    sheet.freeze_panes = "C2"


def column_number(title: str) -> int:
    """Return the number, counted from 1, of the column with this title."""
    titles = [column_title for column_title, _ in COLUMNS]
    return titles.index(title) + 1
