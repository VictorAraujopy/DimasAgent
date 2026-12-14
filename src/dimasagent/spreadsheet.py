"""What every spreadsheet the bot builds and sends needs: rows written safely, and the file made in memory.

Text in a cell may come from people or from the internet (product names,
listing titles), so it is always written as text: a value starting with "="
stays what it says and never becomes a formula. The file is built in memory
and never saved on disk.
"""

import io

from openpyxl import Workbook
from openpyxl.worksheet.worksheet import Worksheet


def write_row(sheet: Worksheet, row_number: int, values: list) -> None:
    """Write one row; text is marked as text, so a name starting with "=" never becomes a formula."""
    for column_number, value in enumerate(values, start=1):
        cell = sheet.cell(row=row_number, column=column_number, value=value)
        if isinstance(value, str):
            cell.data_type = "s"


def workbook_bytes(workbook: Workbook) -> bytes:
    """Return the workbook as the bytes of an .xlsx file, built in memory."""
    file_in_memory = io.BytesIO()
    workbook.save(file_in_memory)
    return file_in_memory.getvalue()
