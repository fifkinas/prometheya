"""The canvases: drawings saved whole, one `canvas_documents` row each.

Two documents live here, each with its own rules (`CanvasProfile`):

  * **the hall plan** (`hall`, «О-5», 26.09.2026) -- the shop floor;
  * **the personnel board** (`personnel`, «И-6», 08.10.2026) -- people placed
    in named frames, with notes and small tables, for the morning's
    distribution.

A drawing is a JSONB list of items and a version. Nothing else writes it, so
every rule an item must keep is here and nowhere else -- the table's
constraints only promise a list and a version.

An item is `{id, kind, x, y, w, h, z, payload}` in pixels of the constructor's
grid (40 px, the workbook's cell). The hall's kinds:

  * `zone` -- a labelled rectangle; its `letter` is the code prefix the
    constructor suggests for a table added inside it («О-3»: `s` soldering,
    `w` welding, `a` assembly, `p` packing …), and its `posts` («Я-4»,
    «Посади за замовчуванням») the posts every table inside it takes when its
    own card names nobody (`day_plan.rules_of`);
  * `workplace` -- a table: it names its `workplaces` row by id (the row is
    the one truth about code, label, kind and who sits there). Since «Я-19»
    (26.11.2026, plan P-161 D1) there is no table on paper: the server creates
    the row the moment a table is drawn (`create_table`), switched off, and a
    save that carries a `planned_code` is refused -- the schema refuses it too
    (`ck_canvas_documents_hall_no_paper`);
  * `feeder`, `rack` -- furniture with a label and no row;
  * `wall`, `door`, `window` -- a line from (x, y) to (x + w, y + h), so w and
    h may be negative there and nowhere else. A wall carries its `material`
    (brick, concrete, partition, glass) and `thickness` (thin, thick); a door
    the side its leaf `swing`s to («Я-3», 17.10.2026);
  * `room` («Я-3») -- a rectangle whose border is a wall of its `material` and
    `thickness` and whose inside is the floor; an optional `label`;
  * `fixture` («Я-3») -- equipment with no row: a tunnel, a belt, a machine, a
    column, a cabinet or another thing (`payload.kind`), and a `label`;
  * `text` -- a note on the plan.

A zone also carries its tint (`color`, one of eight names). A key an older
item lacks reads as its default: concrete, thick, left, graphite.

The board's kinds:

  * `person` -- a worker by id. The name and the post on the card are copied
    from the `workers` row by the server on every save, so they cannot drift
    or be forged; the copies are what keeps a card readable after the person
    is deleted;
  * `frame` -- a labelled rectangle behind the cards (the hall's zone without
    a letter);
  * `text` -- a note that keeps its line breaks;
  * `table` -- a small grid of text cells;
  * `workplace` -- a table of the floor by id («И-6d»), with the day's rule
    for it: `people` (up to three worker ids), `posts` (post codes) and a
    `note`. The rule is what `day_plan` reads at every seat; the card's place
    on the board decides nothing. Since «Я» (17.10.2026) a card may name a
    table still on paper by `planned_code` instead -- exactly one of the two --
    and such a card rules no station. Since «ТГ-1» the server adds
    `assigned_by_id`, who seated each person (`day_plan.stamp_authors`); a
    client's own value is dropped with every other unknown key.

The hall's scheme lies under every plan since «Я»: a table on the scheme IS
its card, so a save writes every card's box from the scheme (`_pin_cards`)
and the card keeps only the assignment. A card whose table has left the
scheme keeps the box it had.

The board is a set of documents since «И-6d»: `personnel` is «Типовий план»
and `personnel_YYYY_MM_DD` one day's own plan, created by its first save. A
day without a document reads as the default's items at version 0, so the
first save of a day starts from what the floor was running on.

A save names the version it was drawn over. A save over an older version is
refused with who saved the newer one and when -- two people arranging at once
are told, never merged and never silently overwritten.
"""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core import hall_codes, table_order
from core.errors import ConflictError, NotFoundError, ValidationError
from core.logger import logger
from core.plural import plural
from core.redis_client import redis_client
from core.schemas import post_label
from core.stealth import stealth_mask
from core.timeutils import now_kyiv, to_kyiv, today_kyiv
from database.models import (
    AdminActionLog,
    CanvasDocument,
    Role,
    Specialization,
    StationTablet,
    Worker,
    Workplace,
    WorkplaceBinding,
)
from services import day_plan, station_pages, station_tablets
from services.production_service import (
    JOURNAL_ACTION,
    _clean_posts,
    clean_workplace,
    workplace_dict,
)
from services.ws_manager import manager

HALL = "hall"
PERSONNEL = "personnel"
# The screens that draw the plan listen where the tables' own changes arrive.
TOPIC = "production"

# The workbook's plan, converted once by `scripts/seed_hall_from_xlsx.py`.
# Committed, so the plant seeds from the same file the tests read.
HALL_LAYOUT = Path(__file__).with_name("hall_layout.json")

ITEM_KINDS = (
    "room",
    "zone",
    "workplace",
    "feeder",
    "rack",
    "fixture",
    "wall",
    "door",
    "window",
    "text",
)
PERSONNEL_KINDS = ("person", "frame", "text", "table", "workplace")
LINE_KINDS = ("wall", "door", "window")
# «ЗВ-3»: packing is a scanning table too, the hall's zone «p».
STATION_KINDS = ("assembly", "welding", "soldering", "testing", "packing")
# «Я-3»: the closed lists the drawing chooses from. The first is the default an
# item without the key reads as.
MATERIALS = ("concrete", "brick", "partition", "glass")
THICKNESSES = ("thick", "thin")
SWINGS = ("left", "right")
ZONE_COLORS = ("graphite", "amber", "sky", "green", "sand", "lavender", "coral", "mint")
FIXTURE_KINDS = ("tunnel", "belt", "machine", "column", "cabinet", "other")

# Room for a hall ten times the workbook's, and a stop for a runaway client.
MAX_ITEMS = 2000
COORD_LIMIT = 100_000
SIZE_LIMIT = 20_000
Z_LIMIT = 10_000
LABEL_MAX = 60
TEXT_MAX = 300
NOTE_MAX = 80
# A note on the board is a paragraph or two, not one line on a plan.
BOARD_TEXT_MAX = 2000
# A table on the board is a roster or a schedule someone reads at arm's length;
# past this it belongs in a spreadsheet.
TABLE_MAX_ROWS = 20
TABLE_MAX_COLS = 10
CELL_MAX = 200
# A table card on the board («И-6d»): one person a table is the common case,
# three the most a bench seats across a day; the note is one line on the card.
PEOPLE_MAX = 3
POSTS_MAX = 20
WORKPLACE_NOTE_MAX = 120
# On top of every item cap: the hall's 123 items are kilobytes, and a document
# a megabyte long is a runaway client or a board nobody can read on a phone.
MAX_DOCUMENT_BYTES = 1024 * 1024
# The board autosaves every few seconds; the journal keeps one line per person
# per ten minutes, so a briefing reads as one entry and not as two hundred.
JOURNAL_THROTTLE_SECONDS = 600
BOARD_JOURNAL_ACTION = "Розподіл"

_ITEM_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,40}")
_CODE_RE = re.compile(r"[0-9a-z_]{1,16}")
_LETTER_RE = re.compile(r"[a-z]{1,3}")

# --- Sentences (NEW COPY) ---

