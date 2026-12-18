"""Pure: whether two typed names are the same person, or probably are («ДЛ-1a», P-159 D1).

The plant met the problem before this module did (P-157/P-158): two registrars
entered the same four trainees four hours apart, and the exact `lower(full_name)`
check passed every one of them, because each pair was «two words» against
«three words» with the given name spelt differently — «Коваленко Олександр»
beside «Коваленко Олесандр Петрович». Two days of timesheets went out with 72
person-hours on cards that should not have existed.

So the comparison works on a KEY, not on the string as typed:

- Unicode NFKC and `casefold()`, so case and compatibility forms do not count;
- every spelling of the apostrophe (' ’ ʼ ` ´ ‘ ʹ ′) and of the hyphen is
  dropped, and so is a stress mark, so «Мар'яна», «Марʼяна» and «Мар’яна» are
  one name and «Петренко-Коваль» is one surname;
- inner whitespace collapses;
- inside a token that holds at least one Cyrillic letter, a Latin look-alike
  («a», «i», «o», «Т» typed on the wrong layout) becomes the Cyrillic letter
  it imitates. A token with no Cyrillic in it is left alone — it was meant to
  be Latin, and folding it would invent a match.

`similarity` then answers `same` when the two keys hold the same words in any
order, `likely` when the surname matches (or is one letter off and both are at
least five letters long), the given names start with the same letter, and the
patronymics start with the same letter or one side has none — that last clause
is the plant's own lesson. Anything else is no answer at all: two people who
merely share a surname are ordinary on a floor of this size.

In Python rather than trigram similarity in SQL: 150 to 1 000 cards are compared
in milliseconds, and the rule stays readable in one place.
"""

from __future__ import annotations

import unicodedata
from typing import Literal

Similarity = Literal["same", "likely"]

# Every apostrophe a Ukrainian name is typed with: ASCII, the right single
# quotation mark, the modifier letter apostrophe (the orthographic one), the
# grave and acute accents, the left quotation mark, the modifier prime and the
# prime. Dropped before NFKC as well as after it: NFKC turns the acute accent
# into a space plus a combining mark, which would split the token in two.
_APOSTROPHES = "'’ʼ`´‘ʹ′"
# The hyphen and its look-alikes, the soft hyphen, and the combining acute
# (a stress mark somebody copied from a document). The en and em dash are
# spelled by code point: what people type is read here, while no string
# literal may carry either (tests/test_long_dashes.py).
_HYPHENS = "-‐‑‒―−­" + chr(0x2013) + chr(0x2014)
_DROPPED = str.maketrans("", "", _APOSTROPHES + _HYPHENS + "́")

# Latin letters that print like a Cyrillic one, in both cases — folded before
# casefold, because «B» looks like «В» and «b» looks like nothing.
_LOOK_ALIKES = str.maketrans(
    {
        "A": "А",
        "B": "В",
        "C": "С",
        "E": "Е",
        "H": "Н",
        "I": "І",
        "K": "К",
        "M": "М",
        "O": "О",
        "P": "Р",
        "T": "Т",
        "X": "Х",
        "Y": "У",
        "a": "а",
        "c": "с",
        "e": "е",
        "i": "і",
        "k": "к",
        "o": "о",
        "p": "р",
        "x": "х",
        "y": "у",
        "Ï": "Ї",
        "ï": "ї",
    }
)

# The fuzzy surname rule needs a word long enough that one letter is a typo
# rather than another family: «Іваненко» / «Іваненка» yes, «Бойко» / «Бойка»
# yes, «Лис» / «Лиса» no.
_FUZZY_SURNAME_MIN = 5


def _has_cyrillic(token: str) -> bool:
    return any("Ѐ" <= ch <= "ӿ" for ch in token)


def tokens(raw: str | None) -> tuple[str, ...]:
    """The words of a name as the comparison reads them, in the order typed."""
    text = (raw or "").translate(_DROPPED)
    text = unicodedata.normalize("NFKC", text).translate(_DROPPED)
    words = []
    for word in text.split():
        if _has_cyrillic(word):
            word = word.translate(_LOOK_ALIKES)
        words.append(word.casefold())
    return tuple(words)


def name_key(raw: str | None) -> str:
    """The name folded for comparison: one string, words in the order typed."""
    return " ".join(tokens(raw))


def surname_key(raw: str | None) -> str:
    """The first word of the key — the surname as the plant writes names.

    What two registrars typing the same person at once are serialised on: the
    advisory lock in `services/similar_people.lock_name` is keyed by it.
    """
    words = tokens(raw)
    return words[0] if words else ""


def _one_edit_apart(a: str, b: str) -> bool:
    """True when one insertion, deletion or substitution turns `a` into `b`."""
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b, strict=True)) == 1
    short, long_ = (a, b) if len(a) < len(b) else (b, a)
    return any(long_[:i] + long_[i + 1 :] == short for i in range(len(long_)))


def _surnames_match(a: str, b: str) -> bool:
    if a == b:
        return True
    return len(a) >= _FUZZY_SURNAME_MIN and len(b) >= _FUZZY_SURNAME_MIN and _one_edit_apart(a, b)


def _likely(a: tuple[str, ...], b: tuple[str, ...]) -> bool:
    """Surname, given name and patronymic, read by position."""
    if len(a) < 2 or len(b) < 2:
        return False
    if not _surnames_match(a[0], b[0]):
        return False
    if a[1][0] != b[1][0]:
        return False
    patronymic_a = a[2] if len(a) > 2 else None
    patronymic_b = b[2] if len(b) > 2 else None
    # One side without a patronymic is the plant's own shape: «two words»
    # against «three words» (P-157).
    if patronymic_a is None or patronymic_b is None:
        return True
    return patronymic_a[0] == patronymic_b[0]


def similarity(a: str | None, b: str | None) -> Similarity | None:
    """`same`, `likely`, or None for two typed names.

    `likely` is also tried with the first two words of either side swapped —
    the given name typed first, «Іван Петренко» against
    «Петренко Іван Олегович» — because that is the order a hurried registrar
    types in. Either
    side, so the answer does not depend on which name is the new one.
    """
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return None
    if set(ta) == set(tb):
        return "same"
    if _likely(ta, tb) or _likely(_swapped(ta), tb) or _likely(ta, _swapped(tb)):
        return "likely"
    return None


def _swapped(words: tuple[str, ...]) -> tuple[str, ...]:
    """The first two words exchanged: a name typed given-name first."""
    if len(words) < 2:
        return words
    return (words[1], words[0], *words[2:])
