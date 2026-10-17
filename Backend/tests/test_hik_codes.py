"""The portal's identifier and the two-word name («ХК-1», `core/hik_codes.py`).

Pure arithmetic, no database: the reconciler, the dry run and the card all lean
on these, and a code the sync writes that the adoption cannot read back would be
the duplicate person the linking pass exists to prevent.
"""

import re
from pathlib import Path

import pytest

from core import hik_codes

MIGRATION = (
    Path(__file__).resolve().parents[1] / "alembic" / "versions" / "d7c3a9e5f182_hik_connect.py"
)


# ---- the identifier --------------------------------------------------------


def test_code_is_e_and_the_id_padded_to_seven_digits():
    assert hik_codes.code_for(1) == "E0000001"
    assert hik_codes.code_for(123) == "E0000123"
    assert hik_codes.code_for(9_999_999) == "E9999999"


@pytest.mark.parametrize("worker_id", [0, -5])
def test_code_refuses_an_id_that_names_nobody(worker_id):
    with pytest.raises(ValueError):
        hik_codes.code_for(worker_id)


@pytest.mark.parametrize("worker_id", [1, 42, 123, 9001, 9_999_999])
def test_every_code_the_sync_writes_reads_back_to_its_worker(worker_id):
    code = hik_codes.code_for(worker_id)
    assert hik_codes.HIK_CODE_PATTERN.match(code)
    assert hik_codes.worker_id_of(code) == worker_id


@pytest.mark.parametrize(
    "code",
    [
        "Prs0000001",  # the portal's own numbering
        "E000012",  # six digits
        "E00000123",  # eight digits
        "e0000123",  # lower case
        "X0000123",
        "E000012a",
        "E٠٠٠٠١٢٣",  # Arabic-Indic digits: \d would take them, the pattern does not
        "",
        "E0000000",  # zero names nobody
    ],
)
def test_any_other_code_names_no_worker(code):
    assert hik_codes.worker_id_of(code) is None


def test_surrounding_spaces_from_a_spreadsheet_do_not_hide_the_worker():
    assert hik_codes.worker_id_of("  E0000123 ") == 123


# ---- the name: surname and given name, the patronymic dropped (amendment E) --


def test_two_words_are_surname_and_given_name():
    assert hik_codes.split_name("Петренко Олена") == ("Петренко", "Олена")


def test_the_patronymic_stays_out_of_the_portal():
    assert hik_codes.split_name("Коваленко Михайло Михайлович") == ("Коваленко", "Михайло")


def test_a_double_surname_is_one_word():
    assert hik_codes.split_name("Сидоренко-Білий Іван Петрович") == ("Сидоренко-Білий", "Іван")


def test_extra_spaces_are_collapsed_as_registration_does():
    assert hik_codes.split_name("  Шевченко   Тарас \t Григорович ") == ("Шевченко", "Тарас")


def test_a_legacy_single_word_goes_whole_into_the_given_name():
    assert hik_codes.split_name("Тарас") == ("", "Тарас")


def test_an_empty_name_gives_two_empty_halves():
    assert hik_codes.split_name("") == ("", "")
    assert hik_codes.split_name("   ") == ("", "")


def test_the_stored_name_is_the_two_words_the_portal_holds():
    assert hik_codes.joined("Шевченко", "Тарас") == "Шевченко Тарас"
    assert hik_codes.joined("", "Тарас") == "Тарас"
    assert hik_codes.joined(" Шевченко ", "") == "Шевченко"


# ---- the states ------------------------------------------------------------


def test_the_seven_states_match_the_migrations_check():
    """`ck_hik_persons_status` is frozen in d7c3a9e5f182; the code's copy may not drift."""
    text = MIGRATION.read_text(encoding="utf-8")
    match = re.search(r'STATUS_CHECK = \(\s*"status IN \(([^)]*)\)"', text)
    assert match, "STATUS_CHECK not found in the migration"
    frozen = tuple(re.findall(r"'([a-z]+)'", match.group(1)))
    assert frozen == hik_codes.STATUSES
    assert len(set(hik_codes.STATUSES)) == 7