UNKNOWN_DOCUMENT = "Такої схеми немає."
NOT_A_LIST = "{nom} має надійти списком елементів."
TOO_MANY_ITEMS = "На {loc} щонайбільше {limit} елементів - зараз {count}."
BAD_ITEM = "Елемент №{n} {gen} має неправильну будову: {why}."
DUPLICATE_ITEM_ID = "Два елементи {gen} мають однаковий ідентифікатор «{item_id}»."
UNKNOWN_KIND = "невідомий вид «{kind}»"
NO_SUCH_TABLE = "Столу №{workplace_id} немає - оновіть сторінку, його могли вимкнути чи змінити."
TABLE_TWICE = "Стіл «{label}» стоїть на схемі двічі - залиште одне місце."
# «Я-19»: a table on paper no longer exists. A page that still draws one is
# older than the server.
NO_PAPER_TABLES = (
    "заготовок більше немає - кожен стіл на схемі справжній; оновіть сторінку "
    "й додайте стіл кнопкою «Стіл»"
)
# «Я-19» D7: where a new table goes, and what stops it.
NO_SUCH_ZONE = "Такої зони на збереженій схемі немає - збережіть схему й спробуйте ще раз."
NO_CODE_NO_ZONE = "Введіть код столу або додайте стіл на схемі, усередині потрібної зони."
OFF_SCHEME = (
    "Стіл створено поза схемою: на схемі немає зони з його літерою - поставте його на схему."
)
ZONE_WITHOUT_LETTER = "У зони «{zone}» немає літери - введіть код столу."
CODE_TAKEN = "Код «{code}» уже має стіл «{label}» - оберіть інший код."
PUT_IN_CORNER = "Стіл поставлено в кут зони - переставте його на схемі."
# «Я-19» D8: taking a table away.
TABLE_HAS_DEVICE = "На столі стоїть {device} - спершу зніміть його."
TABLE_PLANNED = "За цим столом заплановано людей на {dates} - спершу пересадіть їх."
TABLE_SEATED_REMOVE = "За столом працює {name}. Звільніть стіл - тоді його можна прибрати."
# «Я-20» D4: «Повернути на схему» from «Прибрані».
TABLE_ALREADY_PLACED = "Стіл «{label}» уже стоїть на схемі залу."
DEFAULT_PLAN_WORDS = "«Типовий план»"
STALE_VERSION = (
    "{acc} вже зберіг {name} о {time} (версія {version}). Ваші зміни не записано - "
    "завантажте нову версію й повторіть."
)
STALE_VERSION_NAMELESS = (
    "{acc} вже зберегли о {time} (версія {version}). Ваші зміни не записано - "
    "завантажте нову версію й повторіть."
)
BOARD_GONE = "Дошки ще немає - оновіть сторінку й почніть з порожньої."
HALL_NOT_EMPTY = (
    "Схема залу вже не порожня: {count} {items}. З книги залу її заповнюють лише порожньою."
)
HALL_TOO_BIG = (
    "Схема завелика: {kb} КБ понад 1 МБ - приберіть частину елементів або скоротіть написи."
)
BOARD_TOO_BIG = "Дошка завелика: {kb} КБ понад 1 МБ - зменшіть таблиці або тексти."
NO_SUCH_WORKER = "Працівника з карткою №{worker_id} немає в базі - оновіть сторінку."
EXTERNAL_WORKER = "{name} - зовнішній партнер, не працівник заводу."
# A table card naming somebody archived or hidden since, or an id nobody holds.
# Never the name: the hidden are not named even in a refusal.
OFF_THE_FLOOR_ON_CARD = (
    "На картці столу «{label}» є людина, якої немає в списку працівників - приберіть її"
)
PERSON_TWICE = "{name} уже на дошці."
BOARD_TABLE_TWICE = "Стіл «{label}» стоїть на дошці двічі - залиште одну картку."
BOARD_STUB_TWICE = "Заготовка «{code}» стоїть на дошці двічі - залиште одну картку."
STUB_WORDS = "{code} (заготовка)"
BOARD_TABLE_OFF = (
    "Стіл «{label}» вимкнено - увімкніть його на «Столи» або приберіть картку з дошки."
)
PERSON_ON_TWO_TABLES = (
    "{name} закріплено і за столом «{first}», і за столом «{second}» - залиште один."
)
BOARD_UNKNOWN_POST = "Посади «{code}» немає в довіднику - оберіть посаду зі списку."
TABLE_CAPS = (
    f"таблиця - до {TABLE_MAX_ROWS} рядків і {TABLE_MAX_COLS} стовпців, "
    f"комірка до {CELL_MAX} знаків"
)


@dataclass(frozen=True)
class Words:
    """The document's noun in the four cases the sentences need."""

    nom: str
    gen: str
    loc: str
    acc: str


Payload = Callable[[str, dict[str, Any]], dict[str, Any]]
CrossCheck = Callable[[AsyncSession, list[dict[str, Any]], Sequence[Any]], Awaitable[None]]


@dataclass(frozen=True)
class CanvasProfile:
    """What makes one document's items valid, and what a save of it leaves behind."""

    key: str
    kinds: tuple[str, ...]
    words: Words
    payload: Payload
    check: CrossCheck
    too_big: str
    journal_action: str
    journal: Callable[[CanvasDocument, list[dict[str, Any]]], str]
    # The topic reason a save announces, or None for a page that polls.
    signal: str | None
    # A document the migration seeds is a 404 when missing; one made by its
    # first save reads as an empty version 0 until then.
    empty_when_missing: bool
    # Seconds between two journal lines of one person, or 0 for every save.
    journal_throttle: int


# =============================================================================
# Reads
# =============================================================================


def document_dict(document: CanvasDocument) -> dict[str, Any]:
    stamp = to_kyiv(document.updated_at)
    return {
        "key": document.doc_key,
        "version": document.version,
        "items": document.items,
        "updated_by_name": document.updated_by_name,
        "updated_at": stamp.isoformat() if stamp else None,
    }


def _empty(key: str) -> dict[str, Any]:
    """A document nobody has saved yet: version 0, nothing on it."""
    return {"key": key, "version": 0, "items": [], "updated_by_name": None, "updated_at": None}


async def _find(db: AsyncSession, key: str, *, lock: bool = False) -> CanvasDocument | None:
    query = select(CanvasDocument).where(CanvasDocument.doc_key == key)
    if lock:
        query = query.with_for_update()
    return (await db.execute(query)).scalar_one_or_none()


async def _document(db: AsyncSession, key: str, *, lock: bool = False) -> CanvasDocument:
    document = await _find(db, key, lock=lock)
    if document is None:
        raise NotFoundError(UNKNOWN_DOCUMENT)
    return document


def profile_for(key: str) -> CanvasProfile:
    """The rules of one document: a day's plan keeps the board's, under its own key."""
    if key.startswith(day_plan.DAY_PREFIX):
        return replace(PROFILES[PERSONNEL], key=key)
    return PROFILES[key]


async def load_document(db: AsyncSession, key: str) -> dict[str, Any]:
    profile = profile_for(key)
    document = await _find(db, key)
    if document is None:
        if key.startswith(day_plan.DAY_PREFIX):
            # A day nobody has planned yet is the default, offered as its
            # draft: the first save makes it the day's own («И-6d»).
            default = await _find(db, PERSONNEL)
            view = _empty(key)
            view["items"] = list(default.items or []) if default is not None else []
            view["from_default"] = True
            return view
        if profile.empty_when_missing:
            return _empty(key)
        raise NotFoundError(UNKNOWN_DOCUMENT)
    return document_dict(document)


async def load_scheme(db: AsyncSession) -> dict[str, Any]:
    """The hall's scheme as the board draws it under every plan: its version and items."""
    document = await _find(db, HALL)
    if document is None:
        return {"version": 0, "items": []}
    return {"version": document.version, "items": list(document.items or [])}


async def live_bindings(db: AsyncSession) -> dict[str, dict[str, Any]]:
    """Who sits at which table now, by workplace id: the open bindings, in one query."""
    rows = (
        await db.execute(
            select(WorkplaceBinding.workplace_id, Worker.full_name, WorkplaceBinding.bound_at)
            .join(Worker, Worker.id == WorkplaceBinding.worker_id)
            .where(WorkplaceBinding.released_at.is_(None))
        )
    ).all()
    live: dict[str, dict[str, Any]] = {}
    for workplace_id, full_name, bound_at in rows:
        since = to_kyiv(bound_at)
        live[str(workplace_id)] = {
            "full_name": full_name,
            "since": since.isoformat() if since else None,
        }
    return live


async def load_board(db: AsyncSession, key: str) -> dict[str, Any]:
    """A plan as «Розподіл» opens it («Я-1»): the document, the scheme under it, today's people.

    `live` is there only on today's own plan: who sits where now says
    nothing about «Типовий план» or another day.
    """
    view = await load_document(db, key)
    view["scheme"] = await load_scheme(db)
    if key == day_plan.day_key(today_kyiv()):
        view["live"] = await live_bindings(db)
    return view


