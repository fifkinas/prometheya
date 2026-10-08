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
    `w` welding, `a` assembly, `p` packing …);
  * `workplace` -- a table. Either it names its `workplaces` row by id (the
    row is the one truth about code, label, kind and who sits there), or it is
    a table still on paper: a `planned_code` and, optionally, the label and
    kind «Створити стіл» will give the row;
  * `feeder`, `rack` -- furniture with a label and no row;
  * `wall`, `door` -- a line from (x, y) to (x + w, y + h), so w and h may be
    negative there and nowhere else;
  * `text` -- a note on the plan.

The board's kinds:

  * `person` -- a worker by id. The name and the post on the card are copied
    from the `workers` row by the server on every save, so they cannot drift
    or be forged; the copies are what keeps a card readable after the person
    is deleted;
  * `frame` -- a labelled rectangle behind the cards (the hall's zone without
    a letter);
  * `text` -- a note that keeps its line breaks;
  * `table` -- a small grid of text cells.

A save names the version it was drawn over. A save over an older version is
refused with who saved the newer one and when -- two people arranging at once
are told, never merged and never silently overwritten.
"""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ConflictError, NotFoundError, ValidationError
from core.logger import logger
from core.plural import plural
from core.redis_client import redis_client
from core.schemas import post_label
from core.timeutils import now_kyiv, to_kyiv
from database.models import AdminActionLog, CanvasDocument, Role, Worker, Workplace
from services.production_service import JOURNAL_ACTION
from services.ws_manager import manager

HALL = "hall"
PERSONNEL = "personnel"
# The screens that draw the plan listen where the tables' own changes arrive.
TOPIC = "production"

# The workbook's plan, converted once by `scripts/seed_hall_from_xlsx.py`.
# Committed, so the plant seeds from the same file the tests read.
HALL_LAYOUT = Path(__file__).with_name("hall_layout.json")

ITEM_KINDS = ("zone", "workplace", "feeder", "rack", "wall", "door", "text")
PERSONNEL_KINDS = ("person", "frame", "text", "table")
LINE_KINDS = ("wall", "door")
STATION_KINDS = ("assembly", "welding", "soldering", "testing")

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
TOO_MANY_ITEMS = "На {loc} щонайбільше {limit} елементів — зараз {count}."
BAD_ITEM = "Елемент №{n} {gen} має неправильну будову: {why}."
DUPLICATE_ITEM_ID = "Два елементи {gen} мають однаковий ідентифікатор «{item_id}»."
UNKNOWN_KIND = "невідомий вид «{kind}»"
NO_SUCH_TABLE = "Стола №{workplace_id} немає — оновіть сторінку, його могли вимкнути чи змінити."
TABLE_TWICE = "Стіл «{label}» стоїть на схемі двічі — залиште одне місце."
PLANNED_TWICE = "Код «{code}» на схемі двічі — у кожного стола свій код."
PLANNED_TAKEN = (
    "Код «{code}» уже має стіл «{label}», і він стоїть на схемі — у заготовки має бути інший код."
)
STALE_VERSION = (
    "{acc} вже зберіг {name} о {time} (версія {version}). Ваші зміни не записано — "
    "завантажте нову версію й повторіть."
)
STALE_VERSION_NAMELESS = (
    "{acc} вже зберегли о {time} (версія {version}). Ваші зміни не записано — "
    "завантажте нову версію й повторіть."
)
BOARD_GONE = "Дошки ще немає — оновіть сторінку й почніть з порожньої."
HALL_NOT_EMPTY = (
    "Схема залу вже не порожня: {count} {items}. З книги залу її заповнюють лише порожньою."
)
HALL_TOO_BIG = (
    "Схема завелика: {kb} КБ понад 1 МБ — приберіть частину елементів або скоротіть написи."
)
BOARD_TOO_BIG = "Дошка завелика: {kb} КБ понад 1 МБ — зменшіть таблиці або тексти."
NO_SUCH_WORKER = "Працівника з карткою №{worker_id} немає в базі — оновіть сторінку."
EXTERNAL_WORKER = "{name} — зовнішній партнер, не працівник заводу."
PERSON_TWICE = "{name} уже на дошці."
TABLE_CAPS = (
    f"таблиця — до {TABLE_MAX_ROWS} рядків і {TABLE_MAX_COLS} стовпців, "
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


async def load_document(db: AsyncSession, key: str) -> dict[str, Any]:
    profile = PROFILES[key]
    document = await _find(db, key)
    if document is None:
        if profile.empty_when_missing:
            return _empty(key)
        raise NotFoundError(UNKNOWN_DOCUMENT)
    return document_dict(document)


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


def _hall_payload(kind: str, payload: dict[str, Any]) -> dict[str, Any]:
    """The payload a hall kind carries, and nothing else: unknown keys are dropped."""
    if kind == "zone":
        letter = payload.get("letter")
        if letter is not None and (not isinstance(letter, str) or not _LETTER_RE.fullmatch(letter)):
            raise ValueError("літера ділянки — від однієї до трьох малих латинських літер")
        return {"label": _text(payload, "label", LABEL_MAX, required=True), "letter": letter}

    if kind == "workplace":
        workplace_id = payload.get("workplace_id")
        planned = payload.get("planned_code")
        if (workplace_id is None) == (planned is None):
            raise ValueError("стіл має або посилатися на стіл із бази, або мати код заготовки")
        if workplace_id is not None:
            return {"workplace_id": _id_field(payload, "workplace_id")}
        if not isinstance(planned, str) or not _CODE_RE.fullmatch(planned):
            raise ValueError("код заготовки — латиниця, цифри й підкреслення, до 16 символів")
        kind_value = payload.get("station_kind")
        if kind_value is not None and kind_value not in STATION_KINDS:
            raise ValueError("невідомий тип робочого місця")
        return {
            "planned_code": planned,
            "label_uk": _text(payload, "label_uk", LABEL_MAX, required=False),
            "station_kind": kind_value,
        }

    if kind in ("feeder", "rack"):
        return {"label": _text(payload, "label", LABEL_MAX, required=True)}

    if kind in LINE_KINDS:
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
    # text
    return {"text": _note(payload, "text", BOARD_TEXT_MAX)}


def _item(n: int, raw: Any, profile: CanvasProfile | None = None) -> dict[str, Any]:
    profile = profile or PROFILES[HALL]
    if not isinstance(raw, dict):
        raise ValidationError(BAD_ITEM.format(n=n, gen=profile.words.gen, why="це не об'єкт"))
    try:
        item_id = raw.get("id")
        if not isinstance(item_id, str) or not _ITEM_ID_RE.fullmatch(item_id):
            raise ValueError("ідентифікатор — до 40 латинських літер, цифр, «_» чи «-»")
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
    """The tables against `workplaces`.

    A table still on paper whose code has since been given a row -- somebody
    created it on «Столи» while the plan was open -- is linked to that row
    here rather than refused, unless the row already stands on the plan.
    """
    tables = [item for item in items if item["kind"] == "workplace"]
    linked_ids = [t["payload"]["workplace_id"] for t in tables if "workplace_id" in t["payload"]]
    planned_codes = [t["payload"]["planned_code"] for t in tables if "planned_code" in t["payload"]]

    rows = (
        (
            await db.execute(
                select(Workplace).where(
                    (Workplace.id.in_(linked_ids)) | (Workplace.code.in_(planned_codes))
                )
            )
        )
        .scalars()
        .all()
    )
    by_id = {row.id: row for row in rows}
    by_code = {row.code: row for row in rows}

    placed: set[int] = set()
    for workplace_id in linked_ids:
        row = by_id.get(workplace_id)
        if row is None:
            raise ValidationError(NO_SUCH_TABLE.format(workplace_id=workplace_id))
        if workplace_id in placed:
            raise ValidationError(TABLE_TWICE.format(label=row.label_uk))
        placed.add(workplace_id)

    codes: set[str] = set()
    for table in tables:
        code = table["payload"].get("planned_code")
        if code is None:
            continue
        if code in codes:
            raise ValidationError(PLANNED_TWICE.format(code=code))
        codes.add(code)
        row = by_code.get(code)
        if row is None:
            continue
        if row.id in placed:
            raise ValidationError(PLANNED_TAKEN.format(code=code, label=row.label_uk))
        table["payload"] = {"workplace_id": row.id}
        placed.add(row.id)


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
        name = row.full_name if row is not None else (kept or {}).get("name_copy") or "—"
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


def _stale(document: CanvasDocument, profile: CanvasProfile | None = None) -> ConflictError:
    profile = profile or PROFILES[HALL]
    stamp = to_kyiv(document.updated_at)
    time = stamp.strftime("%H:%M %d.%m") if stamp else "—"
    template = STALE_VERSION if document.updated_by_name else STALE_VERSION_NAMELESS
    return ConflictError(
        template.format(
            acc=profile.words.acc,
            name=document.updated_by_name,
            time=time,
            version=document.version,
        ),
        code="stale_version",
    )


def _count_tables(items: list[dict[str, Any]]) -> tuple[int, int]:
    """(tables standing in the hall, tables still on paper)."""
    tables = [item for item in items if item["kind"] == "workplace"]
    linked = sum(1 for item in tables if "workplace_id" in item["payload"])
    return linked, len(tables) - linked


def _hall_journal(document: CanvasDocument, items: list[dict[str, Any]]) -> str:
    linked, planned = _count_tables(items)
    return (
        f"Зберіг схему залу: версія {document.version}, елементів {len(items)}, "
        f"столів {linked}, заготовок {planned}"
    )


def _board_journal(document: CanvasDocument, items: list[dict[str, Any]]) -> str:
    counts = dict.fromkeys(PERSONNEL_KINDS, 0)
    for item in items:
        counts[item["kind"]] += 1
    return (
        f"Змінив дошку розподілу персоналу: версія {document.version}, "
        f"людей {counts['person']}, рамок {counts['frame']}, "
        f"текстів {counts['text']}, таблиць {counts['table']}"
    )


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
        raise _stale(document, profile)
    return document


async def save_document(
    db: AsyncSession, actor: Worker, key: str, version: int, raw_items: Any
) -> dict[str, Any]:
    """Replace the drawing, provided it was drawn over the version stored now."""
    profile = PROFILES[key]
    document = await _find(db, key, lock=True)
    if document is None:
        if not profile.empty_when_missing:
            raise NotFoundError(UNKNOWN_DOCUMENT)
        if version != 0:
            raise ConflictError(BOARD_GONE, code="stale_version")
        items = await clean_items(db, raw_items, profile)
        document = await _first_save(db, profile, actor, items)
    else:
        if version != document.version:
            raise _stale(document, profile)
        items = await clean_items(db, raw_items, profile, document.items or [])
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
    return view


def load_hall_layout() -> list[dict[str, Any]]:
    """The workbook's plan as items, before any table on it has a row."""
    with HALL_LAYOUT.open(encoding="utf-8") as handle:
        layout: dict[str, Any] = json.load(handle)
    items: list[dict[str, Any]] = layout["items"]
    return items


