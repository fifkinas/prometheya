"""«ДЛ-1a» (P-159 D1): the one matcher every duplicate question goes through.

The names below are invented. The SHAPES are the plant's own (P-157): all four
pairs the two registrars made were «two words» against «three words» with a
differently spelt given name, and the exact `lower(full_name)` check passed
every one of them.
"""

import pytest

from core.person_match import name_key, similarity, surname_key, tokens


@pytest.mark.parametrize(
    ("short", "full"),
    [
        # The four shapes of P-157, with invented people.
        ("Коваленко Олександр", "Коваленко Олесандр Петрович"),
        ("Гнатюк Наталя", "Гнатюк Наталія Іванівна"),
        ("Шевчук Юрій", "Шевчук Юрий Васильович"),
        ("Дорошенко Аліна", "Дорошенко Альона Миколаївна"),
    ],
)
def test_the_plants_four_shapes_are_likely_the_same_person(short, full):
    assert similarity(short, full) == "likely"
    assert similarity(full, short) == "likely"


def test_the_same_words_in_any_order_are_the_same_name():
    assert similarity("Петренко Іван Олегович", "Іван Олегович Петренко") == "same"
    assert similarity("Петренко Іван", "Іван Петренко") == "same"


def test_case_and_spaces_do_not_count():
    assert similarity("ПЕТРЕНКО   іван", "Петренко Іван") == "same"
    assert name_key("  Петренко \t Іван ") == "петренко іван"


@pytest.mark.parametrize("apostrophe", ["'", "’", "ʼ", "`", "´", "‘"])
def test_every_apostrophe_is_one_apostrophe(apostrophe):
    assert similarity(f"Мар{apostrophe}яненко Дар{apostrophe}я", "Марʼяненко Дарʼя") == "same"
    assert name_key(f"Дар{apostrophe}я") == "даря"


@pytest.mark.parametrize("hyphen", ["-", "‐", "‑", "–", "—", "−"])
def test_every_hyphen_is_dropped(hyphen):
    assert similarity(f"Петренко{hyphen}Коваль Ольга", "ПетренкоКоваль Ольга") == "same"


def test_a_latin_look_alike_inside_a_cyrillic_word_is_the_cyrillic_letter():
    # «Іван» with a Latin «I», «Петренко» with a Latin «e» twice and a Latin «o».
    latin_mixed = "Пeтрeнкo Iван"
    assert latin_mixed != "Петренко Іван"
    assert similarity(latin_mixed, "Петренко Іван") == "same"
    assert tokens("Тaрас") == tokens("Тарас")


def test_a_wholly_latin_word_is_left_latin():
    # No Cyrillic letter in it: it was meant to be Latin, folding it would invent a match.
    assert tokens("Smith Anna") == ("smith", "anna")
    assert similarity("Smith Anna", "Сміт Анна") is None


def test_a_surname_one_letter_off_is_likely_only_when_both_are_long():
    assert similarity("Іваненко Петро", "Іваненка Петро Іванович") == "likely"
    assert similarity("Бойко Марія", "Бойка Марія") == "likely"
    # Four letters: one letter is another family, not a typo.
    assert similarity("Лиса Ганна", "Лис Ганна") is None


def test_different_given_initials_are_not_a_match():
    assert similarity("Петренко Іван", "Петренко Олег") is None


def test_different_patronymic_initials_are_not_a_match():
    # Brothers: same surname, same given initial, fathers' names apart.
    assert similarity("Петренко Іван Олегович", "Петренко Ігор Миколайович") is None


def test_one_side_without_a_patronymic_is_enough():
    assert similarity("Петренко Ігор", "Петренко Іван Миколайович") == "likely"


def test_the_given_name_typed_first_is_still_likely():
    assert similarity("Іван Петренко", "Петренко Іванна Олегівна") == "likely"


def test_a_father_and_son_with_one_full_name_are_the_same_name():
    # The matcher cannot tell them apart -- which is why the answer is a warning
    # with «Це інша людина», never a block.
    assert similarity("Ткаченко Олег Петрович", "Ткаченко Олег Петрович") == "same"


def test_empty_and_one_word_names():
    assert similarity("", "Петренко Іван") is None
    assert similarity(None, None) is None
    assert similarity("Петренко", "Петренко Іван") is None
    assert surname_key("Петренко Іван") == "петренко"
    assert surname_key("") == ""