async def board_days(db: AsyncSession, since: date) -> list[str]:
    """The days from `since` on that have a plan of their own, for the strip's dots."""
    keys = (
        await db.execute(
            select(CanvasDocument.doc_key).where(
                CanvasDocument.doc_key.startswith(day_plan.DAY_PREFIX, autoescape=True),
                CanvasDocument.doc_key >= day_plan.day_key(since),
            )
        )
    ).scalars()
    days = (day_plan.day_of(key) for key in keys)
    return sorted(day.isoformat() for day in days if day is not None)


async def board_tables(db: AsyncSession) -> dict[str, Any]:
    """What the board's table cards read live («И-6d»): every table, where the hall puts it.

    The label, the code and whether the table is on come from `workplaces`
    (one truth, as `person` reads the roster), in the scheme's order
    (`core.table_order`); `hall` is the table's box on the
    hall plan, or null when the hall does not place it -- the «Схема» mode
    offers «Поставити» for the tables that are on and have none. `posts` are
    the codes a card or a zone may name.
    """
    hall = await _find(db, HALL)
    # «Я-19» D5: the scheme's order, one helper for every list of tables.
    rows = table_order.order(
        (await db.execute(select(Workplace))).scalars().all(),
        hall.items if hall is not None else None,
    )
    boxes: dict[int, dict[str, int]] = {}
    for item in (hall.items if hall is not None else None) or []:
        payload = item.get("payload") or {}
        if item.get("kind") == "workplace" and isinstance(payload.get("workplace_id"), int):
            boxes[payload["workplace_id"]] = {k: item[k] for k in ("x", "y", "w", "h")}
    posts = (
        await db.execute(
            select(Specialization.code, Specialization.label_uk)
            .where(Specialization.is_retired.is_(False))
            .order_by(Specialization.display_order, Specialization.code)
        )
    ).all()
    return {
        "tables": [
            {
                "id": row.id,
                "code": row.code,
                "label_uk": row.label_uk,
                "station_kind": row.station_kind,
                "is_active": row.is_active,
                # «Я-19» D8: a table that never worked may be deleted outright.
                "can_delete": row.first_on_at is None,
                "hall": boxes.get(row.id),
            }
            for row in rows
        ],
        "posts": [{"code": code, "label_uk": label} for code, label in posts],
    }


async def hall_for_phone(db: AsyncSession) -> dict[str, Any] | None:
    """The hall drawing the cabinet's «Стіл» tab opens («П-10»), or None.

    None when there is nothing to draw -- the row missing or the plan still
    empty -- so the phone leaves the plan door out instead of showing an empty
    grid. Only the version and the items: who saved it last is the panel's
    business, not a worker's.
    """
    document = await _find(db, HALL)
    if document is None or not document.items:
        return None
    return {"version": document.version, "items": document.items}


# =============================================================================
# The item rules
# =============================================================================


def _int(item: dict[str, Any], name: str, low: int, high: int) -> int:
    value = item.get(name)
    # bool is an int in Python and never a coordinate.
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"«{name}» має бути цілим числом")
    if not low <= value <= high:
        raise ValueError(f"«{name}» поза межами {low}…{high}")
    return value


def _id_field(payload: dict[str, Any], name: str) -> int:
    value = payload.get(name)
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"«{name}» має бути цілим числом")
    return value


def _text(payload: dict[str, Any], name: str, limit: int, *, required: bool) -> str | None:
    value = payload.get(name)
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise ValueError(f"немає «{name}»")
        return None
    if not isinstance(value, str):
        raise ValueError(f"«{name}» має бути текстом")
    clean = " ".join(value.split())
    if len(clean) > limit:
        raise ValueError(f"«{name}» довший за {limit} символів")
    return clean


def _note(payload: dict[str, Any], name: str, limit: int) -> str:
    """A note that keeps its lines: spaces collapse inside a line, never across.

    One empty line is kept between paragraphs; a run of them, and the empty
    lines at either end, are what a pasted text brings and nobody meant.
    """
    value = payload.get(name)
    if value is not None and not isinstance(value, str):
        raise ValueError(f"«{name}» має бути текстом")
    lines = [" ".join(line.split()) for line in (value or "").splitlines()]
    kept: list[str] = []
    for line in lines:
        if line or (kept and kept[-1]):
            kept.append(line)
    while kept and not kept[-1]:
        kept.pop()
    clean = "\n".join(kept)
    if not clean:
        raise ValueError(f"немає «{name}»")
    if len(clean) > limit:
        raise ValueError(f"«{name}» довший за {limit} символів")
    return clean


def _rows(payload: dict[str, Any]) -> list[list[str]]:
    """A grid of single-line cells, every row padded to the widest one."""
    rows = payload.get("rows")
    if not isinstance(rows, list) or not rows:
        raise ValueError("«rows» має бути непорожнім списком рядків")
    if len(rows) > TABLE_MAX_ROWS:
        raise ValueError(TABLE_CAPS)
    grid: list[list[str]] = []
    for row in rows:
        if not isinstance(row, list):
            raise ValueError("кожен рядок таблиці має бути списком комірок")
        if len(row) > TABLE_MAX_COLS:
            raise ValueError(TABLE_CAPS)
        cells: list[str] = []
        for cell in row:
            if cell is None:
                cell = ""
            if not isinstance(cell, str):
                raise ValueError("комірка таблиці має бути текстом")
            clean = " ".join(cell.split())
            if len(clean) > CELL_MAX:
                raise ValueError(TABLE_CAPS)
            cells.append(clean)
        grid.append(cells)
    width = max(len(row) for row in grid) or 1
    return [row + [""] * (width - len(row)) for row in grid]


def _choice(payload: dict[str, Any], name: str, choices: tuple[str, ...], why: str) -> str:
    """One of a closed list; a missing key reads as the list's first («Я-3»)."""
    value = payload.get(name)
    if value is None:
        return choices[0]
    if not isinstance(value, str) or value not in choices:
        raise ValueError(f"{why} «{value}»")
    return value


def _hall_payload(kind: str, payload: dict[str, Any]) -> dict[str, Any]:
    """The payload a hall kind carries, and nothing else: unknown keys are dropped."""
    if kind == "zone":
        letter = payload.get("letter")
        if letter is not None and (not isinstance(letter, str) or not _LETTER_RE.fullmatch(letter)):
            raise ValueError("літера ділянки - від однієї до трьох малих латинських літер")
        return {
            "label": _text(payload, "label", LABEL_MAX, required=True),
            "letter": letter,
            "posts": _posts(payload, "щонайбільше {limit} посад на зону"),
            "color": _choice(payload, "color", ZONE_COLORS, "невідомий колір зони"),
        }

    if kind == "workplace":
        if "planned_code" in payload:
            raise ValueError(NO_PAPER_TABLES)
        if payload.get("workplace_id") is None:
            raise ValueError("стіл має посилатися на стіл із бази")
        return {"workplace_id": _id_field(payload, "workplace_id")}

    if kind in ("feeder", "rack"):
        return {"label": _text(payload, "label", LABEL_MAX, required=True)}

    if kind in ("wall", "room"):
        return {
            "label": _text(payload, "label", LABEL_MAX, required=False),
            "material": _choice(payload, "material", MATERIALS, "невідомий матеріал стіни"),
            "thickness": _choice(payload, "thickness", THICKNESSES, "невідома товщина стіни"),
        }

    if kind == "door":
        return {
            "label": _text(payload, "label", LABEL_MAX, required=False),
            "swing": _choice(payload, "swing", SWINGS, "невідомий бік, куди відчиняються двері"),
        }

    if kind == "fixture":
        if payload.get("kind") is None:
            raise ValueError("немає виду обладнання («kind»)")
        return {
            "kind": _choice(payload, "kind", FIXTURE_KINDS, "невідомий вид обладнання"),
            "label": _text(payload, "label", LABEL_MAX, required=False),
        }

    if kind == "window":
        return {"label": _text(payload, "label", LABEL_MAX, required=False)}

    # text
    return {"text": _text(payload, "text", TEXT_MAX, required=True)}