async def seed_hall(db: AsyncSession, actor: Worker) -> dict[str, Any]:
    """Fill an empty hall plan from the workbook («СХЕМА ЗАЛУ НАРЯД.xlsx», v2 sheets).

    The tables the workbook numbers as soldering and welding benches become
    `workplaces` rows here, switched off: a row that is off is on no QR sheet
    and takes no scan, so nothing on the floor changes until the owner switches
    a bench on. A code that already has a row is linked, not duplicated, and
    that row is left exactly as it was. Every other table stays on paper
    (`planned_code`) until somebody presses «Створити стіл» on it.
    """
    document = await _document(db, HALL, lock=True)
    if document.items:
        count = len(document.items)
        items_word = plural(count, "елемент", "елементи", "елементів")
        raise ConflictError(HALL_NOT_EMPTY.format(count=count, items=items_word))

    layout = load_hall_layout()
    minted_codes = [
        item["payload"]["planned_code"]
        for item in layout
        if item["kind"] == "workplace" and item["payload"].get("mint")
    ]
    existing = {
        row.code: row
        for row in (
            await db.execute(select(Workplace).where(Workplace.code.in_(minted_codes)))
        ).scalars()
    }

    created: list[Workplace] = []
    linked = 0
    for item in layout:
        payload = item["payload"]
        if item["kind"] != "workplace" or not payload.get("mint"):
            payload.pop("mint", None)
            continue
        code = payload["planned_code"]
        row = existing.get(code)
        if row is None:
            row = Workplace(
                code=code,
                station_kind=payload.get("station_kind"),
                label_uk=payload["label_uk"],
                is_active=False,
            )
            db.add(row)
            created.append(row)
        else:
            linked += 1
        item["_row"] = row
    await db.flush()

    for item in layout:
        row = item.pop("_row", None)
        if row is not None:
            item["payload"] = {"workplace_id": row.id}

    items = await clean_items(db, layout)
    document.items = items
    document.version += 1
    document.updated_by_name = actor.full_name
    document.updated_at = now_kyiv()
    on_plan, on_paper = _count_tables(items)
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type=JOURNAL_ACTION,
            description=(
                f"Заповнив схему залу з книги залу: елементів {len(items)}, "
                f"створено вимкнених столів {len(created)}, прив'язано наявних {linked}, "
                f"заготовок {on_paper}"
            ),
        )
    )
    await db.commit()
    await db.refresh(document)
    view = document_dict(document)
    view["seeded"] = {
        "created": len(created),
        "linked": linked,
        "tables": on_plan,
        "planned": on_paper,
    }

    await _notify("workplaces")
    return view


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
        check=_check_people,
        too_big=BOARD_TOO_BIG,
        journal_action=BOARD_JOURNAL_ACTION,
        journal=_board_journal,
        signal=None,
        empty_when_missing=True,
        journal_throttle=JOURNAL_THROTTLE_SECONDS,
    ),
}
