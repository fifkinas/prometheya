"""The unit serial: nine digits of a counter and one Luhn check digit («З-2»).

Pure functions, no database. What they have to hold: every minted number is ten
ASCII digits whose last digit checks; one mistyped digit never produces another
valid serial (the typed fallback for a scuffed label must not land on a real
pack); and the counter's edges raise instead of wrapping into a number some
other battery already carries.
"""

import pytest

from core.serials import (
    BAD_CHECK_DIGIT,
    NOT_A_SERIAL,
    SERIAL_RE,
    SerialRefusedError,
    luhn_digit,
    mint_serial,
    pad_serial,
    serial_for_people,
    serial_is_wellformed,
    short_serial,
)


@pytest.mark.parametrize("n", [1, 2, 9, 10, 12_345, 424_242, 999_999_998, 999_999_999])
def test_a_minted_serial_is_ten_digits_with_a_valid_check_digit(n):
    serial = mint_serial(n)

    assert SERIAL_RE.fullmatch(serial)
    assert serial[:9] == f"{n:09d}"
    assert serial_is_wellformed(serial)


def test_the_check_digit_is_textbook_luhn():
    # 79927398713 is the worked example every Luhn description uses.
    assert luhn_digit("7992739871") == "3"
    assert mint_serial(1) == "0000000018"


@pytest.mark.parametrize("n", [1, 424_242, 123_456_789, 999_999_999])
def test_every_single_digit_substitution_fails_the_check(n):
    serial = mint_serial(n)
    for position in range(10):
        for digit in "0123456789":
            if digit == serial[position]:
                continue
            typo = serial[:position] + digit + serial[position + 1 :]
            assert not serial_is_wellformed(typo), (serial, typo)


@pytest.mark.parametrize("n", [0, -1, 1_000_000_000])
def test_the_counter_boundaries_raise(n):
    with pytest.raises(ValueError):
        mint_serial(n)


def test_two_counter_values_never_share_a_serial():
    # Two stations minting at once get two different `nextval`s; this is the
    # half of «two concurrent mints differ» that lives here — the body IS the
    # counter, so distinct counters cannot collide.
    serials = {mint_serial(n) for n in range(1, 5001)}
    assert len(serials) == 5000


@pytest.mark.parametrize(
    "text",
    [
        "",
        "000000001",  # nine digits
        "00000000180",  # eleven
        "000000001a",
        " 0000000018",
        "0000000018\n",  # `$` would match before this newline; fullmatch does not
        "٠" * 9 + "8",  # Arabic-Indic digits pass `\d`, not `[0-9]`
        "0000000017",  # right shape, wrong check digit
    ],
)
def test_text_that_is_not_a_serial_is_refused(text):
    assert not serial_is_wellformed(text)


def test_luhn_refuses_anything_but_ascii_digits():
    with pytest.raises(ValueError):
        luhn_digit("12a")
    with pytest.raises(ValueError):
        luhn_digit("")


# --- «З-12»: the short form a person reads and types -------------------------


@pytest.mark.parametrize("n", [1, 2, 9, 10, 28, 101, 280, 12_345, 424_242, 99_999_999, 999_999_999])
def test_luhn_ignores_leading_zeros_so_the_short_form_carries_its_check_digit(n):
    # A zero doubled is still zero: the check digit of `000000280` is the one
    # of `280`, which is why «2808» needs no padding to be checked.
    serial = mint_serial(n)
    assert luhn_digit(str(n)) == serial[-1]
    assert serial_is_wellformed(pad_serial(short_serial(serial)))
    assert pad_serial(short_serial(serial)) == serial


def test_the_short_form_drops_the_leading_zeros_and_nothing_else():
    assert short_serial("0000002808") == "2808"
    assert short_serial("1000000006") == "1000000006"
    assert short_serial(mint_serial(1)) == "18"
    with pytest.raises(ValueError):
        short_serial("0000000000")  # the diagnostic label: no short form
    with pytest.raises(ValueError):
        short_serial("2808")


def test_a_person_reads_the_number_after_a_sign_and_a_non_breaking_space():
    assert serial_for_people("0000002808") == "№\u00a02808"
    # The diagnostic label and anything that is not a serial stay as read.
    assert serial_for_people("0000000000") == "0000000000"
    assert serial_for_people("12ab") == "12ab"


@pytest.mark.parametrize(
    "typed", ["2808", "№ 2808", "№2808", " 28 08 ", "№\u00a02808", "0000002808", "002808"]
)
def test_a_typed_short_number_is_padded_to_the_ten_digits(typed):
    assert pad_serial(typed) == "0000002808"


@pytest.mark.parametrize(
    "typed",
    [
        "",
        "№",
        "12345678901",  # eleven digits
        "28a8",
        "2808№",
        "№№2808",
        "٢٨٠٨",  # Arabic-Indic digits are not the label's
        "-2808",
    ],
)
def test_text_that_is_not_a_typed_number_is_refused_in_the_existing_sentence(typed):
    with pytest.raises(SerialRefusedError) as refused:
        pad_serial(typed)
    assert str(refused.value) == NOT_A_SERIAL


def test_a_typed_number_with_a_wrong_check_digit_is_refused_by_name():
    with pytest.raises(SerialRefusedError) as refused:
        pad_serial("№ 2809")
    assert str(refused.value) == BAD_CHECK_DIGIT.format(serial="2809")