def _board_payload(kind: str, payload: dict[str, Any]) -> dict[str, Any]:
    """The payload a board kind carries. A person's copies are filled by `_check_people`."""
    if kind == "person":
        return {"worker_id": _id_field(payload, "worker_id")}
    if kind == "frame":
        return {"label": _text(payload, "label", LABEL_MAX, required=True)}
    if kind == "table":
        return {"rows": _rows(payload)}
    if kind == "workplace":
        return _workplace_card(payload)
    # text
    return {"text": _note(payload, "text", BOARD_TEXT_MAX)}


def _posts(payload: dict[str, Any], too_many: str) -> list[str]:
    """Post codes, trimmed and once each; whether they exist is the cross-check's."""
    posts = payload.get("posts")
    if posts is None:
        posts = []
    if not isinstance(posts, list) or any(not isinstance(p, str) for p in posts):
        raise ValueError("«posts» має бути списком кодів посад")
    clean = list(dict.fromkeys(p.strip() for p in posts if p.strip()))
    if len(clean) > POSTS_MAX:
        raise ValueError(too_many.format(limit=POSTS_MAX))
    return clean


def _workplace_card(payload: dict[str, Any]) -> dict[str, Any]:
    """A table card's rule: who may sit there, by name or by post, and a note.

    The table is named by its row (`workplace_id`) or, for a table still on
    paper, by the scheme's `planned_code` («Я-1») -- exactly one of the two.
    """
    workplace_id = payload.get("workplace_id")
    planned = payload.get("planned_code")
    if (workplace_id is None) == (planned is None):
        raise ValueError("стіл має або посилатися на стіл із бази, або мати код заготовки")
    if planned is not None and (not isinstance(planned, str) or not _CODE_RE.fullmatch(planned)):
        raise ValueError("код заготовки - латиниця, цифри й підкреслення, до 16 символів")
    people = payload.get("people")
    if people is None:
        people = []
    if not isinstance(people, list) or any(
        not isinstance(p, int) or isinstance(p, bool) for p in people
    ):
        raise ValueError("«people» має бути списком номерів карток")
    if len(set(people)) != len(people):
        raise ValueError("одна людина двічі на одному столі")
    if len(people) > PEOPLE_MAX:
        raise ValueError(f"за столом щонайбільше {PEOPLE_MAX} людини")
    which: dict[str, Any] = (
        {"workplace_id": _id_field(payload, "workplace_id")}
        if workplace_id is not None
        else {"planned_code": planned}
    )
    posts = _posts(payload, "щонайбільше {limit} посад на стіл")
    card = {
        **which,
        "people": people,
        "posts": posts,
        "note": _text(payload, "note", WORKPLACE_NOTE_MAX, required=False),
    }
    # «Будь-хто» said on the card in a zone that names posts (review, low b):
    # kept only while the card names nobody and no post -- otherwise it means
    # nothing.
    if payload.get("open_to_all") is True and not people and not posts:
        card["open_to_all"] = True
    return card


def _item(n: int, raw: Any, profile: CanvasProfile | None = None) -> dict[str, Any]:
    profile = profile or PROFILES[HALL]
    if not isinstance(raw, dict):
        raise ValidationError(BAD_ITEM.format(n=n, gen=profile.words.gen, why="це не об'єкт"))
    try:
        item_id = raw.get("id")
        if not isinstance(item_id, str) or not _ITEM_ID_RE.fullmatch(item_id):
            raise ValueError("ідентифікатор - до 40 латинських літер, цифр, «_» чи «-»")
        kind = raw.get("kind")
        if kind not in profile.kinds:
            raise ValueError(UNKNOWN_KIND.format(kind=kind))
        x = _int(raw, "x", -COORD_LIMIT, COORD_LIMIT)
        y = _int(raw, "y", -COORD_LIMIT, COORD_LIMIT)
        if kind in LINE_KINDS:
            w = _int(raw, "w", -SIZE_LIMIT, SIZE_LIMIT)
            h = _int(raw, "h", -SIZE_LIMIT, SIZE_LIMIT)
            if w == 0 and h == 0:
                raise ValueError("лінія без довжини")
        else:
            w = _int(raw, "w", 1, SIZE_LIMIT)
            h = _int(raw, "h", 1, SIZE_LIMIT)
        z = _int(raw, "z", -Z_LIMIT, Z_LIMIT)
        payload = raw.get("payload")
        if payload is not None and not isinstance(payload, dict):
            raise ValueError("«payload» має бути об'єктом")
        clean = profile.payload(kind, payload or {})
    except ValueError as exc:
        raise ValidationError(BAD_ITEM.format(n=n, gen=profile.words.gen, why=exc)) from None
    return {"id": item_id, "kind": kind, "x": x, "y": y, "w": w, "h": h, "z": z, "payload": clean}


async def _check_tables(
    db: AsyncSession, items: list[dict[str, Any]], previous: Sequence[Any] = ()
) -> None:
    """The tables against `workplaces`: each a real row, each once.

    A zone's posts («Я-4») must be posts of the directory, as a card's are.
    """
    await _check_known_posts(
        db, [code for item in items if item["kind"] == "zone" for code in item["payload"]["posts"]]
    )
    linked_ids = [item["payload"]["workplace_id"] for item in items if item["kind"] == "workplace"]
    rows = (await db.execute(select(Workplace).where(Workplace.id.in_(linked_ids)))).scalars()
    by_id = {row.id: row for row in rows}

    placed: set[int] = set()
    for workplace_id in linked_ids:
        row = by_id.get(workplace_id)
        if row is None:
            raise ValidationError(NO_SUCH_TABLE.format(workplace_id=workplace_id))
        if workplace_id in placed:
            raise ValidationError(TABLE_TWICE.format(label=row.label_uk))
        placed.add(workplace_id)


async def _check_known_posts(db: AsyncSession, codes: Sequence[str]) -> None:
    """Every code names a post of the directory, or the first that does not is refused."""
    if not codes:
        return
    known = set(
        (
            await db.execute(select(Specialization.code).where(Specialization.code.in_(set(codes))))
        ).scalars()
    )
    for code in codes:
        if code not in known:
            raise ValidationError(BOARD_UNKNOWN_POST.format(code=code))


async def _check_people(
    db: AsyncSession, items: list[dict[str, Any]], previous: Sequence[Any] = ()
) -> None:
    """Every card names a worker of the plant, once, and carries the server's copies.

    The copies are rewritten from `workers` on every save. A card the board
    already held keeps its stored copies when its worker is gone or has since
    become an external partner -- otherwise one deleted card would refuse
    every save until somebody found and removed it. Only a card being placed
    now must name a living plant worker.
    """
    people = [item for item in items if item["kind"] == "person"]
    if not people:
        return
    ids = {item["payload"]["worker_id"] for item in people}
    rows = (
        await db.execute(
            select(Worker.id, Worker.full_name, Worker.specialization, Role.is_external)
            .outerjoin(Role, Role.code == Worker.system_role)
            .where(Worker.id.in_(ids))
        )
    ).all()
    by_id = {row.id: row for row in rows}
    stored: dict[int, dict[str, Any]] = {}
    for entry in previous:
        if isinstance(entry, dict) and entry.get("kind") == "person":
            payload = entry.get("payload") or {}
            if isinstance(payload.get("worker_id"), int):
                stored[payload["worker_id"]] = payload

    seen: set[int] = set()
    for item in people:
        worker_id = item["payload"]["worker_id"]
        row = by_id.get(worker_id)
        kept = stored.get(worker_id)
        name = row.full_name if row is not None else (kept or {}).get("name_copy") or "-"
        if worker_id in seen:
            raise ValidationError(PERSON_TWICE.format(name=name))
        seen.add(worker_id)
        if row is not None and not (row.is_external and kept is None):
            item["payload"] = {
                "worker_id": worker_id,
                "name_copy": row.full_name,
                "post_copy": post_label(row.specialization),
            }
        elif kept is not None:
            item["payload"] = {
                "worker_id": worker_id,
                "name_copy": kept.get("name_copy") or "",
                "post_copy": kept.get("post_copy") or "",
            }
        elif row is None:
            raise ValidationError(NO_SUCH_WORKER.format(worker_id=worker_id))
        else:
            raise ValidationError(EXTERNAL_WORKER.format(name=row.full_name))


