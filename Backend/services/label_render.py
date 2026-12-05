"""The big labels: spelled as printer commands, and drawn again for the screen.

They were drawn once and sent as a bitmap. On 21.08.2026 the plant printed the
first real run of box labels and every one of them came out blank — the roll
fed, the panel said «Готово», and nothing was on the paper. The small battery
sticker and the worker sticker, printed the same afternoon on the other two
machines, were fine.

That narrows it to one thing. Blank is not a polarity mistake: with the bits
the wrong way round a bitmap prints a solid black rectangle with white letters
in it, not a clean label. Blank means the machine never rendered the bitmap at
all and `^P` ejected the labels anyway. The likely reason surfaced on
17.11.2026 («Ж-1g»): the picture went out as `GW`, which is EPL2's «direct
graphic write», and the generic GoDEX EZPL manual names the picture command
`Q` instead — `GW` is on none of its pages read. So it was most likely the
wrong command, not heads that cannot draw.

So the big labels are now built the way the two working machines have been fed
for years: `ezpl_setup` from the printer card, `^P1`, one `^L…E` block per
label, internal font `D` in cp1251, and the trailing near-empty label that both
old generators end with. Nothing here is a new command.

**The font cell is measured off those two labels, not looked up.**
`generate_ezpl_command` right-aligns its counter with `230 - len*20` on a
240-dot label, and `generate_battery_ezpl_command` starts a twenty-five
character line — «Дата виробництва: 08.2026» —
at x=40 on a 520-dot label and steps its rows by 40 dots with the last glyphs
ending near 130. Sixteen dots wide by
twenty-four tall satisfies both; twenty-four wide would run that date off the
edge of a label that has printed correctly for years. Size is then the integer
multiplier the `A` command already takes, so no second font is guessed at: a
wrong cell prints the right words at the wrong size, while a wrong font letter
prints nothing at all, and this module has made that mistake once already.

`render_label` still exists and still draws the same layout — it is what the
browser preview shows, and it draws in a **monospaced** face at the cell the
printer will use, so the preview is the same grid of characters that reaches
the head. `ezpl_graphic` also still exists, and has exactly one caller left:
the diagnostic test print, which sends a text label and a bitmap label back to
back so that one press of «Тестовий друк» settles whether these machines draw
a picture at all — since «Ж-1g» spelled as the manual's `Q`.

**The unit label («З-2», 11.09.2026) carries the one thing that cannot be
spelled in font D: a QR.** `unit_qr_items` lays it out as `TextItem`s plus one
`QrItem`, through the same `ezpl_items` envelope. The QR goes out as the native
EZPL `W` command by default and as a `Q` picture of just the symbol when
`UNIT_QR_RENDER=bitmap` — the text beside it stays `A` commands either way, so
the fallback risks only the symbol and never the serial a person can read. Which
of the two the plant runs is the «З-0» printer day's verdict (docs/printing.md).
"""

from __future__ import annotations

import io
import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import qrcode  # type: ignore[import-untyped]
from PIL import Image, ImageDraw, ImageFont

from core.logger import logger
from core.printer_registry import PrinterRecord, ezpl_setup
from core.serials import ALL_ZERO_SERIAL, SERIAL_RE, short_serial

# 203 dpi is 7.992 dots/mm, and every coordinate in the existing labels is built
# on the rounded 8. Keeping the same constant keeps old and new labels agreeing
# about where the middle of a roll is.
DOTS_PER_MM = 8

# The unprintable border every thermal head leaves, plus a little. In millimetres
# because that is how a roll is measured and how the printer card stores it.
MARGIN_MM = 2

# The internal font both working generators use, and the size of one of its
# characters at multiplier 1 — see the module docstring for how those two
# numbers were measured rather than chosen.
EZPL_FONT = "D"
CELL_W = 16
CELL_H = 24

# The near-empty label the two old generators end every job with. It is a whole
# `^L…E` block, so the printer draws it and feeds it: one blank off the roll per
# job. The four kinds that have always carried it keep it byte for byte; the
# unit label does not — see `ezpl_items`.
EZPL_TRAILER = b"^L\r\nAD,1,1,1,1,0,0, \r\nE\r\n"

# The `A` command's multipliers are integers. Four is as large as anything can
# usefully get on a 58 mm roll and keeps the search over a handful of steps.
MAX_MULTIPLIER = 4

# Every internal font anything in this codebase places, and one character of it
# at multiplier 1.
#
# `D` is measured off two labels that have printed for years — see above. `G` is
# NOT. There is no Godex manual in this repository, and the only evidence it
# leaves is the centring the worker sticker ships with: `generate_ezpl_command`
# puts six characters at x=7 and five at x=26 on a 240-dot label, and both
# readings come to 37.6 dots per character. Consistent, and still a
# reconstruction rather than a fact, so it is written down as one.
#
# What a wrong number here costs is bounded, and that is why it is acceptable at
# all: this table is used only to DRAW a preview. The bytes that reach the head
# carry a font letter and a multiplier, and the printer lays them out itself. A
# wrong cell shows the code a little larger or smaller on screen than it comes
# off the roll; it cannot change what is printed. One sticker held next to the
# screen settles it, and until somebody does that this is the honest number.
#
# `C` and `B` are neither measured nor reconstructed: they are UPPER BOUNDS
# («Ж-1g», 17.11.2026). The GoDEX EZPL manual lists the resident faces by size
# -- A 6, B 8, C 10, D 12 points -- and D's cell is known from years of labels:
# 16 dots. A face smaller than D is narrower than D, so C is at most 15 dots a
# character; B, at 8/12 of D, comes to 10.7, and 13 is two dots over it. A
# line laid out by an upper bound can come off the roll shorter than planned,
# never longer. Fitting needs only a bound; centring and right-alignment would
# need the exact cell, and a title is neither -- `_search` sets it flush left
# with the rows, so the worst case is the block a few millimetres left of
# centre. The heights are D's: no smaller face is taller than D.
EZPL_CELLS: dict[str, tuple[int, int]] = {
    "D": (CELL_W, CELL_H),
    "G": (38, 57),
    "C": (15, 24),
    "B": (13, 24),
}

# The faces whose cell is a measurement off a printed label rather than a
# reconstruction or a bound. `D` alone: `G` is the reconstruction above, and
# `C` / `B` are bounds (`BOUNDED_FONTS`). The saved-layout editor offers only
# these (`label_layouts`), because a layout places text by exact position.
# Read at call time everywhere (never bound by `from … import`), so that a
# test can monkeypatch a measurement in.
MEASURED_FONTS: tuple[str, ...] = ("D",)

# The faces whose cell in `EZPL_CELLS` is an upper bound on the true width (see
# above), and so safe to FIT a line by: the line on paper is never longer than
# laid out. Not safe to centre or right-align by, and nothing here does.
# Read at call time, like `MEASURED_FONTS`.
BOUNDED_FONTS: tuple[str, ...] = ("C", "B")

# Whether the AUTOMATIC fit order tries a narrower face on one line before the
# «Ж-1e» two-line split (step 3 of `fit_title` and `plan_label`). Off in the
# first build: the first print of a face nobody here has seen is the owner's,
# chosen on one card, not every long article on the floor. When his print
# reads right -- one line, «(стрлк)» readable, the end not cut -- this becomes
# True in a one-line commit (`docs/printing.md`, «Ж-1f»). Read at call time.
AUTO_NARROWER = False

# «Ж-1f» (the owner, 30.10.2026): the narrower faces a battery card may ask its
# article to print in, the schema's `ck_battery_configs_label_title_font`.
TITLE_FONTS = ("B", "C")

# The highest «перенести після N-го слова» a card can store,
# `ck_battery_configs_label_title_break`. Seven words is past any article the
# plant writes: the 48-character name holds about that many short words.
TITLE_BREAK_MAX = 7

# Leading, as a share of the cell: the tightest the rows are ever set, and what
# the size search below measures a layout against.
LINE_PITCH = 1.25

# And the loosest. The size is decided by the WIDTH of the longest row -- 25
# characters of «Дата виробництва: 08.2026» is 400 of the 432 dots a 58 mm roll
# leaves, and the next multiplier up is 800 -- so a big label came out as three
# tight lines floating in the middle of a roll two thirds empty. Vertical is the
# only room left to use, and «нужно чуток по высоте растянуть» (owner,
# 21.08.2026) is where it goes. Past double the cell the rows stop reading as
# one block, which is where this stops them.
MAX_LINE_PITCH = 2.0

# The air under the title, as a share of the row step below it. 0.4 is the 12
# dots of 30 the fixed layout used before the rows could stretch.
TITLE_GAP = 0.4

