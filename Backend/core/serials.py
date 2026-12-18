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

**Two forms of one number («З-12», 31.10.2026, owner card «В-52 ★ a»).** The
machine keeps the ten digits: the column, the CHECK, the QR payload, the wedge
path, every scan pattern. A person reads and types the short form, the same
number without its leading zeros — «№ 2808» for `0000002808`. That is safe
because Luhn is invariant to leading zeros (a zero doubled is still zero), so
the check digit of `000000280` is the check digit of `280`: «2808» carries its
own check digit, and a typed «2808» left-padded to ten is checked exactly as
the ten digits are. `short_serial` and `pad_serial` are the two directions;
`serial_for_people` is the short form as a person reads it. Their twin on the
screen is `Frontend/src/lib/serial.ts`.
"""

from __future__ import annotations

import re

# The text is the contract, frozen alongside the CHECK in the «З-1» migration and
# the station's input pattern. Matched with `fullmatch`, never `match`: `$`
# also matches before a trailing newline, and a newline is exactly what a wedge
# scanner sends after the digits.
SERIAL_RE = re.compile(r"^[0-9]{10}$")

SERIAL_BODY_DIGITS = 9
SERIAL_DIGITS = SERIAL_BODY_DIGITS + 1
SERIAL_MAX = 999_999_999

# The diagnostic label's number (`printer_service.TEST_UNIT_SERIAL`): ten zeros
# have no short form, and it keeps its ten digits wherever it is shown.
ALL_ZERO_SERIAL = "0" * SERIAL_DIGITS

# What a person may type for a pack: one to ten ASCII digits once spaces and a
# leading «№» are gone.
_TYPED_RE = re.compile(r"[0-9]{1,10}")

# The two refusals of a typed number, in the words the screens already show.
# Here rather than in the services so `pad_serial` can raise them; the services
# re-export them under the names their tests import.
NOT_A_SERIAL = "Серійний номер - це десять цифр з етикетки виробу."
BAD_CHECK_DIGIT = (
    "Номер {serial} не пройшов перевірку контрольної цифри. "
    "Відскануйте етикетку ще раз або введіть номер уважно."
)


class SerialRefusedError(ValueError):
    """A typed pack number that is not one, with the sentence a person reads."""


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


def short_serial(serial: str) -> str:
    """The ten digits without their leading zeros: `0000002808` → `2808`.

    Only a real serial has a short form. Ten zeros would shorten to nothing, and
    nothing is never minted (the counter starts at 1), so it raises rather than
    hand a screen an empty number.
    """
    if not SERIAL_RE.fullmatch(serial):
        raise ValueError(f"not a unit serial: {serial!r}")
    short = serial.lstrip("0")
    if not short:
        raise ValueError("an all-zero serial has no short form")
    return short


def serial_for_people(serial: str) -> str:
    """The number as a person reads it: «№ 2808», a non-breaking space after «№».

    Ten zeros (the diagnostic label) and anything that is not a serial are
    returned as they are: there is no short form to show.
    """
    if serial == ALL_ZERO_SERIAL or not SERIAL_RE.fullmatch(serial):
        return serial
    return f"№\u00a0{short_serial(serial)}"


def pad_serial(typed: str) -> str:
    """The ten digits a typed number names: «2808», «№ 2808» or `0000002808` → `0000002808`.

    Spaces anywhere (a person groups digits, a phone adds them) and one leading
    «№» are dropped; what is left must be one to ten ASCII digits, left-padded
    with zeros to ten and then checked exactly as a scanned serial is. Never on
    the scan route: a wedge read that lost digits must stay a malformed read,
    not be padded into another pack's number.
    """
    text = re.sub(r"\s+", "", typed or "")
    if text.startswith("№"):
        text = text[1:]
    if not _TYPED_RE.fullmatch(text):
        raise SerialRefusedError(NOT_A_SERIAL)
    serial = text.zfill(SERIAL_DIGITS)
    if not serial_is_wellformed(serial):
        raise SerialRefusedError(BAD_CHECK_DIGIT.format(serial=text))
    return serial