async def _check_board_tables(
    db: AsyncSession, items: list[dict[str, Any]], previous: Sequence[Any] = ()
) -> None:
    """Every table card names a table of the floor once, and real people and posts.

    A card the previous version already held keeps its table when that table
    has since been switched off -- one bench switched off must not refuse
    every save of the plan until somebody finds its card. A table that stands
    on the scheme is plannable switched off too («Я», review D1): the seed
    makes 56 such benches whose PC is on its way, and the manager seats people
    on them ahead -- the station seats nobody at a table that is off anyway.
    Only a card placed now, off the scheme, must name a table that is on.

    A card for a table still on paper («Я-1») is named by its code once. It is
    never re-keyed here: the one place a stub's cards follow it to its row is
    the hall save that makes the stub a table (`_rekey_plans`). Every card
    then takes its box from the scheme (`_pin_cards`).
    """
    cards = [item for item in items if item["kind"] == "workplace"]
    if not cards:
        return
    scheme = await _find(db, HALL)
    scheme_items = list(scheme.items or []) if scheme is not None else []
    on_scheme = set(day_plan.scheme_boxes(scheme_items))
    held: set[Any] = set()
    for entry in previous:
        if isinstance(entry, dict) and entry.get("kind") == "workplace":
            held.add((entry.get("payload") or {}).get("workplace_id"))

    stubs = [card for card in cards if "planned_code" in card["payload"]]
    ids = {card["payload"]["workplace_id"] for card in cards if "workplace_id" in card["payload"]}
    rows = (await db.execute(select(Workplace).where(Workplace.id.in_(ids)))).scalars().all()
    tables = {row.id: row for row in rows}

    seen_codes: set[str] = set()
    for card in stubs:
        code = card["payload"]["planned_code"]
        if code in seen_codes:
            raise ValidationError(BOARD_STUB_TWICE.format(code=code))
        seen_codes.add(code)

    seen: set[int] = set()
    for card in cards:
        workplace_id = card["payload"].get("workplace_id")
        if workplace_id is None:
            continue
        row = tables.get(workplace_id)
        if row is None:
            raise ValidationError(NO_SUCH_TABLE.format(workplace_id=workplace_id))
        if workplace_id in seen:
            raise ValidationError(BOARD_TABLE_TWICE.format(label=row.label_uk))
        seen.add(workplace_id)
        if not row.is_active and workplace_id not in held and workplace_id not in on_scheme:
            raise ValidationError(BOARD_TABLE_OFF.format(label=row.label_uk))

    def label_of(card: dict[str, Any]) -> str:
        payload = card["payload"]
        if "workplace_id" in payload:
            return tables[payload["workplace_id"]].label_uk
        return STUB_WORDS.format(code=payload["planned_code"])

    people = {pid for card in cards for pid in card["payload"]["people"]}
    if people:
        worker_rows = (
            await db.execute(
                select(Worker.id, Worker.full_name, Role.is_external)
                .outerjoin(Role, Role.code == Worker.system_role)
                .where(Worker.id.in_(people), *day_plan.on_the_floor())
            )
        ).all()
        workers = {row.id: row for row in worker_rows}
        placed: dict[int, str] = {}
        for card in cards:
            label = label_of(card)
            for pid in card["payload"]["people"]:
                person = workers.get(pid)
                if person is None:
                    # Archived, hidden or never there: one nameless sentence for
                    # all three, so a save cannot tell a hidden card from no card
                    # («И-6» review, the stealth rule of N4).
                    raise ValidationError(OFF_THE_FLOOR_ON_CARD.format(label=label))
                if person.is_external:
                    raise ValidationError(EXTERNAL_WORKER.format(name=person.full_name))
                if pid in placed:
                    raise ValidationError(
                        PERSON_ON_TWO_TABLES.format(
                            name=person.full_name, first=placed[pid], second=label
                        )
                    )
                placed[pid] = label

    await _check_known_posts(db, [code for card in cards for code in card["payload"]["posts"]])
    _pin_cards(cards, scheme_items)


def _pin_cards(cards: list[dict[str, Any]], scheme: Any) -> None:
    """Every card whose table stands on the scheme takes the scheme's box («Я-1»).

    The client draws the card from the scheme too, so a stale copy never shows;
    this keeps the stored copy honest for the export, the frame label and the
    print. A card whose table has left the scheme keeps the box it had.
    """
    by_id: dict[int, dict[str, Any]] = {}
    by_code: dict[str, dict[str, Any]] = {}
    for item in scheme or []:
        if not isinstance(item, dict) or item.get("kind") != "workplace":
            continue
        payload = item.get("payload") or {}
        if isinstance(payload.get("workplace_id"), int):
            by_id[payload["workplace_id"]] = item
        elif isinstance(payload.get("planned_code"), str):
            by_code[payload["planned_code"]] = item
    for card in cards:
        payload = card["payload"]
        hall_item = (
            by_id.get(payload["workplace_id"])
            if "workplace_id" in payload
            else by_code.get(payload["planned_code"])
        )
        if hall_item is not None:
            for key in ("x", "y", "w", "h"):
                card[key] = hall_item[key]


async def _check_board(
    db: AsyncSession, items: list[dict[str, Any]], previous: Sequence[Any] = ()
) -> None:
    await _check_people(db, items, previous)
    await _check_board_tables(db, items, previous)


