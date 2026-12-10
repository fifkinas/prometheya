"""The order partner reads the floor («ЗВ-4», P-91 §4 as amended by P-127).

One read, `GET /floor/live`, for a holder of `view_floor` -- a right only an
outside partner's bundle may hold (`role_registry.EXTERNAL_ONLY_PERMISSIONS`).
It answers exactly what his three parts draw, and nothing the plant's own reads
carry beside it:

- «Огляд › Сьогодні»: the foremen's shift states in three words, and the
  figure «на зміні N» with the names present by the statements handed in today;
- «Огляд › Зал»: the hall plan with each table's sitter, the article of its
  last scan today and its count today with the stage's word («спаяно 46»);
- «Склад › Залишки»: every material with its quantity, and what each order in
  work lacks (the «У-6» read the order page already gives him per order).

**An allowlist, never a blocklist.** Every key below is built here by name and
`api/routers/floor.py` declares the whole answer as Pydantic models that
refuse an extra key; `tests/test_floor_live.py` lists the keys literally. The
plant's reads (`/production/hall`, the live shift states, the attendance board,
«Склад») are not opened to `view_floor` and never learn to strip fields for a
second audience: a field added to the director's «Огляд» tomorrow cannot reach
the partner unless somebody adds it here. No hours, reasons, comments, phones,
rates, journal or card -- and no person's id: a name is all he reads.

**The stealth gate** (M2-21a): a hidden or archived person -- a foreman on
the status board, a sitter, a name on a statement -- reads «приховано» with no
condition (P-127). One mask for every part (`_name`, `is_masked_for`). An
archived person reaches the mask only as a sitter still bound to a table:
both director boards «На зміні» reads leave him out («Р-8», owner
20.09.2026), so he is neither named nor counted there.
The answer is masked as for a reader who sees no hidden people
(`viewer=None`), never through the caller: `sees_hidden` is rank alone, and a
partner's bundle raised to rank 5 must not start reading hidden names. So
nothing here takes the caller at all.

**No free hall text** («ЗВ-4» S2): the plan carries tables by their workplace
names (the `tables` list), zones with their `label`, and the shapes of the
rest -- never a caption item (`text`), never a `text` key, never the label a
person typed on a wall, a door, a window, a room, a rack or a fixture. A zone's
name is the one typed word the partner reads.

**People** are ordered by «посада → прізвище → id» (`spec_order.sort_workers`)
and nothing else (invariant 28).

**«На зміні»** is the attendance board's own default: the statements handed in
(`closed` / `exported`), never a foreman's draft -- the owner's rule that a
draft is the foreman's until he presses «Зберегти зміну» holds for a reader
from outside more than for anybody. Until a statement is in, `on_shift` is 0
and `submitted` says why: the screen draws a sentence there, never «0»
(«ЗВ-4» S2), and the foremen's line says who has not handed in yet; the hall
shows who sits where live in the meantime.
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core import table_order
from core.stealth import is_masked_for
from core.timeutils import now_kyiv, start_of_day_kyiv, today_kyiv
from database.models import (
    BatteryConfig,
    BatteryUnit,
    Material,
    ProductionOrder,
    StageEvent,
    Worker,
    Workplace,
    WorkplaceBinding,
)
from services import canvas_service, director_live, order_stock
from services.spec_order import name_sort_key, sort_workers

# A table's count today is its scans of a stage that builds or checks a pack;
# a reprint is a label and a failed verdict passes nothing.
COUNTED_STAGES: tuple[str, ...] = ("assembled", "welded", "soldered", "tested_ok", "packed")

# The word under the name on a tile: «спаяно 46».
MADE_WORDS: dict[str, str] = {
    "assembled": "зібрано",
    "welded": "зварено",
    "soldered": "спаяно",
    "tested_ok": "перевірено",
    "packed": "упаковано",
}

# The foremen's three states (P-91 §4): handed in, not yet, no shift at all.
SHIFT_STATES: dict[str, tuple[str, str]] = {
    "exported": ("submitted", "здав"),
    "closed": ("submitted", "здав"),
    "draft": ("open", "не здав"),
    "not_started": ("none", "немає зміни"),
}

# The hall payload keys the plan draws. A zone's «Посади за замовчуванням»
# (`posts`) is the plant's seating rule and stays out; a caption's `text` is
# free text and stays out with its whole item («ЗВ-4» S2).
HALL_PAYLOAD_KEYS: tuple[str, ...] = (
    "label",
    "letter",
    "workplace_id",
    "planned_code",
    "label_uk",
    "station_kind",
    "color",
    "material",
    "thickness",
    "swing",
    "kind",
)
HALL_ITEM_KEYS: tuple[str, ...] = ("id", "kind", "x", "y", "w", "h", "z")
# The one kind whose typed `label` the partner reads: a zone's name. A table is
# named by its workplace row (`tables`), never by text on the plan.
LABELLED_KINDS: frozenset[str] = frozenset({"zone"})
# A free caption on the plan: left out whole.
CAPTION_KIND = "text"
MASKED = "приховано"


def _number(value: Decimal | None) -> float:
    # Numeric(18, 4) on the wire as a JSON number (invariant 5: no Decimal in a
    # response model); four places survive a float exactly enough for a screen.
    return float((value or Decimal(0)).quantize(Decimal("0.0001")))


# ---------------------------------------------------------------- the hall


def _name(worker: Worker) -> str:
    """A person as the partner reads them: the name, or «приховано» -- one mask for every part."""
    return MASKED if is_masked_for(None, worker) else (worker.full_name or "")


def _hall_items(document: dict[str, Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for item in document.get("items") or []:
        kind = item.get("kind")
        if kind == CAPTION_KIND:
            continue
        payload = item.get("payload") or {}
        keys = [
            key
            for key in HALL_PAYLOAD_KEYS
            if key in payload and (key != "label" or kind in LABELLED_KINDS)
        ]
        items.append(
            {
                **{key: item.get(key) for key in HALL_ITEM_KEYS},
                "payload": {key: payload.get(key) for key in keys},
            }
        )
    return items


async def _sitters(db: AsyncSession) -> dict[int, str]:
    """workplace id → the sitter's name, masked as for a reader below the gate."""
    rows = (
        await db.execute(
            select(WorkplaceBinding.workplace_id, Worker)
            .join(Worker, Worker.id == WorkplaceBinding.worker_id)
            .where(WorkplaceBinding.released_at.is_(None))
        )
    ).all()
    return {workplace_id: _name(worker) for workplace_id, worker in rows}


