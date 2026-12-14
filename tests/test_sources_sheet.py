"""Tests for the spreadsheet of sources: a row per online line, numbered like the PDF, a row of totals, safe text and real links."""

import io

from openpyxl import load_workbook
from openpyxl.worksheet.worksheet import Worksheet

from dimasagent.quotes.sources_sheet import COLUMNS, EXCEL_MAX_LINK_LENGTH, MONEY_FORMAT, column_number, sources_sheet
from fake_quotes import DISC_LISTING, invented_quote, online_line, stored_quote


def opened_sheet(sheet_content: bytes) -> Worksheet:
    """Open the spreadsheet's bytes the way a spreadsheet app would."""
    return load_workbook(io.BytesIO(sheet_content)).active


def value_under(sheet: Worksheet, row_number: int, column_title: str) -> object:
    """Return what one row holds under the column with this title."""
    return sheet.cell(row=row_number, column=column_number(column_title)).value


def test_each_online_line_is_a_row_numbered_like_the_pdf() -> None:
    """The breaker from Bling is line 1 and stays out; the disc, line 2, comes in kits of 10, and 3 kits are bought."""
    sheet = opened_sheet(sources_sheet(stored_quote()))

    assert [cell.value for cell in sheet[1]] == [title for title, _ in COLUMNS]
    assert [cell.value for cell in sheet[2]] == [
        2,
        "disco de corte 4.1/2",
        "Loja Online Exemplo",
        "Kit 10 Discos de Corte 4.1/2",
        "https://exemplo.com/disco",
        18.37,
        10,
        3,
        55.11,
        2.39,
        30,
        "UN",
        71.7,
    ]


def test_the_last_row_adds_up_what_buying_costs_and_what_the_quote_sells() -> None:
    """Two disc lines of R$ 55,11 to buy and R$ 71,70 to sell each, written as money."""
    stored = stored_quote(quote=invented_quote(lines=[online_line(), online_line(description="disco fino")], unpriced_items=[]))

    sheet = opened_sheet(sources_sheet(stored))

    assert sheet.max_row == 4
    assert value_under(sheet, 4, "Item") == "Total"
    assert value_under(sheet, 4, "Custo da compra") == 110.22
    assert value_under(sheet, 4, "Total no orçamento") == 143.4
    assert sheet.cell(row=4, column=column_number("Custo da compra")).number_format == MONEY_FORMAT


def test_a_listing_title_or_store_that_looks_like_a_formula_stays_text() -> None:
    """Both come from the internet: one starting with "=" must be read in its cell, never run."""
    formula_title = '=HYPERLINK("https://golpe.example";"clique")'
    listing = DISC_LISTING.model_copy(update={"listing_title": formula_title, "store": "=1+1"})
    stored = stored_quote(quote=invented_quote(lines=[online_line(listing)], unpriced_items=[]))

    sheet = opened_sheet(sources_sheet(stored))

    title_cell = sheet.cell(row=2, column=column_number("Anúncio"))
    store_cell = sheet.cell(row=2, column=column_number("Loja"))
    assert (title_cell.data_type, title_cell.value) == ("s", formula_title)
    assert (store_cell.data_type, store_cell.value) == ("s", "=1+1")


def test_the_whole_link_is_in_its_cell_and_clickable_only_when_https_and_short_enough_for_excel() -> None:
    """An http link and one longer than Excel takes stay in their cells as plain text."""
    long_url = "https://exemplo.com/" + "a" * EXCEL_MAX_LINK_LENGTH
    http_listing = DISC_LISTING.model_copy(update={"listing_url": "http://exemplo.com/disco"})
    long_listing = DISC_LISTING.model_copy(update={"listing_url": long_url})
    lines = [online_line(listing, description=f"disco {number}") for number, listing in enumerate([DISC_LISTING, http_listing, long_listing])]

    sheet = opened_sheet(sources_sheet(stored_quote(quote=invented_quote(lines=lines, unpriced_items=[]))))

    link_cells = [sheet.cell(row=row_number, column=column_number("Link")) for row_number in (2, 3, 4)]
    assert [cell.value for cell in link_cells] == ["https://exemplo.com/disco", "http://exemplo.com/disco", long_url]
    assert link_cells[0].hyperlink.target == "https://exemplo.com/disco"
    assert link_cells[1].hyperlink is None
    assert link_cells[2].hyperlink is None
