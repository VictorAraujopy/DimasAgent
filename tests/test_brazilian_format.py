"""Tests for writing numbers, money, CNPJs and dates the Brazilian way."""

from datetime import date
from decimal import Decimal

from dimasagent.quotes.brazilian_format import cnpj_br, date_br, decimal_br, money_br, plain_number_br


def test_decimal_br_swaps_the_separators_and_keeps_two_decimals() -> None:
    assert decimal_br(Decimal("2894")) == "2.894,00"
    assert decimal_br(Decimal("0.23")) == "0,23"
    assert decimal_br(Decimal("1234567.5")) == "1.234.567,50"
    assert decimal_br(13) == "13,00"


def test_plain_number_br_shows_decimals_only_when_there_are_some() -> None:
    assert plain_number_br(Decimal("2094.00")) == "2094"
    assert plain_number_br(Decimal("12.50")) == "12,5"


def test_cnpj_br_formats_fourteen_digits_and_leaves_anything_else_alone() -> None:
    assert cnpj_br("12345678000190") == "12.345.678/0001-90"
    assert cnpj_br("12.345.678/0001-90") == "12.345.678/0001-90"
    assert cnpj_br("123") == "123"


def test_date_br_writes_day_month_year() -> None:
    assert date_br(date(2026, 11, 6)) == "06/11/2026"


def test_money_br_puts_the_currency_before_the_brazilian_number() -> None:
    assert money_br(Decimal("6115.63")) == "R$ 6.115,63"
    assert money_br(Decimal("0.5")) == "R$ 0,50"
