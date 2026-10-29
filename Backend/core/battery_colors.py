"""The colour a battery is drawn in, worked out in one place («Ж-8»).

The owner, 29.10.2026: wherever a person picks a battery — the assembly table,
the foreman book, an order — the batteries are told apart by colour, Samsung
green, EVE grey, and two revisions of one model are told apart too. A colour is
DATA here, not style: a director edits it in «Батареї → Кольори», and every
screen reads the pair this module computes off the wire.

The rule, and the only one:

- a card's own colour (`battery_configs.color_override`) wins outright;
- else the colour of the card's group (`battery_color_groups.color`), darkened
  one step per revision above 01 — HSL lightness − 0.08 per step, never below
  0.16 (and never lighter than the group itself), at most three steps, so
  «-01» is the group's own colour and «-02», «-03», «-04» are three shades
  deeper while «-09» is still the fourth;
- no group and no override is `None`, and the screen draws a neutral swatch
  rather than inventing a colour.

The text colour comes with it: white on a fill whose WCAG relative luminance is
under 0.35, the ink `#111111` otherwise. The frontend computes the same pair in
`src/lib/batteryColor.ts`; `tests/fixtures/battery_colors.json` and its
byte-identical frontend copy hold the two to one table of cases.

Pure: no session, no logging. Rounding is half-up (`floor(x + 0.5)`) on both
sides, because Python's `round()` is banker's and JavaScript's is not.
"""

from __future__ import annotations

import math
import re
from typing import Any, TypedDict

HEX = re.compile(r"^#[0-9a-f]{6}$")

STEP = 0.08
FLOOR = 0.16
MAX_STEPS = 3
DARK_FILL = 0.35
WHITE = "#ffffff"
INK = "#111111"


class BatteryColorPair(TypedDict):
    bg: str
    fg: str


def _rgb(color: str) -> tuple[float, float, float]:
    return (
        int(color[1:3], 16) / 255,
        int(color[3:5], 16) / 255,
        int(color[5:7], 16) / 255,
    )


def _hex(r: float, g: float, b: float) -> str:
    return "#" + "".join(f"{min(255, max(0, math.floor(c * 255 + 0.5))):02x}" for c in (r, g, b))


def _to_hsl(r: float, g: float, b: float) -> tuple[float, float, float]:
    high = max(r, g, b)
    low = min(r, g, b)
    lightness = (high + low) / 2
    if high == low:
        return 0.0, 0.0, lightness
    spread = high - low
    saturation = spread / (2 - high - low) if lightness > 0.5 else spread / (high + low)
    if high == r:
        hue = (g - b) / spread + (6 if g < b else 0)
    elif high == g:
        hue = (b - r) / spread + 2
    else:
        hue = (r - g) / spread + 4
    return hue / 6, saturation, lightness


def _channel(p: float, q: float, t: float) -> float:
    if t < 0:
        t += 1
    if t > 1:
        t -= 1
    if t < 1 / 6:
        return p + (q - p) * 6 * t
    if t < 1 / 2:
        return q
    if t < 2 / 3:
        return p + (q - p) * (2 / 3 - t) * 6
    return p


def _from_hsl(hue: float, saturation: float, lightness: float) -> tuple[float, float, float]:
    if saturation == 0:
        return lightness, lightness, lightness
    q = (
        lightness * (1 + saturation)
        if lightness < 0.5
        else lightness + saturation - lightness * saturation
    )
    p = 2 * lightness - q
    return (
        _channel(p, q, hue + 1 / 3),
        _channel(p, q, hue),
        _channel(p, q, hue - 1 / 3),
    )


def shade(color: str, revision: int | None) -> str:
    """The group colour as revision `revision` of a model wears it."""
    steps = min(MAX_STEPS, max(0, (revision or 1) - 1))
    if steps == 0:
        return color
    hue, saturation, lightness = _to_hsl(*_rgb(color))
    darker = min(lightness, max(lightness - STEP * steps, FLOOR))
    return _hex(*_from_hsl(hue, saturation, darker))


def _linear(c: float) -> float:
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def luminance(color: str) -> float:
    """WCAG 2 relative luminance of a `#rrggbb` fill."""
    r, g, b = _rgb(color)
    return 0.2126 * _linear(r) + 0.7152 * _linear(g) + 0.0722 * _linear(b)


def text_on(color: str) -> str:
    """White on a dark fill, the ink on a pale one."""
    return WHITE if luminance(color) < DARK_FILL else INK


def effective_color(
    group_color: str | None, override: str | None, revision: int | None
) -> BatteryColorPair | None:
    """`{"bg", "fg"}` for one card, or None when nothing colours it."""
    if override:
        fill = override.lower()
    elif group_color:
        fill = shade(group_color.lower(), revision)
    else:
        return None
    return {"bg": fill, "fg": text_on(fill)}


def color_of(card: Any) -> BatteryColorPair | None:
    """The pair for a loaded `BatteryConfig`, its group eager-loaded with it.

    Duck-typed so this module imports nothing from the database layer: the
    card's `color_group` relationship is `lazy="joined"`, so every `select` of
    a card already carries the group's colour and this costs no query.
    """
    group = getattr(card, "color_group", None)
    return effective_color(
        group.color if group is not None else None,
        getattr(card, "color_override", None),
        getattr(card, "revision", None),
    )
