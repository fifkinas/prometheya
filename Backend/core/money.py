"""«4 320 ₴» — money in the server's sentences, written the way every screen writes it.

«Ж-1d» (owner, 03.10.2026): one money format for the whole site — the sign after
the number, thousands grouped, kopecks only when there are any. The frontend's
`Frontend/src/lib/money.ts` is the twin of this module; the payout line a person
reads in their journal sits on the same screen as the formatted tiles, and «4320 ₴»
beside «4 320 ₴» read as two different sums.

Every space inside a sum is a hard one (U+00A0), so a Telegram message or a
journal line never wraps between «4» and «320» or leaves the sign alone on the
next line. Negative sums take a true minus (U+2212).

Decimal in, never a float: the payroll columns are Numeric, and a float of a
kopeck is how a fortnight's total ends a kopeck away from the sum of its days.
An int or a float is accepted at the edge and converted through `str` so 37.5
stays 37.50 and 0.1 + 0.2 reads as the 0,30 a person would write.

Spreadsheet cells are not sentences: `director_salary` writes numbers with their
own `num_format`, and the label printer's font has no «₴» (`label_render`
swaps it for «грн»). Neither goes through here.
"""

from decimal import ROUND_HALF_UP, Decimal

NBSP = "\u00a0"
MINUS = "\u2212"

# The unit of an hourly rate, beside a number or in a column header.
PER_HOUR = "₴/год"

_KOPECK = Decimal("0.01")


def _as_decimal(amount: Decimal | int | float) -> Decimal:
    if isinstance(amount, Decimal):
        return amount
    return Decimal(str(amount))


def _digits(amount: Decimal | int | float) -> str:
    """«4 320», «37,50», and a true minus before a negative — the number without the sign."""
    value = _as_decimal(amount).quantize(_KOPECK, rounding=ROUND_HALF_UP)
    negative = value < 0
    whole, _, kopecks = f"{abs(value):.2f}".partition(".")
    grouped = f"{int(whole):,}".replace(",", NBSP)
    body = grouped if kopecks == "00" else f"{grouped},{kopecks}"
    return f"{MINUS}{body}" if negative else body


def hryvnia(amount: Decimal | int | float) -> str:
    """«4 320 ₴» / «37,50 ₴» — a sum inside a sentence."""
    return f"{_digits(amount)}{NBSP}₴"


def per_hour(amount: Decimal | int | float) -> str:
    """«180 ₴/год» — one hourly rate inside a sentence."""
    return f"{_digits(amount)}{NBSP}{PER_HOUR}"


def rate_pair(high: Decimal | int | float, low: Decimal | int | float) -> str:
    """«180 / 150 ₴/год» — the two hourly rates side by side, one sign for both."""
    return f"{_digits(high)}{NBSP}/{NBSP}{_digits(low)}{NBSP}{PER_HOUR}"
