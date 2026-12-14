"""Print a quote to PDF: the Bling proposal layout in templates/, filled with the quote and the store's details.

Jinja2 fills the page and WeasyPrint prints it. Customer text (descriptions,
address) is escaped by Jinja2, so it shows as text and never becomes a tag.
WeasyPrint may only load data: URLs, which is how the logo comes inside the
page: printing a quote never reaches the network or the disk.
"""

import base64
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from weasyprint import CSS, HTML, URLFetcher

from dimasagent.quotes.brazilian_format import cnpj_br, date_br, decimal_br, plain_number_br
from dimasagent.quotes.quote_schema import Quote
from dimasagent.quotes.store_profile import StoreProfile

TEMPLATE_FOLDER = Path(__file__).parent / "templates"
PAGE_TEMPLATE_NAME = "quote.html"
STYLESHEET_PATH = TEMPLATE_FOLDER / "quote.css"
ALLOWED_URL_PROTOCOLS = ("data",)


def render_quote_pdf(quote: Quote, proposal_number: str, store_profile: StoreProfile) -> bytes:
    """Fill the proposal page with the quote, its number (AG-12, or AG-12 rev. 2) and the store's details, and print it to PDF."""
    page_html = quote_page_html(quote, proposal_number, store_profile)
    url_fetcher = URLFetcher(allowed_protocols=ALLOWED_URL_PROTOCOLS)
    stylesheet = CSS(string=STYLESHEET_PATH.read_text(), url_fetcher=url_fetcher)
    page = HTML(string=page_html, url_fetcher=url_fetcher)
    return page.write_pdf(stylesheets=[stylesheet])


def quote_page_html(quote: Quote, proposal_number: str, store_profile: StoreProfile) -> str:
    """Fill the proposal template, with the logo embedded in the page."""
    page_template = template_environment().get_template(PAGE_TEMPLATE_NAME)
    logo_base64 = base64.b64encode(store_profile.logo_png).decode("ascii")
    return page_template.render(
        quote=quote, proposal_number=proposal_number, store=store_profile, logo_base64=logo_base64
    )


def template_environment() -> Environment:
    """Set up Jinja2: templates from this folder, HTML escaping on, and the Brazilian formats as filters."""
    environment = Environment(
        loader=FileSystemLoader(TEMPLATE_FOLDER),
        autoescape=True,
        # A misspelled name in the template stops the render instead of printing a blank.
        undefined=StrictUndefined,
    )
    environment.filters["decimal_br"] = decimal_br
    environment.filters["plain_number_br"] = plain_number_br
    environment.filters["cnpj_br"] = cnpj_br
    environment.filters["date_br"] = date_br
    return environment
