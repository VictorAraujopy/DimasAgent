"""The store's active products, kept in memory so a search can match any word of a name or code.

Bling's own name filter only matches the start of the whole name ("20A" or a
brand find nothing), so the catalog is read once (about 30 requests) and
searched here. It is read again when older than CATALOG_MAX_AGE, or right
after Dimas wrote a product, by the bot between two Telegram polls, never in
the middle of an answer. A search only finds products here and reads their
price and stock fresh from Bling; the stock list counts and lists with the
stock read along with the catalog.
"""

import logging
import time
from datetime import timedelta

from dimasagent.bling.product_reader import read_active_products
from dimasagent.bling.product_schema import ProductSummary
from dimasagent.bling.text_search import matches, words_of
from dimasagent.settings import BlingSettings

LOGGER = logging.getLogger(__name__)

# A product registered in Bling shows up in searches within this time.
CATALOG_MAX_AGE = timedelta(minutes=30)


class ProductCatalog:
    """Every active product, in name order, and when they were read from Bling."""

    def __init__(self, settings: BlingSettings) -> None:
        """Start empty: the products are read on the first refresh or search."""
        self.settings = settings
        self.products: list[ProductSummary] = []
        self.loaded_at: float | None = None
        self.outdated = False

    def refresh_if_old(self) -> None:
        """Read the products again when they were never read, are older than CATALOG_MAX_AGE or were marked outdated."""
        if self.loaded_at is not None and not self.outdated and self.age_in_seconds() < CATALOG_MAX_AGE.total_seconds():
            return
        self.load()

    def mark_outdated(self) -> None:
        """Have the next refresh read every product again, because one was just created, changed or deleted."""
        self.outdated = True

    def age_in_seconds(self) -> float:
        """Return how long ago the products were read."""
        return time.monotonic() - self.loaded_at

    def load(self) -> None:
        """Read every active product from Bling, sorted by name so similar products sit together."""
        products = read_active_products(self.settings)
        self.products = sorted(products, key=lambda product: product.name.casefold())
        self.loaded_at = time.monotonic()
        self.outdated = False
        LOGGER.info("product catalog read from Bling: %d active products", len(self.products))

    def every_product(self) -> list[ProductSummary]:
        """Return every active product in name order, reading them from Bling on the first use."""
        if self.loaded_at is None:
            self.load()
        return self.products

    def search(self, query: str) -> list[ProductSummary]:
        """Return every product whose name or code matches all words of the query, in name order."""
        typed_words = words_of(query)
        if not typed_words:
            return []
        return [product for product in self.every_product() if product_matches(typed_words, product)]


def product_matches(typed_words: list[str], product: ProductSummary) -> bool:
    """Tell whether every typed word starts a word of the product's name or code."""
    product_words = words_of(f"{product.name} {product.code}")
    return matches(typed_words, product_words)
