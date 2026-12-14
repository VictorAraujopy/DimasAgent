"""Shape of the product data the agent reads from Bling and writes to it.

Purchase data (cost price, purchase price, supplier) is left out on purpose:
the store team talks to the bot, and cost and margin are the owner's call.
ProductFields are the fields Dimas may write: the plain ones of a simple
product. Variations, compositions, images, custom fields and the stock balance
stay in Bling's own screens.
"""

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

# Long enough for any description, short enough to keep what the LLM writes bounded.
MAX_TEXT_LENGTH = 4000
# GTIN/EAN codes have 8, 12, 13 or 14 digits; an empty text clears the field.
GTIN_PATTERN = r"^(\d{8}|\d{12,14})?$"
NCM_DIGITS = 8
CEST_DIGITS = 7
# Bling's "condicao" codes.
BLING_CONDITION_CODES = {"not_specified": 0, "new": 1, "used": 2}

type Condition = Literal["not_specified", "new", "used"]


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


class Dimensions(BaseModel):
    """Width, height and depth in centimeters, always the three together, so their unit never mixes in Bling."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    width_cm: Decimal = Field(ge=0)
    height_cm: Decimal = Field(ge=0)
    depth_cm: Decimal = Field(ge=0)


class ProductFields(BaseModel):
    """The fields of a simple product that Dimas may write; a field left as None is not touched."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=MAX_TEXT_LENGTH)
    code: str | None = Field(default=None, max_length=MAX_TEXT_LENGTH, description="The store's code (SKU).")
    price: Decimal | None = Field(default=None, ge=0, decimal_places=2, description="Sale price in reais, e.g. 12.9.")
    unit: str | None = Field(default=None, max_length=MAX_TEXT_LENGTH, description="Unit of sale, e.g. UN, M, CX, PC.")
    brand: str | None = Field(default=None, max_length=MAX_TEXT_LENGTH)
    barcode: str | None = Field(default=None, pattern=GTIN_PATTERN, description="GTIN/EAN; empty clears it.")
    package_barcode: str | None = Field(default=None, pattern=GTIN_PATTERN, description="GTIN of the package; empty clears it.")
    short_description: str | None = Field(default=None, max_length=MAX_TEXT_LENGTH)
    extra_description: str | None = Field(default=None, max_length=MAX_TEXT_LENGTH)
    notes: str | None = Field(default=None, max_length=MAX_TEXT_LENGTH, description="Internal notes.")
    net_weight_kg: Decimal | None = Field(default=None, ge=0)
    gross_weight_kg: Decimal | None = Field(default=None, ge=0)
    dimensions: Dimensions | None = None
    volumes: int | None = Field(default=None, ge=0, description="How many packages it ships in.")
    items_per_box: Decimal | None = Field(default=None, ge=0)
    minimum_stock: Decimal | None = Field(default=None, ge=0)
    maximum_stock: Decimal | None = Field(default=None, ge=0)
    stock_location: str | None = Field(default=None, max_length=MAX_TEXT_LENGTH, description="Where it is kept in the store.")
    ncm: str | None = Field(default=None, description="Fiscal NCM, 8 digits, dots allowed; empty clears it.")
    cest: str | None = Field(default=None, description="Fiscal CEST, 7 digits, dots allowed; empty clears it.")
    origin: int | None = Field(default=None, ge=0, le=8, description="ICMS origin code: 0 national ... 8.")
    condition: Condition | None = None
    free_shipping: bool | None = None

    @field_validator("ncm")
    @classmethod
    def ncm_digits(cls, ncm: str | None) -> str | None:
        """Accept the NCM with or without dots ("8536.20.00") and keep only its digits."""
        return fiscal_code_digits(ncm, NCM_DIGITS)

    @field_validator("cest")
    @classmethod
    def cest_digits(cls, cest: str | None) -> str | None:
        """Accept the CEST with or without dots ("12.345.67") and keep only its digits."""
        return fiscal_code_digits(cest, CEST_DIGITS)


class NewProduct(ProductFields):
    """A simple product to create; its name is the one field Bling demands."""

    name: str = Field(min_length=1, max_length=MAX_TEXT_LENGTH)


class CurrentProduct(BaseModel):
    """A product as Bling has it now: its id and every field Dimas may write."""

    model_config = ConfigDict(frozen=True)

    product_id: int
    fields: ProductFields


def fiscal_code_digits(code: str | None, digit_count: int) -> str | None:
    """Return the code without its dots, refusing one that is not empty and does not have digit_count digits."""
    if code is None:
        return None
    digits = code.replace(".", "").strip()
    if digits and (not digits.isdigit() or len(digits) != digit_count):
        raise ValueError(f"must have {digit_count} digits")
    return digits
