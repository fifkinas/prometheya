"""The ten-digit number on every battery the plant assembles («З-2», 11.09.2026).

Nine digits of a counter and one Luhn check digit. Pure: no session, no
sequence, no label — the counter is `battery_unit_serial_seq` in Postgres and
whoever calls `nextval` hands the number here.

**Why a check digit at all.** The QR is what gets scanned, and the wedge
scanner types the bare ten digits into the page (owner decision: no URL, no
prefix). The check digit is for the other path — a label too scuffed to read,
its number typed by hand. Luhn catches every single-digit substitution and
most swaps of two neighbours, so one wrong digit is refused with a sentence
instead of landing on another real pack and crediting somebody for it.

**Why zero-padded, not variable length.** A fixed width is what makes the
format checkable at all: `^[0-9]{10}$` is the CHECK on `battery_units.serial`,
the pattern on the scan payload and the one a station's input matches before it
submits. `[0-9]` rather than `\\d`, because `\\d` also matches Arabic-Indic and
full-width digits, and a phone keyboard can produce those.

Nothing is ever minted as 0: the sequence starts at 1, which is what leaves
`0000000000` free for the diagnostic label (`printer_service.TEST_UNIT_SERIAL`).
"""

from __future__ import annotations

import re

# The text is the contract, frozen alongside the CHECK in the «З-1» migration and
# the station's input pattern. Matched with `fullmatch`, never `match`: `$`
# also matches before a trailing newline, and a newline is exactly what a wedge
# scanner sends after the digits.
SERIAL_RE = re.compile(r"^[0-9]{10}$")

SERIAL_BODY_DIGITS = 9
SERIAL_MAX = 999_999_999


def luhn_digit(body: str) -> str:
    """The Luhn check digit for a string of digits, as one character.

    Standard Luhn: counting from the rightmost digit of the body, every second
    digit starting with that one is doubled (the check digit will sit to its
    right), a doubled digit over 9 loses 9, and the check digit tops the sum up
    to a multiple of ten.
    """
    if not body or not body.isascii() or not body.isdigit():
        raise ValueError(f"luhn_digit needs ASCII digits, got {body!r}")
    total = 0
    for position, char in enumerate(reversed(body)):
        digit = int(char)
        if position % 2 == 0:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return str((10 - total % 10) % 10)


def mint_serial(n: int) -> str:
    """The serial for counter value `n`: nine zero-padded digits and the check digit.

    `n` comes from `nextval`, so 0 and negatives would be a bug upstream and
    anything past nine digits would need a tenth body digit the format has no
    room for — both raise rather than wrapping into a number another pack
    already carries.
    """
    if n < 1 or n > SERIAL_MAX:
        raise ValueError(f"serial counter out of range 1..{SERIAL_MAX}: {n}")
    body = f"{n:0{SERIAL_BODY_DIGITS}d}"
    return body + luhn_digit(body)


def serial_is_wellformed(text: str) -> bool:
    """Ten ASCII digits whose last one is the Luhn digit of the first nine."""
    if not SERIAL_RE.fullmatch(text):
        return False
    return luhn_digit(text[:-1]) == text[-1]
