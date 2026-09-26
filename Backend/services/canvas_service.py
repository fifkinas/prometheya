"""The hall plan: one drawing of the shop floor, saved whole («О-5», 26.09.2026).

The drawing is a `canvas_documents` row: a JSONB list of items and a version.
Nothing else writes it, so every rule an item must keep is here and nowhere
else -- the table's constraints only promise a list and a version.

An item is `{id, kind, x, y, w, h, z, payload}` in pixels of the constructor's
grid (40 px, the workbook's cell). The kinds are the hall's own:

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

A save names the version it was drawn over. A save over an older version is
refused with who saved the newer one and when -- two people arranging the hall
at once are told, never merged and never silently overwritten.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ConflictError, NotFoundError, ValidationError
from core.logger import logger
from core.plural import plural
from core.timeutils import to_kyiv
from database.models import AdminActionLog, CanvasDocument, Worker, Workplace
from services.production_service import JOURNAL_ACTION
from services.ws_manager import manager

HALL = "hall"
# The screens that draw the plan listen where the tables' own changes arrive.
TOPIC = "production"

# The workbook's plan, converted once by `scripts/seed_hall_from_xlsx.py`.
# Committed, so the plant seeds from the same file the tests read.
HALL_LAYOUT = Path(__file__).with_name("hall_layout.json")

ITEM_KINDS = ("zone", "workplace", "feeder", "rack", "wall", "door", "text")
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

_ITEM_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,40}")
_CODE_RE = re.compile(r"[0-9a-z_]{1,16}")
_LETTER_RE = re.compile(r"[a-z]{1,3}")

# --- Sentences (NEW COPY) ---

UNKNOWN_DOCUMENT = "Такої схеми немає."
NOT_A_LIST = "Схема має надійти списком елементів."
TOO_MANY_ITEMS = "На схемі щонайбільше {limit} елементів — зараз {count}."
BAD_ITEM = "Елемент №{n} схеми має неправильну будову: {why}."
DUPLICATE_ITEM_ID = "Два елементи схеми мають однаковий ідентифікатор «{item_id}»."
UNKNOWN_KIND = "невідомий вид «{kind}»"
NO_SUCH_TABLE = "Стола №{workplace_id} немає — оновіть сторінку, його могли вимкнути чи змінити."
TABLE_TWICE = "Стіл «{label}» стоїть на схемі двічі — залиште одне місце."
PLANNED_TWICE = "Код «{code}» на схемі двічі — у кожного стола свій код."
PLANNED_TAKEN = (
    "Код «{code}» уже має стіл «{label}», і він стоїть на схемі — у заготовки має бути інший код."
)
STALE_VERSION = (
    "Схему вже зберіг {name} о {time} (версія {version}). Ваші зміни не записано — "
    "завантажте нову версію й повторіть."
)
STALE_VERSION_NAMELESS = (
    "Схему вже зберегли о {time} (версія {version}). Ваші зміни не записано — "
    "завантажте нову версію й повторіть."
)
HALL_NOT_EMPTY = (
    "Схема залу вже не порожня: {count} {items}. З книги залу її заповнюють лише порожньою."
)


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


async def _document(db: AsyncSession, key: str, *, lock: bool = False) -> CanvasDocument:
    query = select(CanvasDocument).where(CanvasDocument.doc_key == key)
    if lock:
        query = query.with_for_update()
    document = (await db.execute(query)).scalar_one_or_none()
    if document is None:
        raise NotFoundError(UNKNOWN_DOCUMENT)
    return document


async def load_document(db: AsyncSession, key: str) -> dict[str, Any]:
    return document_dict(await _document(db, key))


async def hall_for_phone(db: AsyncSession) -> dict[str, Any] | None:
    """The hall drawing the cabinet's «Стіл» tab opens («П-10»), or None.

    None when there is nothing to draw -- the row missing or the plan still
    empty -- so the phone leaves the plan door out instead of showing an empty
    grid. Only the version and the items: who saved it last is the panel's
    business, not a worker's.
    """
    document = (
        await db.execute(select(CanvasDocument).where(CanvasDocument.doc_key == HALL))
    ).scalar_one_or_none()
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


def _payload(kind: str, raw: Any) -> dict[str, Any]:
    """The payload a kind carries, and nothing else: unknown keys are dropped."""
    if raw is not None and not isinstance(raw, dict):
        raise ValueError("«payload» має бути об'єктом")
    payload: dict[str, Any] = raw or {}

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
            if not isinstance(workplace_id, int) or isinstance(workplace_id, bool):
                raise ValueError("«workplace_id» має бути цілим числом")
            return {"workplace_id": workplace_id}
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


def _item(n: int, raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValidationError(BAD_ITEM.format(n=n, why="це не об'єкт"))
    try:
        item_id = raw.get("id")
        if not isinstance(item_id, str) or not _ITEM_ID_RE.fullmatch(item_id):
            raise ValueError("ідентифікатор — до 40 латинських літер, цифр, «_» чи «-»")
        kind = raw.get("kind")
        if kind not in ITEM_KINDS:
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
        payload = _payload(kind, raw.get("payload"))
    except ValueError as exc:
        raise ValidationError(BAD_ITEM.format(n=n, why=exc)) from None
    return {"id": item_id, "kind": kind, "x": x, "y": y, "w": w, "h": h, "z": z, "payload": payload}


async def clean_items(db: AsyncSession, raw: Any) -> list[dict[str, Any]]:
    """Every item checked, the tables checked against `workplaces`.

    A table still on paper whose code has since been given a row -- somebody
    created it on «Столи» while the plan was open -- is linked to that row
    here rather than refused, unless the row already stands on the plan.
    """
    if not isinstance(raw, list):
        raise ValidationError(NOT_A_LIST)
    if len(raw) > MAX_ITEMS:
        raise ValidationError(TOO_MANY_ITEMS.format(limit=MAX_ITEMS, count=len(raw)))

    items = [_item(n, entry) for n, entry in enumerate(raw, start=1)]

    seen_ids: set[str] = set()
    for item in items:
        if item["id"] in seen_ids:
            raise ValidationError(DUPLICATE_ITEM_ID.format(item_id=item["id"]))
        seen_ids.add(item["id"])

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


def _stale(document: CanvasDocument) -> ConflictError:
    stamp = to_kyiv(document.updated_at)
    time = stamp.strftime("%H:%M %d.%m") if stamp else "—"
    template = STALE_VERSION if document.updated_by_name else STALE_VERSION_NAMELESS
    return ConflictError(
        template.format(name=document.updated_by_name, time=time, version=document.version),
        code="stale_version",
    )


def _count_tables(items: list[dict[str, Any]]) -> tuple[int, int]:
    """(tables standing in the hall, tables still on paper)."""
    tables = [item for item in items if item["kind"] == "workplace"]
    linked = sum(1 for item in tables if "workplace_id" in item["payload"])
    return linked, len(tables) - linked


async def save_document(
    db: AsyncSession, actor: Worker, key: str, version: int, raw_items: Any
) -> dict[str, Any]:
    """Replace the drawing, provided it was drawn over the version stored now."""
    document = await _document(db, key, lock=True)
    if version != document.version:
        raise _stale(document)

    items = await clean_items(db, raw_items)
    document.items = items
    document.version += 1
    document.updated_by_name = actor.full_name
    linked, planned = _count_tables(items)
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type=JOURNAL_ACTION,
            description=(
                f"Зберіг схему залу: версія {document.version}, елементів {len(items)}, "
                f"столів {linked}, заготовок {planned}"
            ),
        )
    )
    await db.commit()
    await db.refresh(document)
    view = document_dict(document)

    await _notify("hall")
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