async def _made_today(db: AsyncSession) -> dict[int, tuple[str, int]]:
    """workplace id → (its main stage today, how many), the stage with the most scans."""
    rows = (
        await db.execute(
            select(StageEvent.workplace_id, StageEvent.stage, func.count(StageEvent.id))
            .where(
                StageEvent.workplace_id.isnot(None),
                StageEvent.scanned_at >= start_of_day_kyiv(),
                StageEvent.stage.in_(COUNTED_STAGES),
            )
            .group_by(StageEvent.workplace_id, StageEvent.stage)
        )
    ).all()
    best: dict[int, tuple[str, int]] = {}
    for workplace_id, stage, count in rows:
        held = best.get(workplace_id)
        # Ties go to the later stage of the line: a bench that welded and
        # soldered as many reads as the soldering it ends on.
        if held is None or (count, COUNTED_STAGES.index(stage)) > (
            held[1],
            COUNTED_STAGES.index(held[0]),
        ):
            best[workplace_id] = (stage, int(count))
    return best


async def _articles_today(db: AsyncSession) -> dict[int, str]:
    """workplace id → the article of its last counted scan today."""
    rows = (
        await db.execute(
            select(StageEvent.workplace_id, BatteryConfig.name)
            .join(BatteryUnit, BatteryUnit.id == StageEvent.unit_id)
            .join(BatteryConfig, BatteryConfig.id == BatteryUnit.battery_id)
            .where(
                StageEvent.workplace_id.isnot(None),
                StageEvent.scanned_at >= start_of_day_kyiv(),
                StageEvent.stage.in_(COUNTED_STAGES),
            )
            .distinct(StageEvent.workplace_id)
            .order_by(StageEvent.workplace_id, StageEvent.scanned_at.desc(), StageEvent.id.desc())
        )
    ).tuples()
    return {workplace_id: name for workplace_id, name in rows.all() if workplace_id is not None}