async def clean_items(
    db: AsyncSession,
    raw: Any,
    profile: CanvasProfile | None = None,
    previous: Sequence[Any] = (),
) -> list[dict[str, Any]]:
    """Every item checked against its profile, then the document against the database."""
    profile = profile or PROFILES[HALL]
    words = profile.words
    if not isinstance(raw, list):
        raise ValidationError(NOT_A_LIST.format(nom=words.nom))
    if len(raw) > MAX_ITEMS:
        raise ValidationError(TOO_MANY_ITEMS.format(loc=words.loc, limit=MAX_ITEMS, count=len(raw)))

    items = [_item(n, entry, profile) for n, entry in enumerate(raw, start=1)]

    seen_ids: set[str] = set()
    for item in items:
        if item["id"] in seen_ids:
            raise ValidationError(DUPLICATE_ITEM_ID.format(gen=words.gen, item_id=item["id"]))
        seen_ids.add(item["id"])

    await profile.check(db, items, previous)

    size = len(json.dumps(items, ensure_ascii=False).encode("utf-8"))
    if size > MAX_DOCUMENT_BYTES:
        raise ValidationError(profile.too_big.format(kb=size // 1024))
    return items


# =============================================================================
# Writes
# =============================================================================


async def _notify(reason: str) -> None:
    """After the commit. A lost signal is covered by the screens' own refetch."""
    try:
        await manager.notify_topic(TOPIC, reason)
    except Exception as exc:
        logger.warning("[HALL] Topic signal failed: %s", exc)


async def _stale(
    db: AsyncSession,
    actor: Worker,
    document: CanvasDocument,
    profile: CanvasProfile | None = None,
) -> ConflictError:
    """The 409 over a newer drawing. A saver hidden from `actor` is left out of the sentence."""
    profile = profile or PROFILES[HALL]
    mask = await stealth_mask(db, actor)
    saver = mask.author(document.updated_by_name)
    named = bool(saver) and saver != mask.word
    stamp = to_kyiv(document.updated_at)
    time = stamp.strftime("%H:%M %d.%m") if stamp else "-"
    template = STALE_VERSION if named else STALE_VERSION_NAMELESS
    return ConflictError(
        template.format(
            acc=profile.words.acc,
            name=saver,
            time=time,
            version=document.version,
        ),
        code="stale_version",
    )


def _count_tables(items: list[dict[str, Any]]) -> int:
    """How many tables stand in the hall."""
    return sum(1 for item in items if item["kind"] == "workplace")


def _hall_journal(document: CanvasDocument, items: list[dict[str, Any]]) -> str:
    return (
        f"Зберіг схему залу: версія {document.version}, елементів {len(items)}, "
        f"столів {_count_tables(items)}"
    )


def _board_journal(document: CanvasDocument, items: list[dict[str, Any]]) -> str:
    counts = dict.fromkeys(PERSONNEL_KINDS, 0)
    for item in items:
        counts[item["kind"]] += 1
    day = day_plan.day_of(document.doc_key)
    what = (
        f"Змінив план розподілу на {day.strftime('%d.%m.%Y')}"
        if day is not None
        else "Змінив дошку розподілу персоналу"
    )
    line = (
        f"{what}: версія {document.version}, "
        f"людей {counts['person']}, рамок {counts['frame']}, "
        f"текстів {counts['text']}, таблиць {counts['table']}"
    )
    if counts["workplace"]:
        line += f", столів {counts['workplace']}"
    return line


async def _journal_due(profile: CanvasProfile, actor: Worker) -> bool:
    """Whether this save writes a journal line, or falls inside the person's quiet window.

    Redis down -> every save journals: a louder journal is the safe failure.
    """
    if not profile.journal_throttle:
        return True
    key = f"canvas_journal:{profile.key}:{actor.id}"
    try:
        return bool(await redis_client.set(key, "1", nx=True, ex=profile.journal_throttle))
    except Exception as exc:
        logger.warning("[CANVAS] Journal throttle unavailable, journaling: %s", exc)
        return True


async def _first_save(
    db: AsyncSession, profile: CanvasProfile, actor: Worker, items: list[dict[str, Any]]
) -> CanvasDocument:
    """Create the row at version 1. A second first save meets the row and reads the 409."""
    inserted = (
        await db.execute(
            pg_insert(CanvasDocument)
            .values(
                doc_key=profile.key,
                items=items,
                version=1,
                updated_by_name=actor.full_name,
                updated_at=now_kyiv(),
            )
            .on_conflict_do_nothing(constraint="uq_canvas_documents_key")
            .returning(CanvasDocument.id)
        )
    ).scalar_one_or_none()
    document = await _document(db, profile.key, lock=True)
    if inserted is None:
        raise await _stale(db, actor, document, profile)
    return document


async def save_document(
    db: AsyncSession, actor: Worker, key: str, version: int, raw_items: Any
) -> dict[str, Any]:
    """Replace the drawing, provided it was drawn over the version stored now."""
    profile = profile_for(key)
    document = await _find(db, key, lock=True)
    # What the floor ran on before this save -- the baseline of the plan's
    # signal («И-6d»), and the cards a save may keep although their table or
    # their person has gone since.
    before: list[dict[str, Any]] = []
    if document is None:
        if not profile.empty_when_missing:
            raise NotFoundError(UNKNOWN_DOCUMENT)
        if version != 0:
            raise ConflictError(BOARD_GONE, code="stale_version")
        if key.startswith(day_plan.DAY_PREFIX):
            default = await _find(db, PERSONNEL)
            before = list(default.items or []) if default is not None else []
        items = await clean_items(db, raw_items, profile, before)
        if day_plan.is_board_key(key):
            day_plan.stamp_authors(items, before, actor.id)
        document = await _first_save(db, profile, actor, items)
    else:
        if version != document.version:
            raise await _stale(db, actor, document, profile)
        before = list(document.items or [])
        items = await clean_items(db, raw_items, profile, before)
        if day_plan.is_board_key(key):
            day_plan.stamp_authors(items, before, actor.id)
        document.items = items
        document.version += 1
    document.updated_by_name = actor.full_name
    document.updated_at = now_kyiv()
    if await _journal_due(profile, actor):
        db.add(
            AdminActionLog(
                admin_name=actor.full_name,
                action_type=profile.journal_action,
                description=profile.journal(document, items),
            )
        )
    await db.commit()
    await db.refresh(document)
    view = document_dict(document)

    if profile.signal:
        await _notify(profile.signal)
    if day_plan.is_board_key(key):
        await _plan_saved(db, key, before, items)
    elif key == HALL:
        await _scheme_saved(db, before, items)
    return view


async def _plan_saved(
    db: AsyncSession, key: str, before: list[dict[str, Any]], after: list[dict[str, Any]]
) -> None:
    """After a board save: the seat cache forgotten, and the floor told what changed («И-6d»).

    Only the document the floor runs on today reaches a table -- today's own
    plan, or the default while today has none -- and only the tables whose
    rule changed are signalled; the station refetches its view on the signal,
    so the plan line and the lock arrive within a couple of seconds.
    """
    await day_plan.drop_cache(key)
    today = day_plan.day_key(today_kyiv())
    if key != today and (key != PERSONNEL or await _find(db, today) is not None):
        return
    scheme = (await load_scheme(db))["items"]
    await _signal_tables(db, day_plan.changed_tables(before, after, scheme, scheme))


async def _scheme_saved(
    db: AsyncSession, before: list[dict[str, Any]], after: list[dict[str, Any]]
) -> None:
    """After a hall save: the seat cache forgotten, and the tables whose zone rule moved told.

    A zone's posts («Я-4») live on the scheme, so a hall save changes rules
    the way a board save does: today's plan is read once and compared over
    the two schemes.
    """
    await day_plan.drop_cache()
    _key, items, _scheme = await day_plan.effective_plan(db, today_kyiv())
    await _signal_tables(db, day_plan.changed_tables(items, items, before, after))


async def _signal_tables(db: AsyncSession, changed: set[int]) -> None:
    """`station:{code}` told «plan» for every table whose rule changed."""
    if not changed:
        return
    codes = (await db.execute(select(Workplace.code).where(Workplace.id.in_(changed)))).scalars()
    for code in codes:
        try:
            await manager.notify_topic(f"station:{code}", "plan")
        except Exception as exc:
            logger.warning("[DAY PLAN] Station signal %s failed: %s", code, exc)


def load_hall_layout() -> list[dict[str, Any]]:
    """The workbook's plan as items, before any table on it has a row."""
    with HALL_LAYOUT.open(encoding="utf-8") as handle:
        layout: dict[str, Any] = json.load(handle)
    items: list[dict[str, Any]] = layout["items"]
    return items


async def seed_hall(
    db: AsyncSession, actor: Worker, *, replace: bool = False, version: int | None = None
) -> dict[str, Any]:
    """Fill an empty hall plan from the workbook («СХЕМА ЗАЛУ НАРЯД.xlsx», v2 sheets).

    A plan that is not empty is refused unless the caller asks to `replace`
    it («Перезаповнити зі схеми заводу», «Я-2») naming the version it saw:
    then the whole drawing is the workbook's again -- nothing drawn by hand is
    merged in. The rows are never touched beyond what a first seed does.

    Every table the workbook draws becomes a `workplaces` row here, switched
    off and never on (`first_on_at` NULL): a row that is off is on no QR sheet
    and takes no scan, so nothing on the floor changes until somebody switches
    a table on or puts a device on it. Since «Я-19» there is no table on paper,
    so the layout's `planned_code` is only the file's own spelling of the code
    and every table is minted, not only the benches. A code that already has a
    row is linked, not duplicated, and that row is left exactly as it was
    (`INSERT … ON CONFLICT`, invariant 8).
    """
    document = await _document(db, HALL, lock=True)
    if document.items and not replace:
        count = len(document.items)
        items_word = plural(count, "елемент", "елементи", "елементів")
        raise ConflictError(HALL_NOT_EMPTY.format(count=count, items=items_word))
    if replace and version != document.version:
        raise await _stale(db, actor, document)
    before = list(document.items or [])

    layout = load_hall_layout()
    fields_by_code: dict[str, dict[str, Any]] = {}
    for item in layout:
        payload = item["payload"]
        payload.pop("mint", None)
        if item["kind"] != "workplace":
            continue
        fields = clean_workplace(
            payload["planned_code"], payload.get("station_kind"), payload.get("label_uk") or ""
        )
        fields_by_code[payload["planned_code"]] = fields

    created = 0
    if fields_by_code:
        created = len(
            (
                await db.execute(
                    pg_insert(Workplace)
                    .values(
                        [
                            {**fields, "is_active": False, "first_on_at": None}
                            for fields in fields_by_code.values()
                        ]
                    )
                    .on_conflict_do_nothing(constraint="uq_workplaces_code")
                    .returning(Workplace.id)
                )
            ).all()
        )
    clean_codes = [fields["code"] for fields in fields_by_code.values()]
    by_clean = {
        row.code: row.id
        for row in await db.execute(
            select(Workplace.code, Workplace.id).where(Workplace.code.in_(clean_codes))
        )
    }
    for item in layout:
        if item["kind"] == "workplace":
            code = fields_by_code[item["payload"]["planned_code"]]["code"]
            item["payload"] = {"workplace_id": by_clean[code]}
    linked = len(fields_by_code) - created

    items = await clean_items(db, layout)
    document.items = items
    document.version += 1
    document.updated_by_name = actor.full_name
    document.updated_at = now_kyiv()
    on_plan = _count_tables(items)
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type=JOURNAL_ACTION,
            description=(
                f"{'Перезаповнив' if before else 'Заповнив'} схему залу з книги залу: "
                f"елементів {len(items)}, "
                f"створено вимкнених столів {created}, прив'язано наявних {linked}"
            ),
        )
    )
    await db.commit()
    await db.refresh(document)
    view = document_dict(document)
    view["seeded"] = {"created": created, "linked": linked, "tables": on_plan, "planned": 0}

    await _notify("workplaces")
    await _scheme_saved(db, before, items)
    return view


