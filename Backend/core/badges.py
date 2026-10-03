"""The badge's code: what the QR carries, how a scan is read, what is stored («Т-1»).

A badge is the credential the plant never had (Batch «Т», 27.09.2026): a QR
on a sticker that, scanned at a table, seats the person and opens their
cabinet on that table's screen. The payroll number cannot be it -- it is
printed on every pack the person makes. So the badge carries a random code
that exists on paper and, as a hash, in `worker_badges.token_hash`, and
nowhere else.

**Digits, not the plan's `PMB.<token>`** (decided when it was built,
03.10.2026). Three reasons, each about the floor rather than taste:

- A wedge scanner types what it reads as key presses, and the letters come
  out in whatever keyboard layout the screen has active. A Ukrainian layout
  turns «PMB.» into «ЗЬИю»; digits are the same keys in every layout.
- Digits are the QR mode the unit label already prints in (`QR_MODE`,
  numeric), so the printer verdict of «З-0» for the unit label covers the
  badge too, and the native `W` command's least certain field is not asked a
  second question.
- 25 digits fit a version 1 symbol (21 x 21 at error correction M), which on
  the 30 x 20 roll leaves room for the name under it with the full quiet zone.

Twenty-five random digits are 83 bits -- unguessable through a route that
answers thirty tries per ten minutes per address (`station_badge`), and past
an offline search of a stolen hash table. A unit serial is exactly ten digits, so a badge is never read as a
pack and a pack never as a badge: the length is the classifier.

sha256 rather than bcrypt: a password is a short human secret and needs the
slow hash; this is 83 bits of randomness, and the scan route must answer a
table in milliseconds.
"""

import hashlib
import re
import secrets

BADGE_DIGITS = 25
_BADGE_RE = re.compile(rf"[0-9]{{{BADGE_DIGITS}}}")


def new_badge_code() -> str:
    """A fresh badge code: BADGE_DIGITS random digits, leading zeros kept."""
    return f"{secrets.randbelow(10**BADGE_DIGITS):0{BADGE_DIGITS}d}"


def badge_code_from_scan(text: str | None) -> str | None:
    """The badge code in what a scanner typed, or None when it is not one.

    Surrounding blanks are a scanner's habit (a trailing Enter, a space some
    models prepend) and are dropped; anything else in the string means it is
    not a badge.
    """
    candidate = (text or "").strip()
    return candidate if _BADGE_RE.fullmatch(candidate) else None


def badge_hash(code: str) -> str:
    """What `worker_badges.token_hash` holds for `code`: 64 hex characters."""
    return hashlib.sha256(code.encode("ascii")).hexdigest()
