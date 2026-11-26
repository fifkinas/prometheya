"""Pure: what a new table on the hall's scheme is called and where it stands («Я-19»).

The one owner of three rules the scheme editor used to keep alone in
`Frontend/src/features/hall/hallCodes.ts`: the code a zone suggests for its
next table (`suggest_code`), the stage a zone's letter implies
(`LETTER_KINDS`), and the name a new table starts with (`default_label`). The
server creates every table since «Я-19» (plan P-161 D7), so the server owns
them; the frontend twin mirrors them for display only.

`free_cell` is where a table goes when nobody said: the first cell of the
zone, rows left to right, top to bottom, that overlaps nothing standing there.
No database here -- every function takes the scheme's items as a list.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import Any

# One cell of the owner's workbook, and what a drag lands on (`hallCodes.GRID`, `SNAP`).
GRID = 40
SNAP = 20

# A new table's box: two cells by one, a bench as it stands on the floor.
TABLE_W = 2 * GRID
TABLE_H = GRID

# The stage a zone's letter implies for a new table -- only the five kinds a
# table can scan. A balancer, belt or tunnel zone (b, l, u) gives a table with
# no stage, set on the table's card the day it gets a scanner.
LETTER_KINDS: dict[str, str] = {
    "a": "assembly",
    "w": "welding",
    "s": "soldering",
    "t": "testing",
    "p": "packing",
}

# The words a new table is named with, by zone letter: «Пайка 1_3».
LETTER_WORDS: dict[str, str] = {
    "a": "Збирання",
    "w": "Зварка",
    "s": "Пайка",
    "t": "ВТК",
    "p": "Упаковка",
    "b": "Балансир",
    "l": "Стрічка",
    "u": "Тунель",
}

# The kinds a new table must not overlap: everything that stands on the floor.
# A zone and a room are the floor itself, a wall, a door and a window are
# lines, and a note is drawn over whatever is under it.
_BLOCKING = frozenset({"workplace", "feeder", "rack", "fixture"})

_LEADING_LETTERS = re.compile(r"[a-z]+")


def snap(value: int) -> int:
    """A coordinate on the half-cell grid, the way a drag lands (`hallCodes.snap`)."""
    return round(value / SNAP) * SNAP


def suggest_code(letter: str, taken: Iterable[str]) -> str:
    """The next free code in a zone: the letter, its highest row, the place after the last.

    `s4_8` is followed by `s4_9`; a zone with no table yet starts at
    `{letter}1_1`. The same rule as `hallCodes.suggestCode`, byte for byte.
    """
    pattern = re.compile(rf"^{re.escape(letter)}(\d+)_(\d+)$")
    used: set[str] = set()
    places: dict[int, int] = {}
    for code in taken:
        used.add(code)
        match = pattern.match(code)
        if match is None:
            continue
        row, place = int(match.group(1)), int(match.group(2))
        places[row] = max(places.get(row, 0), place)
    if not places:
        return f"{letter}1_1"
    row = max(places)
    place = places[row] + 1
    while f"{letter}{row}_{place}" in used:
        place += 1
    return f"{letter}{row}_{place}"


def letter_of_code(code: str) -> str | None:
    """The letters a code starts with (`a1_10` → `a`), or None when it starts otherwise."""
    match = _LEADING_LETTERS.match(code or "")
    return match.group(0) if match else None


def default_label(letter: str | None, code: str) -> str:
    """The name a new table starts with: «Пайка 1_3» in a zone `s`, the code elsewhere."""
    words = LETTER_WORDS.get(letter or "")
    if words and letter and code.startswith(letter) and len(code) > len(letter):
        return f"{words} {code[len(letter) :]}"
    return code


def stage_of_letter(letter: str | None) -> str | None:
    """The stage a zone's letter implies, or None (b, l, u and a zone without a letter)."""
    return LETTER_KINDS.get(letter or "")


def _overlaps(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah


def _box(item: dict[str, Any]) -> tuple[int, int, int, int]:
    """An item's box with a positive width and height whatever its stored sign."""
    x, y, w, h = (int(item.get(k) or 0) for k in ("x", "y", "w", "h"))
    return (min(x, x + w), min(y, y + h), abs(w), abs(h))


def free_cell(
    zone: dict[str, Any],
    items: Sequence[dict[str, Any]],
    width: int = TABLE_W,
    height: int = TABLE_H,
) -> tuple[int, int] | None:
    """The first cell of the zone a new table fits in without overlapping anything, or None.

    The zone is walked as a grid of the table's own size from its top-left
    corner, rows left to right; a cell must lie wholly inside the zone. None
    means the zone is full -- the caller puts the table in the corner and says
    so, it never refuses.
    """
    zx, zy, zw, zh = _box(zone)
    standing = [
        _box(item)
        for item in items
        if isinstance(item, dict) and item.get("kind") in _BLOCKING and item is not zone
    ]
    y = zy
    while y + height <= zy + zh:
        x = zx
        while x + width <= zx + zw:
            cell = (x, y, width, height)
            if not any(_overlaps(cell, other) for other in standing):
                return x, y
            x += width
        y += height
    return None
