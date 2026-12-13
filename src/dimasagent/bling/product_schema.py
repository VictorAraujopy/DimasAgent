"""Shape of the product data the agent reads from Bling.

Purchase data (cost price, purchase price, supplier) is left out on purpose:
the store team talks to the bot, and cost and margin are the owner's call.
"""

from decimal import Decimal

from pydantic import BaseModel, ConfigDict


class ProductSummary(BaseModel):
    """One product as Bling's product list shows it: enough to answer "do you have it, for how much"."""

    model_config = ConfigDict(frozen=True)

    product_id: int
    name: str
    code: str
    price: Decimal
    # Physical stock minus what is reserved; zero or negative means nothing to sell now.
    available_stock: Decimal


class ProductDetails(BaseModel):
    """Everything about one product the store team may ask, except purchase data."""

    model_config = ConfigDict(frozen=True)

    product_id: int
    name: str
    code: str
    price: Decimal
    unit: str
    brand: str
    barcode: str
    short_description: str
    extra_description: str
    ncm: str
    available_stock: Decimal
    physical_stock: Decimal
    minimum_stock: Decimal
    stock_location: str
    active: bool
