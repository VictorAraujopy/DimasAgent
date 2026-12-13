"""Invented files for the tests: real, tiny PDFs built here with the text each test needs."""

# Object 1 is the catalog, 2 the page list, 3 the font; then each page takes two: the page and its drawing.
FONT_OBJECT_NUMBER = 3


def pdf_with_pages(*page_texts: str) -> bytes:
    """Build a real PDF with one page per text, in Helvetica; an empty text makes a page with nothing written."""
    page_numbers = [FONT_OBJECT_NUMBER + 1 + 2 * index for index in range(len(page_texts))]
    page_references = " ".join(f"{page_number} 0 R" for page_number in page_numbers)
    pdf_objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{page_references}] /Count {len(page_texts)} >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    for page_number, page_text in zip(page_numbers, page_texts, strict=True):
        pdf_objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {page_number + 1} 0 R "
            f"/Resources << /Font << /F1 {FONT_OBJECT_NUMBER} 0 R >> >> >>"
        )
        pdf_objects.append(drawing_of(page_text))
    return pdf_file_from(pdf_objects)


def drawing_of(page_text: str) -> str:
    """Return a page's drawing: each line of its text below the one before; an empty text draws nothing."""
    drawing = ""
    if page_text:
        shown_lines = " 0 -14 Td ".join(f"({line}) Tj" for line in page_text.split("\n"))
        drawing = f"BT /F1 12 Tf 72 720 Td {shown_lines} ET"
    return f"<< /Length {len(drawing)} >>\nstream\n{drawing}\nendstream"


def pdf_file_from(pdf_objects: list[str]) -> bytes:
    """Write the objects as a PDF file, ending with the table of where each object starts, which readers need."""
    pdf_text = "%PDF-1.4\n"
    object_offsets: list[int] = []
    for object_number, pdf_object in enumerate(pdf_objects, start=1):
        object_offsets.append(len(pdf_text))
        pdf_text += f"{object_number} 0 obj\n{pdf_object}\nendobj\n"
    table_offset = len(pdf_text)
    pdf_text += f"xref\n0 {len(pdf_objects) + 1}\n0000000000 65535 f \n"
    for object_offset in object_offsets:
        pdf_text += f"{object_offset:010d} 00000 n \n"
    pdf_text += f"trailer\n<< /Size {len(pdf_objects) + 1} /Root 1 0 R >>\nstartxref\n{table_offset}\n%%EOF\n"
    # ASCII only, so each character is one byte and the offsets above are byte offsets.
    return pdf_text.encode("ascii")
