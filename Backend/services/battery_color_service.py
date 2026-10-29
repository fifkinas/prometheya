"""The battery colour groups and a card's colour («Ж-8»): read, write, journal.

The groups are a list a director edits in «Батареї → Кольори»; a card joins
one, or carries its own colour that wins over the group's. What a screen
paints is `core.battery_colors.effective_color`, and every payload that names
a battery carries the pair it computes — this module only writes the facts it
is computed from.

Every write goes to the action journal in one Ukrainian sentence, as the
constructor's writes do (`services/director_batteries.py`). A group's name is
a natural key, so a new one goes in `INSERT … ON CONFLICT DO NOTHING`
(invariant 8) and a duplicate is answered in a sentence, not a 500. Deleting a
group never touches a card's row by hand: the key is ON DELETE SET NULL, and
the cards it coloured simply go neutral.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value

from core.battery_colors import color_of
from core.plural import plural
from database.models import AdminActionLog, BatteryColorGroup, BatteryConfig, Worker

GROUP_GONE = "Колірну групу не знайдено — оновіть сторінку"
CARD_GONE = "Картку батареї не знайдено — оновіть сторінку"
DUPLICATE = "Колірна група з такою назвою вже є"


def _cards_word(count: int) -> str:
    return f"{count} {plural(count, 'картка', 'картки', 'карток')}"


def card_color_view(card: BatteryConfig) -> dict[str, Any]:
    """The three colour facts of one card, as the catalogue read model carries them."""
    group = card.color_group
    return {
        "id": card.id,
        "color": color_of(card),
        "color_group": {"id": group.id, "name": group.name} if group is not None else None,
        "color_override": card.color_override,
    }


async def list_groups(db: AsyncSession) -> list[dict[str, Any]]:
    """Every group with its cards and each card's live shade. Two queries."""
    groups = list(
        (
            await db.execute(
                select(BatteryColorGroup).order_by(
                    func.lower(BatteryColorGroup.name), BatteryColorGroup.id
                )
            )
        )
        .scalars()
        .all()
    )
    cards = (
        (
            await db.execute(
                select(BatteryConfig)
                .where(BatteryConfig.color_group_id.isnot(None))
                .order_by(BatteryConfig.name)
            )
        )
        .scalars()
        .all()
    )
    by_group: dict[int, list[dict[str, Any]]] = {}
    for card in cards:
        if card.color_group_id is None:
            continue
        by_group.setdefault(card.color_group_id, []).append(
            {
                "id": card.id,
                "name": card.name,
                "revision": card.revision,
                "is_active": card.is_active,
                "color": color_of(card),
            }
        )
    return [
        {
            "id": group.id,
            "name": group.name,
            "color": group.color,
            "cards": by_group.get(group.id, []),
        }
        for group in groups
    ]


async def _commit(db: AsyncSession) -> None:
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise


def _journal(db: AsyncSession, director: Worker, action: str, description: str) -> None:
    db.add(
        AdminActionLog(
            admin_name=director.full_name,
            action_type=action,
            description=description,
        )
    )


async def create_group(db: AsyncSession, name: str, color: str, director: Worker) -> dict[str, Any]:
    created = (
        await db.execute(
            pg_insert(BatteryColorGroup)
            .values(name=name, color=color)
            .on_conflict_do_nothing()
            .returning(BatteryColorGroup.id)
        )
    ).scalar_one_or_none()
    if created is None:
        raise HTTPException(status_code=409, detail=DUPLICATE)
    _journal(db, director, "Створення", f"Додав колірну групу батарей «{name}» ({color})")
    await _commit(db)
    return {"id": created, "name": name, "color": color, "cards": []}


async def _load_group(db: AsyncSession, group_id: int) -> BatteryColorGroup:
    group = await db.get(BatteryColorGroup, group_id)
    if group is None:
        raise HTTPException(status_code=404, detail=GROUP_GONE)
    return group


async def update_group(
    db: AsyncSession,
    group_id: int,
    name: str | None,
    color: str | None,
    director: Worker,
) -> dict[str, Any]:
    group = await _load_group(db, group_id)
    changes: list[str] = []
    if name is not None and name != group.name:
        changes.append(f"назва «{group.name}» → «{name}»")
        group.name = name
    if color is not None and color != group.color:
        changes.append(f"колір {group.color} → {color}")
        group.color = color
    result = {"id": group.id, "name": group.name, "color": group.color}
    if changes:
        _journal(
            db,
            director,
            "Редагування",
            f"Змінив колірну групу батарей «{group.name}»: {'; '.join(changes)}",
        )
        await _commit(db)
    return result


async def delete_group(db: AsyncSession, group_id: int, director: Worker) -> dict[str, Any]:
    group = await _load_group(db, group_id)
    name = group.name
    cards = (
        await db.execute(
            select(func.count())
            .select_from(BatteryConfig)
            .where(BatteryConfig.color_group_id == group_id)
        )
    ).scalar_one()
    # A Core DELETE, so the key's ON DELETE SET NULL is what empties the cards
    # rather than the ORM loading each one to null it by hand.
    await db.execute(delete(BatteryColorGroup).where(BatteryColorGroup.id == group_id))
    _journal(
        db,
        director,
        "Видалення",
        f"Видалив колірну групу батарей «{name}» — без кольору лишилось: {_cards_word(cards)}",
    )
    await _commit(db)
    # Cards already in this session still hold the old key in memory. Say what
    # the database now says, as committed state: expiring them instead would
    # make the next attribute read a lazy load, which an async session refuses.
    for held in list(db.identity_map.values()):
        if isinstance(held, BatteryConfig) and held.__dict__.get("color_group_id") == group_id:
            set_committed_value(held, "color_group_id", None)
            set_committed_value(held, "color_group", None)
    return {"id": group_id, "name": name, "cards": cards}


async def set_card_color(
    db: AsyncSession,
    battery_id: int,
    color_group_id: int | None,
    color_override: str | None,
    director: Worker,
) -> dict[str, Any]:
    card = await db.get(BatteryConfig, battery_id)
    if card is None:
        raise HTTPException(status_code=404, detail=CARD_GONE)
    group = None
    if color_group_id is not None:
        group = await db.get(BatteryColorGroup, color_group_id)
        if group is None:
            raise HTTPException(status_code=404, detail=GROUP_GONE)
    before_group = card.color_group.name if card.color_group is not None else None
    before_override = card.color_override
    card.color_group_id = color_group_id
    card.color_group = group
    card.color_override = color_override

    changes: list[str] = []
    after_group = group.name if group is not None else None
    if after_group != before_group:
        changes.append(f"група «{before_group or 'без групи'}» → «{after_group or 'без групи'}»")
    if color_override != before_override:
        changes.append(f"свій колір {before_override or 'немає'} → {color_override or 'немає'}")
    if changes:
        _journal(
            db,
            director,
            "Редагування",
            f"Змінив колір батареї «{card.name}»: {'; '.join(changes)}",
        )
    await _commit(db)
    return card_color_view(card)