async def mint_paper_tables(db: AsyncSession, actor: Worker, *, version: int) -> dict[str, Any]:
    """«Створити всі заготовки» («Я-7»): nothing to do since «Я-19».

    The migration `d4a9e2c7b158` made every table on paper a row, and the
    schema keeps paper off the scheme, so the press has nothing left to mint.
    The route stays one release for a page older than the server, answering
    what the press always answered when nothing was on paper: the document as
    it is, its version unchanged. The release after removes the route.
    """
    document = await _document(db, HALL)
    if version != document.version:
        raise await _stale(db, actor, document)
    view = document_dict(document)
    view["minted"] = {"created": 0, "linked": 0, "skipped": []}
    return view


# =============================================================================
# «Я-19»: the server creates a table where it stands, and takes it away
# =============================================================================


def _zones_in_reading_order(items: Sequence[Any]) -> list[dict[str, Any]]:
    zones = [item for item in items if isinstance(item, dict) and item.get("kind") == "zone"]
    return sorted(zones, key=lambda zone: (int(zone.get("y") or 0), int(zone.get("x") or 0)))


def _zone_for(
    items: Sequence[Any], zone_item_id: str | None, code: str | None
) -> dict[str, Any] | None:
    """The zone a new table goes into: named by its item id, or by the code's letter.

    A zone named and not on the saved scheme is refused -- the page drew over a
    scheme that has changed. A code whose letter no zone carries gives None:
    the table is made off the scheme («Поза схемою»), never refused for it.
    """
    if zone_item_id is not None:
        for item in items:
            if (
                isinstance(item, dict)
                and item.get("kind") == "zone"
                and item.get("id") == zone_item_id
            ):
                return item
        raise ValidationError(NO_SUCH_ZONE)
    letter = hall_codes.letter_of_code(code or "")
    for zone in _zones_in_reading_order(items):
        if letter is not None and (zone.get("payload") or {}).get("letter") == letter:
            return zone
    return None


def _new_item_id(items: Sequence[Any], code: str) -> str:
    taken = {item.get("id") for item in items if isinstance(item, dict)}
    base = f"wp-{code}"
    if base not in taken:
        return base
    n = 2
    while f"{base}-{n}" in taken:
        n += 1
    return f"{base}-{n}"


async def create_table(
    db: AsyncSession,
    actor: Worker,
    *,
    zone_item_id: str | None = None,
    x: int | None = None,
    y: int | None = None,
    code: str | None = None,
    label_uk: str | None = None,
    station_kind: str | None = None,
    kind_given: bool = False,
    allowed_posts: list[str] | None = None,
    version: int | None = None,
) -> dict[str, Any]:
    """A new table: its row and its place on the hall's scheme, in one transaction (P-161 D7).

    The zone is named by its item id (the scheme) or, for the «Столи» form
    that knows only a code, read from the code's letter -- the first zone with
    that letter in reading order. Without a code the zone's letter suggests
    one (`hall_codes.suggest_code`); the stage follows the letter unless the
    caller said one (`kind_given`), and the name starts as «Пайка 1_3». With
    `x` and `y` the table stands there (snapped to the half-cell grid);
    without them it takes the first free cell of the zone, and a full zone
    gives its corner and the sentence that says so -- placement never refuses.
    A code whose letter no zone carries makes the table off the scheme, and
    the sentence says that too. The row is created switched off and never on
    (D1).

    `version`, when given, is the scheme version the caller drew over; a newer
    one is the 409 a save meets. The document is locked first, its version
    bumped and the floor told, as a save does. The answer is the table's row
    (the shape `PUT /workplaces/{id}` answers) plus `item`, `hall` and
    `notice`.
    """
    document = await _document(db, HALL, lock=True)
    if version is not None and version != document.version:
        raise await _stale(db, actor, document)
    before = list(document.items or [])

    typed = (code or "").strip()
    if typed:
        # The code's own rule first, so a bad code reads as the code's fault.
        clean_workplace(typed, station_kind if kind_given else None, label_uk or typed)
    zone = _zone_for(before, zone_item_id, typed or None)
    zone_payload = (zone or {}).get("payload") or {}
    letter = zone_payload.get("letter") if zone is not None else hall_codes.letter_of_code(typed)
    if not typed:
        if zone is None:
            raise ValidationError(NO_CODE_NO_ZONE)
        if not letter:
            raise ValidationError(ZONE_WITHOUT_LETTER.format(zone=zone_payload.get("label") or ""))
        taken = (await db.execute(select(Workplace.code))).scalars().all()
        typed = hall_codes.suggest_code(letter, taken)
    kind = station_kind if kind_given else hall_codes.stage_of_letter(letter)
    clean_code = typed.lower()
    name = (label_uk or "").strip() or hall_codes.default_label(letter, clean_code)
    fields = clean_workplace(clean_code, kind, name)

    row_id = (
        await db.execute(
            pg_insert(Workplace)
            .values(
                **fields,
                is_active=False,
                first_on_at=None,
                allowed_posts=await _clean_posts(db, allowed_posts),
            )
            .on_conflict_do_nothing(constraint="uq_workplaces_code")
            .returning(Workplace.id)
        )
    ).scalar_one_or_none()
    if row_id is None:
        holder = (
            await db.execute(select(Workplace.label_uk).where(Workplace.code == fields["code"]))
        ).scalar_one_or_none()
        raise ConflictError(CODE_TAKEN.format(code=fields["code"], label=holder or fields["code"]))

    notice: str | None = None
    item: dict[str, Any] | None = None
    items = before
    if zone is None:
        notice = OFF_SCHEME
        where = "поза схемою залу"
    else:
        if x is not None and y is not None:
            at = (hall_codes.snap(x), hall_codes.snap(y))
        else:
            cell = hall_codes.free_cell(zone, before)
            if cell is None:
                cell = (int(zone.get("x") or 0), int(zone.get("y") or 0))
                notice = PUT_IN_CORNER
            at = cell
        item = {
            "id": _new_item_id(before, fields["code"]),
            "kind": "workplace",
            "x": at[0],
            "y": at[1],
            "w": hall_codes.TABLE_W,
            "h": hall_codes.TABLE_H,
            "z": max([0, *(int(i.get("z") or 0) for i in before if isinstance(i, dict))]) + 1,
            "payload": {"workplace_id": row_id},
        }
        items = await clean_items(db, [*before, item])
        document.items = items
        document.version += 1
        document.updated_by_name = actor.full_name
        document.updated_at = now_kyiv()
        where = f"у зоні «{zone_payload.get('label') or ''}» на схемі залу"
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type=JOURNAL_ACTION,
            description=f"Додано стіл «{fields['label_uk']}» ({fields['code']}) {where}, вимкнений",
        )
    )
    await db.commit()
    await db.refresh(document)
    row = await db.get(Workplace, row_id)
    view = {
        **(workplace_dict(row) if row is not None else {"id": row_id, **fields}),
        "printer_id": None,
        "printer_label": None,
        "item": item,
        "hall": document_dict(document),
        "notice": notice,
    }
    await _notify("workplaces")
    if item is not None:
        await _scheme_saved(db, before, items)
    return view


async def _devices_on(db: AsyncSession, row: Workplace) -> list[str]:
    """What stands on a table now, in words: its tablets and the PC pages showing it."""
    tablets = (
        (await db.execute(select(StationTablet).where(StationTablet.workplace_id == row.id)))
        .scalars()
        .all()
    )
    words = [f"планшет «{station_tablets.tablet_name(tablet)}»" for tablet in tablets]
    pages = await station_pages.read_pages()
    for page in pages.by_id.values():
        if page.code == row.code:
            words.append(f"ПК «{page.address or page.device_id[:12]}»")
    return words


