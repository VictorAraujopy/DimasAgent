"""Tests for matching typed words against product names, the way a store clerk would."""

from dimasagent.bling.text_search import matches, words_of


def product_matches(query: str, product_name: str) -> bool:
    """Tell whether the query matches the product name."""
    return matches(words_of(query), words_of(product_name))


def test_words_lose_accents_case_and_punctuation() -> None:
    """Accents and case are dropped (PÓLOS is polos), and a code splits at its dash."""
    assert words_of("DISJUNTOR 2 PÓLOS SD-D62C32") == ["disjuntor", "2", "polos", "sd", "d62c32"]


def test_words_can_come_in_any_order() -> None:
    """The person does not have to know the order of the catalog name."""
    assert product_matches("20a disjuntor", "DISJUNTOR 1P 20A C")


def test_a_typed_word_may_be_the_start_of_a_word() -> None:
    """The start of a word is enough, so typing disj finds DISJUNTOR."""
    assert product_matches("disj 20a", "DISJUNTOR 1P 20A C")


def test_a_typed_word_must_start_a_word_not_sit_inside_one() -> None:
    """Typing 20a must not find a 120A breaker."""
    assert not product_matches("disjuntor 20a", "DISJUNTOR 3P 120A")


def test_every_typed_word_must_be_found() -> None:
    """A word the product does not have rules it out."""
    assert not product_matches("fita isolante azul", "FITA ISOLANTE VERDE 10MT")


def test_decimal_comma_and_point_match_each_other() -> None:
    """Typing 3.6l finds 3,6L: punctuation only splits words."""
    assert product_matches("tinta 3.6l", "TINTA ESMALTE AZUL 3,6L")
