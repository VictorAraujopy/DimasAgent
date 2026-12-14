"""Tests for the catalog kept in memory: when it is read, and how it is searched."""

from decimal import Decimal

import pytest

from dimasagent.bling import product_catalog
from dimasagent.bling.product_catalog import CATALOG_MAX_AGE, ProductCatalog
from dimasagent.bling.product_schema import ProductSummary
from fake_settings import bling_settings


def product(product_id: int, name: str, code: str = "") -> ProductSummary:
    """An invented product with a price and stock that do not matter here."""
    return ProductSummary(product_id=product_id, name=name, code=code, price=Decimal("1"), available_stock=Decimal("1"))


class FakeBlingReads:
    """Stands in for read_active_products: returns invented products and counts the reads."""

    def __init__(self) -> None:
        self.read_count = 0

    def read(self, settings: object) -> list[ProductSummary]:
        """Count the read and return a small store, out of order."""
        self.read_count += 1
        return [product(3, "TOMADA 10A"), product(1, "disjuntor 1P 20A", code="DJ20"), product(2, "DISJUNTOR 2P 20A")]


@pytest.fixture
def bling_reads(monkeypatch: pytest.MonkeyPatch) -> FakeBlingReads:
    """Replace the reads from Bling with the fake store."""
    fake_reads = FakeBlingReads()
    monkeypatch.setattr(product_catalog, "read_active_products", fake_reads.read)
    return fake_reads


def test_the_first_search_reads_the_catalog_and_answers_in_name_order(bling_reads: FakeBlingReads) -> None:
    """Upper or lower case does not change the order of the results."""
    catalog = ProductCatalog(bling_settings())

    results = catalog.search("disjuntor")

    assert [found.product_id for found in results] == [1, 2]
    assert bling_reads.read_count == 1


def test_the_code_is_searched_too(bling_reads: FakeBlingReads) -> None:
    """A product can be found by its code alone."""
    catalog = ProductCatalog(bling_settings())

    assert [found.product_id for found in catalog.search("dj20")] == [1]


def test_a_query_without_words_finds_nothing(bling_reads: FakeBlingReads) -> None:
    """Punctuation alone is not a search."""
    catalog = ProductCatalog(bling_settings())

    assert catalog.search(" - ") == []


def test_every_product_reads_the_catalog_once_in_name_order(bling_reads: FakeBlingReads) -> None:
    """The stock list starts from here."""
    catalog = ProductCatalog(bling_settings())

    catalog.every_product()
    products = catalog.every_product()

    assert [listed.product_id for listed in products] == [1, 2, 3]
    assert bling_reads.read_count == 1


def test_a_fresh_catalog_is_not_read_again(bling_reads: FakeBlingReads) -> None:
    """Refreshing right after a read costs no request."""
    catalog = ProductCatalog(bling_settings())
    catalog.refresh_if_old()

    catalog.refresh_if_old()

    assert bling_reads.read_count == 1


def test_an_old_catalog_is_read_again(bling_reads: FakeBlingReads, monkeypatch: pytest.MonkeyPatch) -> None:
    """Past CATALOG_MAX_AGE the next refresh reads Bling again."""
    clock = {"now": 1000.0}
    monkeypatch.setattr(product_catalog.time, "monotonic", lambda: clock["now"])
    catalog = ProductCatalog(bling_settings())
    catalog.refresh_if_old()

    clock["now"] += CATALOG_MAX_AGE.total_seconds() + 1
    catalog.refresh_if_old()

    assert bling_reads.read_count == 2


def test_a_catalog_marked_outdated_is_read_again_at_the_next_refresh(bling_reads: FakeBlingReads) -> None:
    """After a product is written, the next refresh reads Bling even though the catalog is fresh."""
    catalog = ProductCatalog(bling_settings())
    catalog.refresh_if_old()

    catalog.mark_outdated()
    catalog.refresh_if_old()
    catalog.refresh_if_old()

    assert bling_reads.read_count == 2