async def _planned_on(db: AsyncSession, workplace_id: int) -> list[str]:
    """The plans that seat somebody at this table, as words: «Типовий план» and the dates."""
    documents = (
        (
            await db.execute(
                select(CanvasDocument)
                .where(
                    (CanvasDocument.doc_key == PERSONNEL)
                    | CanvasDocument.doc_key.startswith(day_plan.DAY_PREFIX, autoescape=True)
                )
                .order_by(CanvasDocument.doc_key)
            )
        )
        .scalars()
        .all()
    )
    found: list[str] = []
    for document in documents:
        for entry in document.items or []:
            if not isinstance(entry, dict) or entry.get("kind") != "workplace":
                continue
            payload = entry.get("payload") or {}
            if payload.get("workplace_id") == workplace_id and payload.get("people"):
                day = day_plan.day_of(document.doc_key)
                found.append(day.strftime("%d.%m.%Y") if day else DEFAULT_PLAN_WORDS)
                break
    return found


async def _strip_cards(db: AsyncSession, actor: Worker, workplace_id: int) -> None:
    """A deleted table's cards leave every plan (they seat nobody -- that was refused)."""
    documents = (
        (
            await db.execute(
                select(CanvasDocument)
                .where(
                    (CanvasDocument.doc_key == PERSONNEL)
                    | CanvasDocument.doc_key.startswith(day_plan.DAY_PREFIX, autoescape=True)
                )
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    for document in documents:
        items = list(document.items or [])
        kept = [
            entry
            for entry in items
            if not (
                isinstance(entry, dict)
                and entry.get("kind") == "workplace"
                and (entry.get("payload") or {}).get("workplace_id") == workplace_id
            )
        ]
        if len(kept) == len(items):
            continue
        document.items = kept
        document.version += 1
        document.updated_by_name = actor.full_name
        document.updated_at = now_kyiv()


async def remove_table(db: AsyncSession, actor: Worker, workplace_id: int) -> dict[str, Any]:
    """«Видалити стіл» / «Прибрати зі схеми» (P-161 D8), the server deciding which by `first_on_at`.

    A table that has never worked is deleted -- its row and its item, and the
    empty cards plans held for it. A table that has worked leaves the scheme
    and is switched off, its history intact; it waits in «Прибрані». Either is
    refused while a device stands on it, while a plan seats somebody there,
    or while somebody works at it.
    """
    row = await db.get(Workplace, workplace_id)
    if row is None:
        raise NotFoundError(NO_SUCH_TABLE.format(workplace_id=workplace_id))
    document = await _document(db, HALL, lock=True)

    devices = await _devices_on(db, row)
    if devices:
        raise ConflictError(TABLE_HAS_DEVICE.format(device=", ".join(devices)))
    planned = await _planned_on(db, row.id)
    if planned:
        raise ConflictError(TABLE_PLANNED.format(dates=", ".join(planned)))
    seated = (
        await db.execute(
            select(Worker.full_name)
            .join(WorkplaceBinding, WorkplaceBinding.worker_id == Worker.id)
            .where(WorkplaceBinding.workplace_id == row.id, WorkplaceBinding.released_at.is_(None))
        )
    ).scalar_one_or_none()
    if seated is not None:
        raise ConflictError(TABLE_SEATED_REMOVE.format(name=seated))

    before = list(document.items or [])
    items = [
        entry
        for entry in before
        if not (
            isinstance(entry, dict)
            and entry.get("kind") == "workplace"
            and (entry.get("payload") or {}).get("workplace_id") == row.id
        )
    ]
    if len(items) != len(before):
        document.items = items
        document.version += 1
        document.updated_by_name = actor.full_name
        document.updated_at = now_kyiv()

    deleted = row.first_on_at is None
    label, code = row.label_uk, row.code
    if deleted:
        await _strip_cards(db, actor, row.id)
        await db.delete(row)
        said = f"Видалено стіл «{label}» ({code}): він ще не працював"
    else:
        row.is_active = False
        said = f"Прибрано стіл «{label}» ({code}) зі схеми залу й вимкнено"
    db.add(AdminActionLog(admin_name=actor.full_name, action_type=JOURNAL_ACTION, description=said))
    await db.commit()
    await db.refresh(document)
    view = {"deleted": deleted, "hall": document_dict(document)}
    await _notify("workplaces")
    await _scheme_saved(db, before, items)
    return view


async def place_table(
    db: AsyncSession,
    actor: Worker,
    workplace_id: int,
    zone_item_id: str,
    version: int | None = None,
) -> dict[str, Any]:
    """«Повернути на схему» (P-161 D4): a table from «Прибрані» stands in a zone again.

    The same placement a new table gets (D7): the first free cell of the zone,
    or its corner with the sentence that says so -- never refused for room.
    The document is locked, its version bumped and the floor told, as a save
    does. The table stays as it is otherwise: off, if it was off -- going back
    on the scheme is furniture, switching it on is a decision of its own.
    """
    row = await db.get(Workplace, workplace_id)
    if row is None:
        raise NotFoundError(NO_SUCH_TABLE.format(workplace_id=workplace_id))
    document = await _document(db, HALL, lock=True)
    if version is not None and version != document.version:
        raise await _stale(db, actor, document)
    before = list(document.items or [])
    if any(
        isinstance(entry, dict)
        and entry.get("kind") == "workplace"
        and (entry.get("payload") or {}).get("workplace_id") == row.id
        for entry in before
    ):
        raise ConflictError(TABLE_ALREADY_PLACED.format(label=row.label_uk))
    zone = _zone_for(before, zone_item_id, None)
    if zone is None:
        raise ValidationError(NO_SUCH_ZONE)
    notice: str | None = None
    cell = hall_codes.free_cell(zone, before)
    if cell is None:
        cell = (int(zone.get("x") or 0), int(zone.get("y") or 0))
        notice = PUT_IN_CORNER
    item = {
        "id": _new_item_id(before, row.code),
        "kind": "workplace",
        "x": cell[0],
        "y": cell[1],
        "w": hall_codes.TABLE_W,
        "h": hall_codes.TABLE_H,
        "z": max([0, *(int(i.get("z") or 0) for i in before if isinstance(i, dict))]) + 1,
        "payload": {"workplace_id": row.id},
    }
    items = await clean_items(db, [*before, item])
    document.items = items
    document.version += 1
    document.updated_by_name = actor.full_name
    document.updated_at = now_kyiv()
    zone_label = (zone.get("payload") or {}).get("label") or ""
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type=JOURNAL_ACTION,
            description=f"Повернуто стіл «{row.label_uk}» ({row.code}) на схему залу, "
            f"у зону «{zone_label}»",
        )
    )
    await db.commit()
    await db.refresh(document)
    view = {"item": item, "hall": document_dict(document), "notice": notice}
    await _notify("workplaces")
    await _scheme_saved(db, before, items)
    return view


# The zone a box lies in («Я-4»). It lives in `day_plan`, which may not import
# this module; named here too because the hall's own rules are read here.
zone_of = day_plan.zone_of


PROFILES: dict[str, CanvasProfile] = {
    HALL: CanvasProfile(
        key=HALL,
        kinds=ITEM_KINDS,
        words=Words(nom="Схема", gen="схеми", loc="схемі", acc="Схему"),
        payload=_hall_payload,
        check=_check_tables,
        too_big=HALL_TOO_BIG,
        journal_action=JOURNAL_ACTION,
        journal=_hall_journal,
        signal="hall",
        empty_when_missing=False,
        journal_throttle=0,
    ),
    PERSONNEL: CanvasProfile(
        key=PERSONNEL,
        kinds=PERSONNEL_KINDS,
        words=Words(nom="Дошка", gen="дошки", loc="дошці", acc="Дошку"),
        payload=_board_payload,
        check=_check_board,
        too_big=BOARD_TOO_BIG,
        journal_action=BOARD_JOURNAL_ACTION,
        journal=_board_journal,
        signal=None,
        empty_when_missing=True,
        journal_throttle=JOURNAL_THROTTLE_SECONDS,
    ),
}
