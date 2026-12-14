"""Write numbers, money, CNPJs and dates the way the Bling proposal and Brazilians write them: 2.894,00 and 06/11/2026."""

from datetime import date
from decimal import Decimal

# Python writes 2,894.00; Brazil writes 2.894,00: the two separators swap places.
US_TO_BRAZILIAN_SEPARATORS = str.maketrans(",.", ".,")
CNPJ_DIGIT_COUNT = 14


def decimal_br(value: Decimal | int) -> str:
    """Write a number with two decimals, dots between thousands and a comma before the decimals: 2.894,00."""
    us_style = f"{value:,.2f}"
    return us_style.translate(US_TO_BRAZILIAN_SEPARATORS)


def money_br(amount: Decimal) -> str:
    """Write an amount of money with its currency: R$ 2.894,00."""
    return f"R$ {decimal_br(amount)}"


def plain_number_br(value: Decimal) -> str:
    """Write a number with no thousands dots and decimals only when it has them: 2094, or 3,5."""
    if value == value.to_integral_value():
        return str(int(value))
    without_trailing_zeros = format(value.normalize(), "f")
    return without_trailing_zeros.replace(".", ",")


def cnpj_br(cnpj: str) -> str:
    """Write a CNPJ as 12.345.678/0001-90; anything that is not 14 digits is left as the customer wrote it."""
    digits = "".join(character for character in cnpj if character.isdigit())
    if len(digits) != CNPJ_DIGIT_COUNT:
        return cnpj
    return f"{digits[:2]}.{digits[2:5]}.{digits[5:8]}/{digits[8:12]}-{digits[12:]}"


def date_br(day: date) -> str:
    """Write a date as day/month/year: 06/11/2026."""
    return day.strftime("%d/%m/%Y")