# DejaVu Sans Mono for the preview: the printer's internal font is a fixed-width
# bitmap face, so a proportional preview would promise line breaks and an
# alignment the head cannot reproduce.
_FONT_FILE = "DejaVuSansMono.ttf"
_BOLD_FONT_FILE = "DejaVuSansMono-Bold.ttf"

# Debian puts fonts-dejavu-core in the first; the second is where Alpine and a
# few RPM distributions keep it, in case this ever runs outside our own image.
_FONT_DIRS = (
    Path("/usr/share/fonts/truetype/dejavu"),
    Path("/usr/share/fonts/TTF"),
)

# Everything on a label is typed by somebody. cp1251 covers Ukrainian and the
# typographic punctuation a phone keyboard produces, but not «₴», not an emoji
# and not a Latin-extended letter — and an encoder that raises inside the print
# worker takes down a run of a hundred box labels over one character in a
# battery's name.
_SUBSTITUTES = {" ": " ", "‑": "-", "−": "-", "₴": "грн"}


class LabelOverflowError(ValueError):
    """The text cannot be made to fit, even at the smallest readable size.

    Carries a Ukrainian message: it reaches the person at the print form, who
    can shorten a value, and there is nothing a developer would do about it.
    """


def assert_items_fit(items: Sequence[LabelItem], printer: PrinterRecord, repair: str) -> None:
    """Refuse a fixed-coordinate label whose ink would leave the roll.

    `plan_label` searches for a size that fits and refuses when none does. The
    two labels that are NOT searched — the small battery sticker and the box
    label — carry the positions the plant's own GoLabel templates use, written
    down as literals for a 65 x 20 roll. Nothing in them reads the printer's
    width, so the same bytes go to a 30 mm roll as to a 65 mm one and the text
    runs off the edge: «visibly on the preview and silently on the paper», as
    `box_items` has said in its own docstring since 22.08.2026 without anything
    acting on it. The owner photographed it on 20.09.2026 («Р-3»).

    Two ways to get there, and the sentence names the repair for both: a model
    name longer than the roll takes, and a label kind pointed at a machine with
    a narrower roll than the layout was written for.

    Measured and bounded fonts only (`font_usable`: D, C and B). D's cell is
    measured off two labels the plant has printed for years; C's and B's are
    upper bounds (see `EZPL_CELLS`), so a line they pass is never longer on
    paper. Font G's is a reconstruction, and a guard built on a reconstruction
    would start refusing the worker badges the plant prints every morning, so
    G is skipped, and so is anything at a negative x; neither is a shape this
    system lays out by a cell. A QR is not text and is not measured here: a
    saved layout's symbol was placed inside the roll when it was saved
    («П-9», `label_layouts.validate_layout`).
    """
    limit = printer.width_mm * DOTS_PER_MM
    for item in items:
        if not isinstance(item, TextItem) or not font_usable(item.font) or item.x < 0:
            continue
        cell = EZPL_CELLS[item.font][0]
        width = len(item.text) * cell * item.mult
        if item.x + width <= limit:
            continue
        fits = max(0, (limit - item.x) // (cell * item.mult))
        raise LabelOverflowError(
            f"Рядок «{item.text}» не вміщається на наклейку "
            f"{printer.width_mm} x {printer.height_mm} мм принтера «{printer.label_uk}»: "
            f"{len(item.text)} символів, а входить {fits}. {repair}"
        )


# What to do about it, for the two labels that carry fixed positions. Both
# repairs are real and the person at the form can only be sure which one they
# need by looking at the roll, so the sentence offers both in the order they
# are likely: a name typed too long, then a kind pointing at the wrong machine.
FIXED_LABEL_REPAIR = (
    "Скоротіть назву в картці батареї або перевірте, на який принтер спрямовано цей тип "
    "наклейки: «Принтери» → «Що на якому принтері друкується»."
)


# ==========================================
# THE ESTIMATE THAT WARNS («НЛ-3a», 28.11.2026)
# ==========================================
# Every check above counts a fixed cell, and the printer's resident faces are
# proportional: on the bench of 18.11.2026 a Latin capital of face D took
# about 22 dots against the 16 the cell says, so «PRO-3S4P-21700-EVE50PL-01»
# passed every check and came off the 58 x 40 roll cut (the owner's photo of
# 28.11.2026). The cure is the drawn sticker («НЛ-1a»), switched on per
# printer; until a printer is switched, this estimate WARNS before the print
# and never refuses (plan P-176 D2) -- it is rough, a millimetre or two either
# way, and a wrong refusal would stop a table.
#
# Face D's advance per character class at multiplier 1, read off the glyph
# sheets of 18.11.2026 by eye against printed millimetre rulers and rounded UP:
# 22 digits ≈ 46 mm, 19 Latin capitals ≈ 52 mm, 26 Latin lowercase ≈ 47,5 mm,
# 20 Cyrillic capitals ≈ 48 mm, 23 Cyrillic lowercase ≈ 43 mm, a space ≈ 9
# dots, a hyphen ≈ 11,5. Anything not on the sheets counts as a Latin capital.
TEXT_ADVANCE_DIGIT = 17
TEXT_ADVANCE_LATIN_UPPER = 22
TEXT_ADVANCE_LATIN_LOWER = 15
TEXT_ADVANCE_CYRILLIC_UPPER = 20
TEXT_ADVANCE_CYRILLIC_LOWER = 15
TEXT_ADVANCE_SPACE = 9
TEXT_ADVANCE_HYPHEN = 12
TEXT_ADVANCE_OTHER = 22

# Faces C and B against D, as a fraction. A HYPOTHESIS, not a measurement: the
# bench sheets were printed in D only, and these are the ratios of the cells
# «Ж-1g» bounds them by (15 and 13 against 16). A face outside this table is
# counted by its fixed cell, as everything was before «НЛ-3a».
TEXT_FACE_SCALE: dict[str, tuple[int, int]] = {"D": (16, 16), "C": (15, 16), "B": (13, 16)}

# The safety share on top of the estimate, in percent: + 5 %, rounded up.
TEXT_ESTIMATE_PERCENT = 105

# The one sentence every screen that offers a print says when the estimate
# warns. Built here and nowhere else (`fit_warning_sentence`).
FIT_WARNING = (
    "Назва може не влізти на наклейку {w}×{h}: у режимі «Шрифт принтера» літери різної "
    "ширини. Щоб наклейка завжди влазила, увімкніть «Малюнок (рівні поля)» у «Принтери та "
    "формати»."
)


def _text_advance(char: str) -> int:
    """Face D's advance of one character at multiplier 1 (see above)."""
    if char == " ":
        return TEXT_ADVANCE_SPACE
    if char == "-":
        return TEXT_ADVANCE_HYPHEN
    if "0" <= char <= "9":
        return TEXT_ADVANCE_DIGIT
    if "A" <= char <= "Z":
        return TEXT_ADVANCE_LATIN_UPPER
    if "a" <= char <= "z":
        return TEXT_ADVANCE_LATIN_LOWER
    if "Ѐ" <= char <= "ӿ":
        return TEXT_ADVANCE_CYRILLIC_UPPER if char.isupper() else TEXT_ADVANCE_CYRILLIC_LOWER
    return TEXT_ADVANCE_OTHER


def estimated_text_dots(text: str, face: str, mult: int) -> int:
    """How wide `text` comes off the head in a resident `face` at `mult`, estimated, in dots.

    The characters are counted as the head receives them (`to_cp1251`'s
    substitutions first: a non-breaking space is a space, «‑» is «-»). Faces D,
    C and B by the per-class advances above, then + 5 %, rounded up; any other
    face by its fixed cell, as before.
    """
    cleaned = "".join(_SUBSTITUTES.get(char, char) for char in text)
    scale = TEXT_FACE_SCALE.get(face)
    if scale is None:
        cell = EZPL_CELLS.get(face, (CELL_W, CELL_H))[0]
        return len(cleaned) * cell * mult
    num, den = scale
    base = sum(_text_advance(char) for char in cleaned) * mult * num
    # Integer ceiling of base / den × 105 / 100.
    return -(-(base * TEXT_ESTIMATE_PERCENT) // (den * 100))


TITLE_ROLES = ("title", "title-cont")


def title_may_overflow(items: Sequence[LabelItem], printer: PrinterRecord) -> bool:
    """Whether the name on a laid-out text-mode label may run past the roll («НЛ-3a»).

    `items` are what the head will be sent: the name already in the face and
    on the lines the card's setting and the ladder chose. A name line (role
    «title» / «title-cont») may overflow when its estimate is wider than the
    printable width of the roll (the roll less a 2 mm margin each side), or
    when, from the x it is placed at, it would end past the paper's edge. The
    picture mode never asks: `label_draw` measures real ink and refuses what
    does not fit.
    """
    width = printer.width_mm * DOTS_PER_MM
    printable = width - 2 * MARGIN_MM * DOTS_PER_MM
    for item in items:
        if not isinstance(item, TextItem) or item.role not in TITLE_ROLES:
            continue
        dots = estimated_text_dots(item.text, item.font, item.mult)
        if dots > printable or max(item.x, 0) + dots > width:
            return True
    return False


def fit_warning_sentence(printer: PrinterRecord) -> str:
    """«Назва може не влізти на наклейку 58×40: …» for this printer's roll."""
    return FIT_WARNING.format(w=printer.width_mm, h=printer.height_mm)


@dataclass(frozen=True)
class LabelRow:
    """One «підпис: значення» line of a big label."""

    label: str
    value: str


def rows_from_pairs(pairs: list[tuple[str, str]]) -> list[LabelRow]:
    """Drop the lines nobody filled in.

    An empty value is the owner's «автоматически»: a field with something in it
    prints, an empty one makes the row disappear. There is no second setting to
    keep in step with this one, which is the whole point of the rule.
    """
    return [
        LabelRow(label.strip(), value.strip())
        for label, value in pairs
        if label.strip() and value.strip()
    ]


def to_cp1251(text: str) -> bytes:
    """The label's code page, with nothing left that can raise.

    `^XSET,CODEPAGE,16` in the setup block is cp1251, so this is the encoding
    the head reads. Substitutions first for the few characters that have an
    obvious plain equivalent, then `replace` for whatever is left — a question
    mark on one label is a smaller failure than a run that dies in the worker.
    """
    cleaned = "".join(_SUBSTITUTES.get(char, char) for char in text)
    return cleaned.encode("cp1251", errors="replace")


def ezpl_field(text: str) -> str:
    """Strip what would end an EZPL command early.

    A carriage return in the middle of an `AD` command is a free hand over the
    printer. The schema CHECK and the router pattern both reject one already;
    this is the line of defence that sits where the bytes are actually built.
    """
    return text.replace("\r", " ").replace("\n", " ").strip()


def title_lines(text: str, chars: int) -> tuple[str, ...] | None:
    """A title as the label prints it: one line, two, or None when two cannot hold it.

    «Ж-1e» (the owner, 28.10.2026): a free-text article can be longer than the
    27 characters one line of the 58 x 40 roll holds — the owner's
    «PRO-6S3P-21700-EVE50E-01 (стрлк)» is 32 — and the label is to make it
    fit rather than refuse it. The automatic way it fits is a second line of
    the same font D at multiplier 1: two lines of the cell the plant has
    printed for years is the shrink known to come out of the printer. A
    narrower resident face on one line («Ж-1g», by an upper bound on its cell)
    is the card's own choice, and joins the automatic order only once
    `AUTO_NARROWER` is switched on (`fit_title`).

    Broken at the last space that leaves the first line within `chars`, so
    «… (стрлк)» keeps its suffix whole; a title with no such space is cut at
    `chars`. A title that fits one line is returned as it is, which is what
    keeps every label up to 27 characters byte for byte as it was.
    """
    if chars <= 0:
        return None
    if len(text) <= chars:
        return (text,)
    cut = text.rfind(" ", 0, chars + 1)
    if cut > 0:
        first, rest = text[:cut].rstrip(), text[cut + 1 :].lstrip()
        if len(rest) <= chars:
            return (first, rest)
    first, rest = text[:chars], text[chars:].lstrip()
    if len(rest) <= chars:
        return (first, rest)
    return None


def title_note(text: str, chars: int) -> str:
    """How a title prints on a roll that holds `chars` per line, for the editors.

    The sentence the card editor and the label editor show under a name, from
    the same `title_lines` the bytes are built with — never a count of their
    own. «1 рядок» is the label as it always was; «2 рядки» is the «Ж-1e»
    second line; the third is the refusal the print will give.
    """
    lines = title_lines(text, chars)
    if lines is None:
        return f"не вміщається навіть у два рядки — входить {2 * chars} символів"
    if len(lines) == 1:
        return "1 рядок"
    return "2 рядки"


# ==========================================
# THE CARD'S OWN SETTING («Ж-1f», 30.10.2026)
# ==========================================
# The owner, looking at «PRO-6S3P-21700-EVE50E-01 (стрлк)» split by «Ж-1e»:
# the article should go on one line, with a custom setting right on the card
# to shrink it or to carry a few words over to the next line.
# So a card may say where its article breaks, or that it prints in a narrower
# face, and every sticker the name lands on asks `fit_title` in one order: the
# card's setting, then font D on one line (every name of up to 27 / 30
# characters, byte for byte as before), then -- only while `AUTO_NARROWER` is
# on -- a narrower face on one line, then the «Ж-1e» split, then the refusal.
# Since «Ж-1g» the card's narrower face is a ladder: from the stored letter
# down (C → C, B; B → B), the first face whose line fits the sticker wins.


@dataclass(frozen=True)
class TitleSetting:
    """What a battery card says about its article's layout. Both None is «Автоматично».

    `break_after` is how many words go on the first line; `font` a narrower
    face the whole article prints in. Both may be set: two lines of that face.
    """

    break_after: int | None = None
    font: str | None = None


AUTO_TITLE = TitleSetting()


class TitleSettingError(LabelOverflowError):
    """The card's own article setting does not fit this roll.

    A subclass so that every print path that already turns an overflow into a
    422 says this sentence too, and so that the card's save can tell «your
    setting does not fit» from «the name itself is too long».
    """


def font_usable(font: str) -> bool:
    """Whether a face's cell is one this code may fit a line by: measured, or an upper bound."""
    return font in EZPL_CELLS and (font in MEASURED_FONTS or font in BOUNDED_FONTS)


def narrower_fonts() -> list[str]:
    """The usable faces narrower than D, widest first — C, then B."""
    candidates = dict.fromkeys((*MEASURED_FONTS, *BOUNDED_FONTS))
    faces = [
        font
        for font in candidates
        if font_usable(font) and EZPL_CELLS[font][0] < EZPL_CELLS[EZPL_FONT][0]
    ]
    return sorted(faces, key=lambda font: -EZPL_CELLS[font][0])


def font_ladder(font: str) -> list[str]:
    """The faces a card's choice may print in, widest first: the stored one, then narrower.

    «Ж-1g»: C → C, B; B → B; D (a break alone) → D. The first face whose line
    fits the sticker wins, so «Дрібніший шрифт» means «one line, in the widest
    narrower face that holds it on each sticker».
    """
    if font == EZPL_FONT or not font_usable(font):
        return [font]
    width = EZPL_CELLS[font][0]
    return [font] + [
        face for face in narrower_fonts() if face != font and EZPL_CELLS[face][0] <= width
    ]


def effective_title(text: str, setting: TitleSetting) -> TitleSetting:
    """The setting as it applies to this text: what cannot apply reads as automatic.

    A break at or past the last word has nothing to put on the second line, so
    it is automatic (the card editor then shows its amber note); a face with
    no usable cell is automatic too, because laying text out by a cell that is
    neither measured nor a bound is the guess this module refuses to print by.
    The save and the preview refuse such a face outright; this is the floor
    for a card stored before a cell was withdrawn.
    """
    words = text.split()
    brk = setting.break_after
    if brk is None or not 1 <= brk < len(words):
        brk = None
    font = setting.font
    if font is None or font == EZPL_FONT or not font_usable(font):
        font = None
    return TitleSetting(brk, font)


def setting_lines(text: str, setting: TitleSetting) -> tuple[str, tuple[str, ...]] | None:
    """The face and the lines the card's setting asks for, or None for automatic."""
    applied = effective_title(text, setting)
    if applied == AUTO_TITLE:
        return None
    font = applied.font or EZPL_FONT
    if applied.break_after is None:
        return font, (text,)
    words = text.split()
    return font, (
        " ".join(words[: applied.break_after]),
        " ".join(words[applied.break_after :]),
    )


def setting_overflow(
    font: str, lines: tuple[str, ...], chars: int, roll: str
) -> TitleSettingError | None:
    """The sentence a card's setting is refused with on a roll of `chars` a line."""
    for index, line in enumerate(lines):
        if len(line) <= chars:
            continue
        if len(lines) == 1:
            return TitleSettingError(
                f"Артикул шрифтом {font} — {len(line)} символів, на наклейці {roll} "
                f"входить {max(chars, 0)}. Оберіть перенесення на другий рядок."
            )
        which, repair = ("Перший", "попереднього") if index == 0 else ("Другий", "наступного")
        return TitleSettingError(
            f"{which} рядок {len(line)} символів, на наклейці {roll} входить "
            f"{max(chars, 0)}. Перенесіть артикул після {repair} слова."
        )
    return None


def ladder_face(stored: str, lines: tuple[str, ...], chars: Callable[[str], int], roll: str) -> str:
    """The first face of `font_ladder(stored)` whose `lines` fit, or the refusal («Ж-1g»).

    `chars(face)` is how many characters of that face a line holds here. When
    no face fits, the sentence names the narrowest face tried — the last one
    the card's choice could have printed in.
    """
    ladder = font_ladder(stored)
    for face in ladder[:-1]:
        if setting_overflow(face, lines, chars(face), roll) is None:
            return face
    last = ladder[-1]
    refusal = setting_overflow(last, lines, chars(last), roll)
    if refusal is not None:
        raise refusal
    return last


def fit_title(
    text: str,
    room: int,
    setting: TitleSetting = AUTO_TITLE,
    roll: str = "",
    mult: int = 1,
    base_font: str = EZPL_FONT,
) -> tuple[str, tuple[str, ...]] | None:
    """The face and the lines a title prints in within `room` dots, in the «Ж-1f» order.

    1. The card's own setting, when it applies. Its face is a ladder
       (`font_ladder`): the first face whose lines fit `room` wins. When none
       does it raises `TitleSettingError` naming the line, the narrowest face
       tried and the count — the caller decides whether that refuses (the
       battery stickers) or falls back (the unit label, whose article is a
       courtesy).
    2. `base_font` on one line — every title the plant printed before «Ж-1e»
       comes out of this step exactly as it always did.
    3. A narrower face on one line (`narrower_fonts`), only while
       `AUTO_NARROWER` is on.
    4. The «Ж-1e» two-line split in `base_font` (`title_lines`).
    5. None: two lines cannot hold it either, and the caller refuses or drops.

    `roll` is only for the sentence («58×40»). `mult` scales every cell.
    """

    def chars(font: str) -> int:
        return room // (EZPL_CELLS[font][0] * mult)

    forced = setting_lines(text, setting)
    if forced is not None:
        stored, lines = forced
        return ladder_face(stored, lines, chars, roll), lines
    if len(text) <= chars(base_font):
        return base_font, (text,)
    if base_font == EZPL_FONT and AUTO_NARROWER:
        for font in narrower_fonts():
            if len(text) <= chars(font):
                return font, (text,)
    split = title_lines(text, chars(base_font))
    return (base_font, split) if split is not None else None


@dataclass(frozen=True)
class LabelPlan:
    """Where every string lands, at the size that won the search.

    Coordinates are dots from the top-left of the label, which is what the `A`
    command takes and what the preview draws into.
    """

    title: str
    lines: tuple[str, ...]
    title_mult: int
    body_mult: int
    title_x: int
    title_y: int
    body_x: int
    body_y: int
    line_pitch: int
    # «Ж-1e»: the title's second line, empty when the title fits one. Printed
    # at `title_x`, one title line step under `title_y`, in the same font and
    # multiplier as the first.
    title_cont: str = ""
    # «Ж-1f»: the face the title is set in — D, or a narrower one the card
    # chose or the fit order reached. The rows stay in D.
    title_font: str = EZPL_FONT


def _body_lines(rows: list[LabelRow]) -> tuple[str, ...]:
    """«підпис:» padded to one width, then the value.

    Column alignment is free in a fixed-width font: pad the captions and every
    value starts in the same column, with one command per row instead of two.
    """
    if not rows:
        return ()
    captions = [f"{ezpl_field(row.label)}:" for row in rows]
    width = max(len(caption) for caption in captions)
    return tuple(
        f"{caption:<{width}} {ezpl_field(row.value)}"
        for caption, row in zip(captions, rows, strict=True)
    )


def _leading(
    title_height: int, count: int, body_mult: int, avail_height: int
) -> tuple[int, int] | None:
    """The row step and the air under the title, opened up to use the roll.

    Searched from the loosest setting down, so the first that fits wins. The
    size search around this one has already settled how big the characters are;
    all that is left is how far apart to set rows that are already as large as
    the width of the label allows. `None` means even the tightest setting is
    taller than the roll, which is the caller's cue to try a smaller title.
    """
    tight = round(CELL_H * body_mult * LINE_PITCH)
    for pitch in range(round(CELL_H * body_mult * MAX_LINE_PITCH), tight - 1, -1):
        gap = round(pitch * TITLE_GAP) if count else 0
        if title_height + gap + count * pitch <= avail_height:
            return pitch, gap
    return None


def plan_label(
    title: str,
    rows: list[LabelRow],
    printer: PrinterRecord,
    setting: TitleSetting = AUTO_TITLE,
) -> LabelPlan:
    """The largest size whose layout still fits the roll in that machine.

    Body rows share one multiplier, which is what the owner asked for:
    «чтобы при добавлении пункта весь текст уменьшался до одного размера».
    The title is allowed one step above them, which is what makes the model
    name the thing read from across the room.

    The title follows `fit_title`'s order («Ж-1f»): the card's `setting` (its
    face a ladder, «Ж-1g»), one line of D, one line of a narrower face while
    `AUTO_NARROWER` is on, two lines of D, refusal.
    """
    width = printer.width_mm * DOTS_PER_MM
    height = printer.height_mm * DOTS_PER_MM
    margin = MARGIN_MM * DOTS_PER_MM
    avail_width = width - 2 * margin
    avail_height = height - 2 * margin
    if avail_width <= 0 or avail_height <= 0:
        raise LabelOverflowError(
            "Наклейка занадто мала для друку. Перевірте розміри в картці принтера."
        )

    heading = ezpl_field(title)
    lines = _body_lines(rows)

    # The card's own setting first («Ж-1f»). Its face is a ladder («Ж-1g»): the
    # first face whose lines fit the roll's width wins. When none does, the
    # narrowest face tried is refused in its own sentence; a face that fits
    # but leaves no room for the rows falls to the general refusal below.
    forced = setting_lines(heading, setting)
    if forced is not None:
        stored, parts = forced
        font = ladder_face(
            stored,
            parts,
            lambda face: avail_width // EZPL_CELLS[face][0],
            f"{printer.width_mm}×{printer.height_mm}",
        )
        plan = _search(heading, parts, lines, margin, avail_width, avail_height, font)
        if plan is not None:
            return plan
        raise LabelOverflowError(
            "Текст не вміщається на наклейку. Скоротіть значення або приберіть рядок."
        )

    # One title line first, exactly the search this function always ran, so a
    # title that fits one line comes out byte for byte as before «Ж-1e». Only a
    # title too wide for one line at multiplier 1 is tried in a narrower face
    # (while `AUTO_NARROWER` is on), and then on two.
    plan = _search(heading, (heading,), lines, margin, avail_width, avail_height)
    if plan is not None:
        return plan
    chars = avail_width // CELL_W
    if len(heading) > chars:
        for font in narrower_fonts() if AUTO_NARROWER else ():
            if len(heading) * EZPL_CELLS[font][0] <= avail_width:
                plan = _search(heading, (heading,), lines, margin, avail_width, avail_height, font)
                if plan is not None:
                    return plan
        split = title_lines(heading, chars)
        if split is None:
            raise LabelOverflowError(
                f"Назва «{heading}» не вміщається на наклейку {printer.width_mm} x "
                f"{printer.height_mm} мм навіть у два рядки: {len(heading)} символів, а "
                f"входить {2 * chars}. Скоротіть назву в картці батареї."
            )
        plan = _search(heading, split, lines, margin, avail_width, avail_height)
        if plan is not None:
            return plan

    raise LabelOverflowError(
        "Текст не вміщається на наклейку. Скоротіть значення або приберіть рядок."
    )


def _search(
    heading: str,
    title: tuple[str, ...],
    lines: tuple[str, ...],
    margin: int,
    avail_width: int,
    avail_height: int,
    title_font: str = EZPL_FONT,
) -> LabelPlan | None:
    """The largest size at which this title, on one line or two, and the rows fit."""
    longest = max((len(line) for line in lines), default=0)
    title_chars = max(len(part) for part in title)
    title_cell_w, title_cell_h = EZPL_CELLS[title_font]

    for body_mult in range(MAX_MULTIPLIER, 0, -1):
        if longest * CELL_W * body_mult > avail_width:
            continue

        for title_mult in range(min(MAX_MULTIPLIER, body_mult + 1), body_mult - 1, -1):
            title_width = title_chars * title_cell_w * title_mult
            if title_width > avail_width:
                continue
            title_height = round(title_cell_h * title_mult * LINE_PITCH) * len(title)

            leading = _leading(title_height, len(lines), body_mult, avail_height)
            if leading is None:
                continue
            pitch, gap = leading

            # Two heights, and they are not the same. `total` is what the layout
            # reserves, keeping a whole row step under the last line: the preview
            # draws in a face matched to the cell's WIDTH, which comes out taller
            # than the cell, and that step is the slack its descenders live in.
            # `ink` is where the black actually ends. Centring on the reservation
            # would sit the block half a step above the middle of the roll, so it
            # centres on the ink and is then held back to what the reservation
            # leaves -- which on a full label is nothing.
            total = title_height + gap + len(lines) * pitch
            ink = total - pitch + CELL_H * body_mult if lines else total

            block = max(title_width, longest * CELL_W * body_mult)
            left = margin + (avail_width - block) // 2
            top = min(margin + (avail_height - ink) // 2, margin + avail_height - total)
            return LabelPlan(
                title=title[0] if len(title) > 1 else heading,
                lines=lines,
                title_mult=title_mult,
                body_mult=body_mult,
                # Flush with the rows, not centred over them. The longest row is
                # usually wider than the model name, so centring started the name
                # a few millimetres to the right of every caption under it, which
                # reads as a slip rather than as a heading. The owner, 21.08.2026:
                # «почему у меня артикул по центру центруется, а не по левой стороне, как характеристики».
                title_x=left,
                title_y=top,
                body_x=left,
                body_y=top + title_height + gap,
                line_pitch=pitch,
                title_cont=title[1] if len(title) > 1 else "",
                title_font=title_font,
            )
    return None


@dataclass(frozen=True)
class TextItem:
    """One string, where an `A` command puts it. Dots from the top-left.

    Every label this system prints is a list of these, whether the positions
    were searched by `plan_label` or written down years ago as literals. Making
    that list the thing the code passes around is what lets one description
    become both the bytes sent to the head and the picture on the screen — a
    preview built by separate code is a drawing of a label rather than the
    label, and nothing notices when the two drift apart.
    """

    font: str
    x: int
    y: int
    mult: int
    text: str
    # A hint for the preview and nothing else: the head has one weight per
    # internal font, so this cannot reach the printer. It is here because the
    # thing meant to be read across a room should look like it on screen too.
    bold: bool = False
    # What the line is, for the readers that look at a laid-out label rather
    # than print it: "title" for a name's first line, "title-cont" for its
    # second («Ж-1e»). Out of the comparison, so a test that writes the item
    # down without it still matches, and never sent to the head.
    role: str = field(default="", compare=False)


@dataclass(frozen=True)
class QrItem:
    """One QR symbol: where its top-left module lands and how many dots a module is.

    `data` is what the symbol encodes and nothing else — for the unit label the
    bare ten digits, because a wedge scanner types exactly what it reads into
    whatever field has the focus. `bitmap` is how it reaches the head: False is
    the native EZPL `W` command, True a `Q` picture of the symbol drawn here.
    The preview draws both the same way, from the same matrix.

    `input_mode` is the `W` command's data-mode field; None is `QR_MODE`. Only
    the «З-0» diagnostic sets it, to print one label per candidate mode.
    """

    x: int
    y: int
    mul: int
    data: str
    bitmap: bool = False
    input_mode: str | None = None


# Everything a label can be made of. The four older stickers are all text.
LabelItem = TextItem | QrItem


def _text_command(item: TextItem) -> bytes:
    return (
        f"A{item.font},{item.x},{item.y},{item.mult},{item.mult},0,0,".encode("ascii")
        + to_cp1251(item.text)
        + b"\r\n"
    )


def _qr_command(item: QrItem, printer: PrinterRecord) -> bytes:
    """The symbol as the printer is told to burn it — spelled, or drawn.

    A CR or LF in the data would end the command early and hand the rest of the
    string to the printer as commands of its own, so it raises instead of being
    stripped: a QR that silently encodes something else is worse than none.
    """
    if "\r" in item.data or "\n" in item.data:
        raise ValueError("QR data may not contain a line break")
    if item.bitmap:
        symbol = qr_image(item.data, item.mul)
        # Picture rows are whole bytes, and Pillow pads a row with CLEAR bits —
        # which `mono_rows` inverts into black for a machine that reads a set
        # bit as ink. Padding with white here keeps a 126-dot symbol from
        # growing a two-dot black stripe down its right edge.
        padded = Image.new("1", ((symbol.width + 7) // 8 * 8, symbol.height), 1)
        padded.paste(symbol, (0, 0))
        return _graphic_command(padded, item.x, item.y, printer)
    data = item.data.encode("ascii")
    input_mode = item.input_mode or QR_MODE
    return (
        f"W{item.x},{item.y},{input_mode},{QR_TYPE},{QR_EC},{QR_MASK},"
        f"{item.mul},{len(data)},{QR_ROTATE}\r\n".encode("ascii")
        + data
        + b"\r\n"
    )


def _item_command(item: LabelItem, printer: PrinterRecord) -> bytes:
    if isinstance(item, QrItem):
        return _qr_command(item, printer)
    return _text_command(item)


def ezpl_items(
    labels: Sequence[Sequence[LabelItem]],
    printer: PrinterRecord,
    extra: str = "",
    trailer: bool = True,
) -> bytes:
    """A complete print job: one `^L…E` block per label in `labels`.

    The envelope is copied whole from the two generators that have printed on
    these machines for years: the card's setup block with `^P1`, one `^L…E` per
    label rather than a count the printer is asked to repeat, and the trailing
    near-empty label they both end with.

    That trailer is a real label and it feeds one. Measured on the plant on
    19.09.2026, the question `docs/printing.md` had left open since the 21.08
    incident: a run of five unit labels came off the station Godex as printed,
    blank, printed, blank — one job per serial, one trailer per job. So
    `trailer=False` is what the unit label and its own diagnostic pass, and the
    four older kinds keep it: they are byte-pinned on three plant machines and
    nothing in this repository says what the trailer was for. (The one run that
    «deviated from the envelope and printed nothing» was the bitmap of
    21.08.2026, sent as EPL2's `GW` — not a missing trailer.)

    A list per label rather than one block and a copy count, because the worker
    sticker's labels are not identical: each one carries its own number.

    A `QrItem` is spelled in place, between the `A` commands of its label; a
    label made only of `TextItem`s comes out byte for byte as it did before the
    QR existed, which is what the four older kinds' tests hold it to.
    """
    job = bytearray(ezpl_setup(printer, extra=extra).encode("ascii"))
    for items in labels:
        job.extend(b"^L\r\n")
        for item in items:
            job.extend(_item_command(item, printer))
        job.extend(b"E\r\n")
    if trailer:
        job.extend(EZPL_TRAILER)
    return bytes(job)


def plan_items(plan: LabelPlan) -> list[TextItem]:
    """A searched layout, as the same placed strings a fixed one is made of."""
    items = [
        TextItem(
            plan.title_font, plan.title_x, plan.title_y, plan.title_mult, plan.title, True, "title"
        )
    ]
    if plan.title_cont:
        title_cell_h = EZPL_CELLS[plan.title_font][1]
        items.append(
            TextItem(
                plan.title_font,
                plan.title_x,
                plan.title_y + round(title_cell_h * plan.title_mult * LINE_PITCH),
                plan.title_mult,
                plan.title_cont,
                True,
                "title-cont",
            )
        )
    y = plan.body_y
    for line in plan.lines:
        items.append(TextItem(EZPL_FONT, plan.body_x, y, plan.body_mult, line))
        y += plan.line_pitch
    return items


def ezpl_text_label(
    title: str,
    rows: list[LabelRow],
    printer: PrinterRecord,
    copies: int = 1,
    setting: TitleSetting = AUTO_TITLE,
) -> bytes:
    """A complete print job for one big label, repeated `copies` times."""
    if copies < 1:
        raise ValueError("copies must be at least 1")

    items = plan_items(plan_label(title, rows, printer, setting))
    return ezpl_items([items] * copies, printer)


@lru_cache(maxsize=64)
def _mono_font(bold: bool, size: int) -> ImageFont.FreeTypeFont:
    name = _BOLD_FONT_FILE if bold else _FONT_FILE
    for directory in _FONT_DIRS:
        candidate = directory / name
        if candidate.is_file():
            return ImageFont.truetype(str(candidate), size)
    raise RuntimeError(
        f"{name} not found — the image needs fonts-dejavu-core (see Backend/Dockerfile). "
        "A missing font does not print blank, it prints boxes."
    )


def mono_font(bold: bool, size: int) -> ImageFont.FreeTypeFont:
    """DejaVu Sans Mono at `size` pixels, the face every picture here is drawn in.

    Public for the table-QR sheet (`services/workplace_qr.py`): it is the one
    font the image is known to carry with Cyrillic in it, and a second lookup
    elsewhere would be a second way for «Стіл зварювання» to come out as boxes.
    """
    return _mono_font(bold, size)


def qr_matrix(data: str, border: int = 0) -> list[list[bool]]:
    """The QR module grid for `data`, True for a dark module.

    Error correction M and the smallest version that holds the data — for ten
    digits that is version 1, 21 x 21. `border` is the quiet zone in modules:
    none for a label, where the layout keeps the zone clear itself, four for a
    sheet a phone camera reads off a table.
    """
    code = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, border=border)
    code.add_data(data)
    code.make(fit=True)
    return [[bool(module) for module in row] for row in code.get_matrix()]


def qr_image(data: str, mul: int, border: int = 0) -> Image.Image:
    """The same grid as a black-on-white mode «1» picture, `mul` pixels a module."""
    matrix = qr_matrix(data, border)
    size = len(matrix)
    grid = Image.new("1", (size, size), 1)
    grid.putdata([0 if dark else 255 for row in matrix for dark in row])
    return grid.resize((size * mul, size * mul), Image.Resampling.NEAREST)


_PROBE = ImageDraw.Draw(Image.new("1", (1, 1)))


@lru_cache(maxsize=64)
def _font_for_cell(bold: bool, cell_width: int) -> ImageFont.FreeTypeFont:
    """The point size whose advance is one printer character cell.

    Searched rather than derived: the advance-to-em ratio is a property of the
    font file, and a constant here would go stale the day the image ships a
    different DejaVu.
    """
    low, high = 4, cell_width * 4
    best = _mono_font(bold, low)
    while low <= high:
        middle = (low + high) // 2
        font = _mono_font(bold, middle)
        if round(_PROBE.textlength("0", font=font)) <= cell_width:
            best, low = font, middle + 1
        else:
            high = middle - 1
    return best


def render_items(items: Sequence[LabelItem], printer: PrinterRecord) -> Image.Image:
    """Placed strings, as pixels, for the browser preview.

    Black on white, at the exact dot size of the roll in that machine, drawn in
    a fixed-width face at the cell the printer will use — so what the owner
    approves on screen is the character grid the head will burn, not a nicer
    drawing of it.

    A font the table does not know falls back to `D`'s cell rather than raising.
    A preview drawn at the wrong size is a small wrong; a print form that shows
    an error because somebody added a font letter is a screen that stopped
    working.
    """
    image = Image.new("1", (printer.width_mm * DOTS_PER_MM, printer.height_mm * DOTS_PER_MM), 1)
    draw = ImageDraw.Draw(image)
    for item in items:
        if isinstance(item, QrItem):
            # Native or bitmap, the head burns the same modules; the preview
            # cannot tell the two apart and should not try.
            image.paste(qr_image(item.data, item.mul), (item.x, item.y))
            continue
        cell_width = EZPL_CELLS.get(item.font, (CELL_W, CELL_H))[0]
        draw.text(
            (item.x, item.y),
            item.text,
            font=_font_for_cell(item.bold, cell_width * item.mult),
            fill=0,
        )
    return image


def render_label(
    title: str,
    rows: list[LabelRow],
    printer: PrinterRecord,
    setting: TitleSetting = AUTO_TITLE,
) -> Image.Image:
    """The searched layout, as pixels."""
    plan = plan_label(title, rows, printer, setting)
    image = render_items(plan_items(plan), printer)
    # Carried on the image itself: the size that won the search is the one thing
    # about a rendered label that cannot be read back off the pixels, and «the
    # text got smaller when a line was added» is what a test has to check.
    image.info["title_mult"] = plan.title_mult
    image.info["body_mult"] = plan.body_mult
    return image


def label_png(image: Image.Image, scale: int = 3) -> bytes:
    """The same bitmap, as a PNG the browser can show.

    Scaled with NEAREST on purpose: the operator should see the actual dots,
    including the ones that will look ragged on the roll, rather than a smoothed
    picture that promises more than the head can burn.
    """
    preview = image.convert("L")
    if scale > 1:
        preview = preview.resize(
            (preview.width * scale, preview.height * scale), Image.Resampling.NEAREST
        )
    buffer = io.BytesIO()
    preview.save(buffer, format="PNG")
    return buffer.getvalue()


def mono_rows(image: Image.Image, set_bit_is_black: bool) -> tuple[bytes, int]:
    """Pack the bitmap as the `Q` command's raw rows, and say how wide a row is in bytes.

    Pillow packs mode «1» eight pixels to a byte, most significant bit first,
    with a **set bit meaning white**. The GoDEX EZPL manual gives `Q`'s width
    in bytes and its height in dots, with the rows straight after the command
    line; it does not say which bit is ink, so which way round the printer
    wants it is still what `printers.graphic_invert` decides — a black
    rectangle on the first print answers it.
    """
    packed = image.convert("1")
    raw = packed.tobytes()
    if set_bit_is_black:
        raw = bytes(byte ^ 0xFF for byte in raw)
    return raw, (packed.width + 7) // 8


def ezpl_graphic(image: Image.Image, printer: PrinterRecord) -> bytes:
    """One bitmap label — the diagnostic half of «Тестовий друк», and nothing else.

    Real runs go through `ezpl_text_label`, because a run built this way printed
    blank on the shop floor — sent then as EPL2's `GW`, which the GoDEX EZPL
    manual does not list («Ж-1g», 17.11.2026). This is kept, in the proven
    envelope and at one copy, spelled now as the manual's `Q`
    (`_graphic_command`), so that a single test print says whether the machine
    draws a picture at all: a label that is not blank means it does, and a
    black rectangle means `printers.graphic_invert` on the card.
    """
    job = bytearray(ezpl_setup(printer).encode("ascii"))
    job.extend(b"^L\r\n")
    job.extend(_graphic_command(image, 0, 0, printer))
    job.extend(b"E\r\n")
    job.extend(b"^L\r\nAD,1,1,1,1,0,0, \r\nE\r\n")
    return bytes(job)


def _graphic_command(image: Image.Image, x: int, y: int, printer: PrinterRecord) -> bytes:
    """One `Q` command: the bitmap at (x, y), packed the way the card says.

    `Q{x},{y},{bytes_per_row},{height}` and a CR, the raw rows, then CRLF —
    the form the generic GoDEX EZPL manual gives (its example is `Q40,10,2,8`
    and sixteen bytes). Until «Ж-1g» this sent `GW…,`, EPL2's «direct graphic
    write», which is on none of the manual's pages read; that is the likely
    reason it drew on none of the three Godex (21.08 and 10.10.2026).

    CR alone before the rows: the manual ends every command with CR, and an LF
    there could be read as the first data byte. The first byte of a label
    picture is white margin, and of a QR symbol a dark module, never `0x0A`,
    so either reading of the firmware prints it. Still unknown, and settled
    only by paper: which bit is black (`graphic_invert`), and whether (x, y)
    is the top-left corner — the manual says «left-bottom» of every object.

    Shared by the diagnostic label above and the bitmap unit QR, so the two
    spell `Q` identically and one printer-day answer covers both.
    """
    raw, bytes_per_row = mono_rows(image, set_bit_is_black=not printer.graphic_invert)
    header = f"Q{x},{y},{bytes_per_row},{image.height}".encode("ascii")
    return header + b"\r" + raw + b"\r\n"


# ==========================================
# THE UNIT LABEL («З-2», 11.09.2026)
# ==========================================
# One per assembled battery: a QR of the bare serial, the serial again for a
# person (since «З-12» its short form, «№ 2808»), the article and the day it
# was made. Read by a wedge scanner at every
# station after this one, so the symbol is the point of the label and the text
# is the fallback when the symbol is scuffed.

UNIT_QR_NATIVE = "native"
UNIT_QR_BITMAP = "bitmap"
UNIT_QR_MODES = (UNIT_QR_NATIVE, UNIT_QR_BITMAP)

# Read at render time, not at import, so switching the fallback on needs no
# rebuild — the «З-0» printer day may end with «native prints nothing on this
# machine» and the plant still has to label batteries that afternoon. Read from
# the backend env file, which the deploy workflow rewrites from scratch on every
# main push: a switch that has to outlive the next deploy belongs in the
# workflow, not in a hand edit on the server (docs/printing.md says how).
UNIT_QR_ENV = "UNIT_QR_RENDER"

# The Godex EZPL QR command, in its documented form
#   W{x},{y},{mode},{type},{ec},{mask},{mul},{len},{rotate} CRLF {data} CRLF
# NOT yet proven on these machines. There is no Godex manual in this repository
# and no label in the plant has ever carried a QR, so every value below is the
# documented form rather than a measurement — the same standing as font `G`'s
# cell above. The «З-0» printer day settles it: a diagnostic per render mode
# («Тестовий друк» with `unit_qr_mode`), and if the native one comes out blank
# the verdict is `UNIT_QR_RENDER=bitmap`, or a corrected constant here.
#
# The data-mode field is the least certain of them, so the native diagnostic
# prints one label per candidate in `QR_INPUT_MODES_TRIED` rather than one:
# a blank label in one data mode must not be read as «W does not work» when
# another mode would have printed. Numeric is the default because the payload
# is always ten ASCII digits (`unit_qr_items` refuses anything else), and
# numeric is the mode whose framing of digits is not in question. That the
# numbers below mean numeric, binary and mixed is the documented form, unseen.
QR_INPUT_NUMERIC = "1"
QR_INPUT_BINARY = "3"  # the `len` field already carries the byte count this mode needs
QR_INPUT_MIXED = "5"  # last on the diagnostic: its data framing is the least known
QR_INPUT_MODES_TRIED = (QR_INPUT_NUMERIC, QR_INPUT_BINARY, QR_INPUT_MIXED)
QR_MODE = QR_INPUT_NUMERIC  # unverified until the printer day, like the rest
QR_TYPE = "2"  # model 2, the QR every phone and wedge scanner reads
QR_EC = "M"  # 15 % error correction: a scuffed corner still scans
QR_MASK = "8"  # 8 = let the printer choose the mask pattern
QR_ROTATE = "0"

# Dots per module. Four is 0.5 mm at 203 dpi, the smallest a handheld wedge
# scanner reads reliably; eight is 1 mm, past which a bigger symbol only takes
# room from the text. Between them the layout takes the largest that fits.
QR_MIN_MUL = 4
QR_MAX_MUL = 8

# The quiet zone a scanner needs around the symbol, in modules, kept clear on
# the sides that face text. The edge of the roll does the job on the others.
QR_QUIET_MODULES = 4


def unit_qr_mode() -> str:
    """`native` or `bitmap`, from the environment at the moment of rendering.

    An unrecognised value prints natively and says so in the log. Refusing
    would stop every unit label in the plant over a typo in an env file; the
    native command is the primary and the log names what was ignored.
    """
    raw = os.getenv(UNIT_QR_ENV, "")
    value = raw.strip().lower() or UNIT_QR_NATIVE
    if value not in UNIT_QR_MODES:
        logger.warning(f"[ДРУК] {UNIT_QR_ENV}={raw!r} не розпізнано — QR друкується командою W.")
        return UNIT_QR_NATIVE
    return value


def _unit_text_mult(chars: int, rows: int, room_w: int, room_h: int) -> int | None:
    """The largest font-D multiplier at which `rows` lines of `chars` fit the room."""
    for mult in range(MAX_MULTIPLIER, 0, -1):
        pitch = round(CELL_H * mult * LINE_PITCH)
        if chars * CELL_W * mult <= room_w and CELL_H * mult + (rows - 1) * pitch <= room_h:
            return mult
    return None


def _unit_qr_alone(modules: int, label_w: int, label_h: int) -> int | None:
    """The largest module size at which the symbol alone, quiet zone and all, fits.

    Measured against the whole label, not the printable area inside the
    margins: a margin is blank, and blank is what a quiet zone is made of. On
    the 30 x 20 roll that is what decides the size, and it decides it the same
    way with the digits gone — a multiplier of 6 puts 126 dots of ink into 160
    of height and leaves 17 dots on each side, 2.8 modules against the four a
    scanner is promised; 5 leaves 27, which is 5.5. So taking the serial off
    the label does not buy the symbol a single dot (owner, 19.09.2026).
    """
    for mul in range(QR_MAX_MUL, QR_MIN_MUL - 1, -1):
        span = modules * mul + 2 * QR_QUIET_MODULES * mul
        if span <= label_w and span <= label_h:
            return mul
    return None


def _unit_qr_mul(
    modules: int, avail_w: int, avail_h: int, chars: int, rows: int, row_under: bool
) -> int | None:
    """The largest module size at which the symbol and its text column fit the roll."""
    for mul in range(QR_MAX_MUL, QR_MIN_MUL - 1, -1):
        side = modules * mul
        gap = QR_QUIET_MODULES * mul
        if side + (gap + CELL_H if row_under else 0) > avail_h:
            continue
        if _unit_text_mult(chars, rows, avail_w - side - gap, side) is None:
            continue
        return mul
    return None


def unit_serial_line(serial: str) -> str:
    """The unit label's line for a person («З-12»): «№ 2808» for `0000002808`.

    The symbol keeps the ten digits — that is what every wedge reads — and the
    line beside it carries the short form a person reads and types. Laid out in
    the room ten digits always had (`unit_qr_items` sizes the column by the
    serial, not by this line), so the symbol and the type size stay exactly
    what the printer days measured. A short form too long for «№ » inside those
    ten characters (a body past 99 999 999) drops the «№»; the diagnostic
    label's ten zeros have no short form and print whole, as does anything that
    is not a serial (the callers that print refuse one before this). A plain
    space after «№»: the head's cp1251 font is not promised a non-breaking one.
    """
    if serial == ALL_ZERO_SERIAL or not SERIAL_RE.fullmatch(serial):
        return serial
    short = short_serial(serial)
    line = f"№ {short}"
    return line if len(line) <= len(serial) else short


# The three layouts of the unit label, by name («НЛ-1b»: the drawn sticker
# carries the fields the roll's layout carries, so it asks which one that is).
UNIT_TIER_FULL = "full"
UNIT_TIER_COMPACT = "compact"
UNIT_TIER_TIGHT = "tight"


def _unit_qr_muls(
    serial: str, date_line: str, printer: PrinterRecord
) -> tuple[int | None, int | None]:
    """The full and the compact layout's module sizes on this roll (None: that layout does not fit)."""
    margin = MARGIN_MM * DOTS_PER_MM
    avail_w = printer.width_mm * DOTS_PER_MM - 2 * margin
    avail_h = printer.height_mm * DOTS_PER_MM - 2 * margin
    modules = len(qr_matrix(serial))
    column_chars = max(len(serial), len(date_line))
    full = _unit_qr_mul(modules, avail_w, avail_h, column_chars, 2, row_under=True)
    compact = _unit_qr_mul(modules, avail_w, avail_h, len(serial), 1, row_under=False)
    return full, compact


def unit_qr_tier(serial: str, date_text: str, printer: PrinterRecord) -> str:
    """Which layout `unit_qr_items` takes on this roll: «full», «compact» or «tight».

    The roll decides, never the text — the same two module sizes the builder
    computes. «tight» also for a roll too small even for it; the builder
    refuses that one in its own words.
    """
    if not SERIAL_RE.fullmatch(serial):
        raise ValueError(f"not a unit serial: {serial!r}")
    full, compact = _unit_qr_muls(serial, ezpl_field(date_text), printer)
    if compact is None:
        return UNIT_TIER_TIGHT
    if full is not None and full >= compact:
        return UNIT_TIER_FULL
    return UNIT_TIER_COMPACT


def unit_qr_items(
    serial: str,
    article: str,
    date_text: str,
    printer: PrinterRecord,
    mode: str | None = None,
    input_mode: str | None = None,
    title: TitleSetting = AUTO_TITLE,
) -> list[LabelItem]:
    """One unit label, laid out for the roll in whichever machine it goes to.

    Three layouts, and the roll decides between them, never the text:

    - **full** — the symbol top-left, the serial and the date beside it, the
      article across the whole width underneath. The 58 x 40 spec roll: 1 mm
      modules, a 21 mm symbol.
    - **compact** — the symbol and the serial beside it, nothing else. The
      65 x 20 battery roll, «З-0»'s pre-agreed third option: 20 mm of height is a
      symbol or three lines of text, not both.
    - **tight** — the symbol alone, centred on the label, nothing else. The
      30 x 20 badge roll the plant already buys, which the owner chose for the
      unit label on 19.09.2026 and, the same day, asked to carry the code and
      no digits. The digits were not what capped the symbol here — the quiet
      zone is (`_unit_qr_alone`) — so this costs nothing in module size and
      costs one thing in use: a scuffed code with no digits cannot be read out
      loud into the station's «Ввести серійний номер вручну», and the serial
      is then found in the run's own list, on the station, on the phone or in
      `label_runs`. Putting the digits back is this branch and nothing else.

    The full layout wins only when it does not cost the symbol a single dot of
    module size against the compact one — the QR is what every later station
    reads, so text never buys room from it. Tight is reached only when compact
    is impossible, so the two rolls above cannot move a byte because of it. A
    roll too small even for the tight layout at 0.5 mm modules — under about
    14.5 x 14.5 mm, the symbol and its four clear modules — is refused in
    `plan_label`'s own words.

    The article runs across the width under the symbol in font D at
    multiplier 1, on one line or — since «Ж-1e» — two (`title_lines`), when the
    second still fits the roll's height; one that fits neither is left off
    rather than run off the edge — the serial is what identifies the pack, the
    article is a courtesy to a person. Since «Ж-1f» the card's own `title`
    setting is tried first and honoured when its lines fit the width and the
    height; when they do not, the automatic order is tried, and only then is
    the article dropped — a setting made for the stickers never costs this
    label its article where the automatic layout would have printed one.

    `mode` and `input_mode` are for the diagnostic label; everything else
    passes None and gets `UNIT_QR_RENDER` and `QR_MODE`.
    """
    if not SERIAL_RE.fullmatch(serial):
        raise ValueError(f"not a unit serial: {serial!r}")
    chosen = unit_qr_mode() if mode is None else mode
    if chosen not in UNIT_QR_MODES:
        raise ValueError(f"unknown unit QR mode: {chosen!r}")
    bitmap = chosen == UNIT_QR_BITMAP

    margin = MARGIN_MM * DOTS_PER_MM
    avail_w = printer.width_mm * DOTS_PER_MM - 2 * margin
    avail_h = printer.height_mm * DOTS_PER_MM - 2 * margin
    modules = len(qr_matrix(serial))

    heading = ezpl_field(article)
    roll = f"{printer.width_mm}×{printer.height_mm}"
    # Candidates in the «Ж-1f» order: the card's setting, then the automatic
    # fit. The full layout below takes the first whose lines also fit the
    # roll's height.
    candidates: list[tuple[str, tuple[str, ...]]] = []
    if heading:
        try:
            chosen_fit = fit_title(heading, avail_w, title, roll)
        except TitleSettingError:
            chosen_fit = None
        if chosen_fit is not None:
            candidates.append(chosen_fit)
        if title != AUTO_TITLE:
            auto_fit = fit_title(heading, avail_w, AUTO_TITLE, roll)
            if auto_fit is not None and auto_fit not in candidates:
                candidates.append(auto_fit)
    date_line = ezpl_field(date_text)
    column_chars = max(len(serial), len(date_line))

    # The full layout is sized with its article row reserved whether or not
    # this article prints, so the choice of layout and the module size depend
    # on the roll alone. The position does not: the block is centred on the
    # ink it actually carries, as the big labels are, so an article that is
    # left off (or a longer one) moves the symbol by a few millimetres.
    full, compact = _unit_qr_muls(serial, date_line, printer)
    if compact is None:
        label_w = printer.width_mm * DOTS_PER_MM
        label_h = printer.height_mm * DOTS_PER_MM
        tight = _unit_qr_alone(modules, label_w, label_h)
        if tight is None:
            raise LabelOverflowError(
                "Наклейка занадто мала для друку. Перевірте розміри в картці принтера."
            )
        side = modules * tight
        return [
            QrItem((label_w - side) // 2, (label_h - side) // 2, tight, serial, bitmap, input_mode)
        ]

    if full is not None and full >= compact:
        side = modules * full
        gap = QR_QUIET_MODULES * full
        mult = _unit_text_mult(column_chars, 2, avail_w - side - gap, side) or 1
        pitch = round(CELL_H * mult * LINE_PITCH)
        article_font = EZPL_FONT
        article_lines: tuple[str, ...] | None = None
        for font, parts in candidates:
            cell_h = EZPL_CELLS[font][1]
            if side + gap + cell_h + (len(parts) - 1) * round(cell_h * LINE_PITCH) <= avail_h:
                article_font, article_lines = font, parts
                break
        article_w, article_h = EZPL_CELLS[article_font]
        article_pitch = round(article_h * LINE_PITCH)
        show_article = article_lines is not None
        article_chars = max((len(line) for line in article_lines or ()), default=0)
        block_w = max(side + gap + column_chars * CELL_W * mult, article_chars * article_w)
        if not show_article:
            block_w = side + gap + column_chars * CELL_W * mult
        block_h = side + (
            gap + article_h + (len(article_lines) - 1) * article_pitch if article_lines else 0
        )
        left = margin + (avail_w - block_w) // 2
        top = margin + (avail_h - block_h) // 2
        column_x = left + side + gap
        column_y = top + (side - (CELL_H * mult + pitch)) // 2
        items: list[LabelItem] = [
            QrItem(left, top, full, serial, bitmap, input_mode),
            TextItem(EZPL_FONT, column_x, column_y, mult, unit_serial_line(serial), True),
        ]
        if date_line:
            items.append(TextItem(EZPL_FONT, column_x, column_y + pitch, mult, date_line))
        for index, line in enumerate(article_lines or ()):
            items.append(
                TextItem(
                    article_font,
                    left,
                    top + side + gap + index * article_pitch,
                    1,
                    line,
                    role="title-cont" if index else "title",
                )
            )
        return items

    side = modules * compact
    gap = QR_QUIET_MODULES * compact
    mult = _unit_text_mult(len(serial), 1, avail_w - side - gap, side) or 1
    block_w = side + gap + len(serial) * CELL_W * mult
    left = margin + (avail_w - block_w) // 2
    top = margin + (avail_h - side) // 2
    return [
        QrItem(left, top, compact, serial, bitmap, input_mode),
        TextItem(
            EZPL_FONT,
            left + side + gap,
            top + (side - CELL_H * mult) // 2,
            mult,
            unit_serial_line(serial),
            True,
        ),
    ]


# ==========================================
# THE BADGE («Т-1», 03.10.2026)
# ==========================================
# A person's own sticker: the QR of their badge code and the name under it,
# on the 30 x 20 roll the plant buys. Scanned at a table, it seats the person
# and opens their cabinet there (`services/worker_badges.py`). The code is
# the credential, so nothing else that names the account is printed: no
# payroll number, no post.


def badge_name(full_name: str, chars: int) -> str:
    """The name under a badge's symbol, in at most `chars` characters.

    «Шевченко Тарас Петрович» reads «Шевченко Т.П.», then «Шевченко Т.» when
    that is too long, then the surname alone, cut. The name is how somebody
    tells their badge from a colleague's on the desk -- a courtesy, never the
    identity; the symbol is that.
    """
    parts = ezpl_field(full_name).split()
    if not parts or chars <= 0:
        return ""
    surname, rest = parts[0], parts[1:]
    initials = "".join(f"{part[0]}." for part in rest)
    for candidate in (f"{surname} {initials}", f"{surname} {initials[:2]}", surname):
        candidate = candidate.strip()
        if len(candidate) <= chars:
            return candidate
    return surname[:chars]


def badge_items(
    code: str, full_name: str, printer: PrinterRecord, mode: str | None = None
) -> list[LabelItem]:
    """One badge, laid out for the roll in whichever machine the `badge` kind points at.

    The symbol centred, the name centred under it, the block centred on the
    label with the quiet zone clear above the symbol and below the name. The
    module size is the largest that fits, never below the 0.5 mm floor a wedge
    scanner reads (`QR_MIN_MUL`); on the 30 x 20 roll that is 0.5 mm, a 10.5 mm
    symbol. `mode` follows the unit label's `UNIT_QR_RENDER`, so the printer
    verdict of «З-0» decides both.
    """
    if not code.isascii() or not code.isdigit():
        raise ValueError("a badge code is digits only")
    chosen = unit_qr_mode() if mode is None else mode
    if chosen not in UNIT_QR_MODES:
        raise ValueError(f"unknown unit QR mode: {chosen!r}")
    bitmap = chosen == UNIT_QR_BITMAP

    label_w = printer.width_mm * DOTS_PER_MM
    label_h = printer.height_mm * DOTS_PER_MM
    modules = len(qr_matrix(code))
    for mul in range(QR_MAX_MUL, QR_MIN_MUL - 1, -1):
        side = modules * mul
        quiet = QR_QUIET_MODULES * mul
        if side + 2 * quiet <= label_w and side + quiet + CELL_H + 2 * quiet <= label_h:
            break
    else:
        raise LabelOverflowError(
            "Наклейка занадто мала для бейджа. Перевірте розміри в картці принтера."
        )

    margin = MARGIN_MM * DOTS_PER_MM
    name = badge_name(full_name, (label_w - 2 * margin) // CELL_W)
    top = (label_h - (side + quiet + CELL_H)) // 2
    items: list[LabelItem] = [QrItem((label_w - side) // 2, top, mul, code, bitmap)]
    if name:
        items.append(
            TextItem(EZPL_FONT, (label_w - len(name) * CELL_W) // 2, top + side + quiet, 1, name)
        )
    return items