async def _hall(db: AsyncSession) -> dict[str, Any]:
    document = await canvas_service.load_document(db, canvas_service.HALL)
    workplaces = await table_order.ordered(
        db, (await db.execute(select(Workplace))).scalars().all()
    )
    sitters = await _sitters(db)
    made = await _made_today(db)
    articles = await _articles_today(db)
    tables = []
    for wp in workplaces:
        stage, count = made.get(wp.id, (None, 0))
        tables.append(
            {
                "id": wp.id,
                "code": wp.code,
                "label_uk": wp.label_uk,
                "station_kind": wp.station_kind,
                "is_active": bool(wp.is_active),
                "person": sitters.get(wp.id),
                "article": articles.get(wp.id),
                "made": count,
                "made_word": MADE_WORDS[stage] if stage else None,
            }
        )
    return {"items": _hall_items(document), "tables": tables}


# --------------------------------------------------------------- the day


async def _today(db: AsyncSession) -> dict[str, Any]:
    today = today_kyiv()

    statuses = await director_live.get_live_shifts_status(db, today)
    foreman_ids = [row["foreman_id"] for row in statuses]
    by_id = {row["foreman_id"]: row for row in statuses}
    foremen_rows = (
        (await db.execute(select(Worker).where(Worker.id.in_(foreman_ids)))).scalars().all()
        if foreman_ids
        else []
    )
    foremen = []
    for worker in await sort_workers(db, foremen_rows):
        state, word = SHIFT_STATES.get(by_id[worker.id]["status"], SHIFT_STATES["not_started"])
        foremen.append({"name": _name(worker), "state": state, "word": word})

    _, board = await director_live.get_live_attendance_board(db, today)
    present_ids = [
        row["worker_id"] for row in board if row["marks"] and row["marks"][0]["is_present"]
    ]
    present_rows = (
        (await db.execute(select(Worker).where(Worker.id.in_(present_ids)))).scalars().all()
        if present_ids
        else []
    )
    people = [_name(worker) for worker in await sort_workers(db, present_rows)]
    return {
        "on_shift": len(people),
        "people": people,
        "foremen": foremen,
        "submitted": sum(1 for f in foremen if f["state"] == "submitted"),
    }


# --------------------------------------------------------------- the shelf


async def _shelf(db: AsyncSession) -> dict[str, Any]:
    materials = (await db.execute(select(Material))).scalars().all()
    placed = (
        (
            await db.execute(
                select(ProductionOrder)
                .where(ProductionOrder.status == "placed")
                .options(order_stock.with_items())
                .order_by(ProductionOrder.placed_at, ProductionOrder.id)
            )
        )
        .scalars()
        .all()
    )
    answers = await order_stock.answers(db, list(placed))

    short_by_material: dict[int, list[dict[str, Any]]] = defaultdict(list)
    orders = []
    for order in placed:
        answer = answers.get(order.id)
        if answer is None:
            continue
        number = order.order_number or f"#{order.id}"
        lacking = [line for line in answer["lines"] if line["short"] > 0]
        for line in lacking:
            short_by_material[line["material_id"]].append(
                {"order_number": number, "quantity": line["short"]}
            )
        orders.append(
            {
                "order_number": number,
                "status": answer["status"],
                "short": [
                    {"name": line["name"], "unit": line["unit"], "quantity": line["short"]}
                    for line in lacking
                ],
            }
        )

    rows = sorted(materials, key=lambda m: (name_sort_key(m.name), m.id))
    return {
        "materials": [
            {
                "name": m.name,
                "unit": m.unit,
                "quantity": _number(m.current_stock),
                "short": short_by_material.get(m.id, []),
            }
            for m in rows
        ],
        "orders": orders,
    }


async def floor_live(db: AsyncSession) -> dict[str, Any]:
    """The partner's three parts in one answer -- see the module docstring.

    It takes no reader on purpose: the answer is the same for every partner,
    masked as for one below the stealth gate whatever his bundle's rank.
    """
    return {
        "as_of": now_kyiv().isoformat(),
        "hall": await _hall(db),
        "today": await _today(db),
        "shelf": await _shelf(db),
    }
