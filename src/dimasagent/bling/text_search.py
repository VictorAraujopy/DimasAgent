"""Match the words a person types against a product, the way a store clerk would.

Every typed word must start some word of the product, in any order, ignoring
accents, case and punctuation: "disj 20a" matches "DISJUNTOR 1P 20A C", and
"3.6l" matches "3,6L". Starting a word, not just appearing in it, keeps "20a"
from matching "120A". Punctuation splits words, so a code like "SD-D62C32"
is found by "d62c32" too.
"""

import re
import unicodedata

WORD_PATTERN = re.compile(r"[a-z0-9]+")


def words_of(text: str) -> list[str]:
    """Split a text into lowercase words without accents, breaking at any punctuation."""
    decomposed_text = unicodedata.normalize("NFKD", text)
    # NFKD writes "Ó" as "O" plus an accent mark; dropping non-ASCII drops the mark.
    ascii_text = decomposed_text.encode("ascii", "ignore").decode("ascii")
    return WORD_PATTERN.findall(ascii_text.casefold())


def matches(typed_words: list[str], product_words: list[str]) -> bool:
    """Tell whether every typed word starts some word of the product."""
    return all(starts_some_word(typed_word, product_words) for typed_word in typed_words)


def starts_some_word(typed_word: str, product_words: list[str]) -> bool:
    """Tell whether the typed word is the start of at least one of the product's words."""
    return any(product_word.startswith(typed_word) for product_word in product_words)
