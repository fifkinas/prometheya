"""The day plan: who may sit at a table today, read off the personnel board («И-6d»).

The board («Розподіл персоналу») is a set of documents in `canvas_documents`:
`personnel` is «Типовий план», the default every day starts from, and
`personnel_YYYY_MM_DD` is one day's own plan, made by its first save. (The
design said `personnel:YYYY-MM-DD`; the key's CHECK admits only `[a-z0-9_]`,
and a migration for a separator bought nothing.) A day
with no document of its own runs on the default; a plant with neither runs as
it always has -- every table open to anyone («О-4»'s `allowed_posts` aside).

A table on the board is an item of kind `workplace`. Its rule is explicit data
on that card -- `people` (worker ids, up to three), `posts` (post codes) and a
`note` -- and never the geometry: a card nudged two pixels must not silently
unlock a table. The only thing read off the geometry is the label of the frame
the card stands in, and that is for display alone.

`bind_worker` asks `rule_for` on every seat. The answer is cached in Redis per
(day, table) for thirty seconds and the whole cache is dropped on every save of
the board, so a plan edited during the shift reaches the table at once; with
Redis down the document is read (one JSONB row).

Kept free of `production_service` and `canvas_service` on purpose: the first
calls this on every bind, the second calls it on every save, and either import
the other way would be a cycle.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.logger import logger
from core.redis_client import redis_client, redis_get_str
from core.schemas import post_label
from database.models import CanvasDocument, Worker, WorkerPhoto

DEFAULT_KEY = "personnel"
DAY_PREFIX = "personnel_"
CACHE_PREFIX = "day_plan:"
CACHE_SECONDS = 30

_DAY_RE = re.compile(r"\d{4}-\d{2}-\d{2}")

BAD_DAY = "Дата плану має бути у форматі РРРР-ММ-ДД, наприклад 2026-10-17."


@dataclass(frozen=True)
class Rule:
    """One table's line in the day's plan."""

    people: list[int] = field(default_factory=list)
    posts: list[str] = field(default_factory=list)
    note: str | None = None
    frame_label: str | None = None

    @property
    def reserved(self) -> bool:
        """The plan names who may sit here; «Будь-хто» is not a reservation."""
        return bool(self.people or self.posts)


def day_key(day: date) -> str:
    return f"{DAY_PREFIX}{day.isoformat().replace('-', '_')}"


def parse_day(raw: str | None) -> date | None:
    """`?day=` as a date, None when absent. A malformed one is a ValueError with the sentence."""
    if raw is None or raw == "":
        return None
    if not _DAY_RE.fullmatch(raw):
        raise ValueError(BAD_DAY)
    try:
        return date.fromisoformat(raw)
    except ValueError:
        raise ValueError(BAD_DAY) from None


def is_board_key(key: str) -> bool:
    return key == DEFAULT_KEY or key.startswith(DAY_PREFIX)


def day_of(key: str) -> date | None:
    """The day a board key names, or None for the default."""
    if not key.startswith(DAY_PREFIX):
        return None
    try:
        return date.fromisoformat(key[len(DAY_PREFIX) :].replace("_", "-"))
    except ValueError:
        return None


def _inside(frame: dict[str, Any], item: dict[str, Any]) -> bool:
    cx = item["x"] + item["w"] / 2
    cy = item["y"] + item["h"] / 2
    return bool(
        frame["x"] <= cx <= frame["x"] + frame["w"] and frame["y"] <= cy <= frame["y"] + frame["h"]
    )


def rules_of(items: list[dict[str, Any]] | None) -> dict[int, Rule]:
    """Every table card's rule in one document, by workplace id."""
    items = [item for item in (items or []) if isinstance(item, dict)]
    frames = [item for item in items if item.get("kind") == "frame"]
    rules: dict[int, Rule] = {}
    for item in items:
        if item.get("kind") != "workplace":
            continue
        payload = item.get("payload") or {}
        workplace_id = payload.get("workplace_id")
        if not isinstance(workplace_id, int):
            continue
        frame = next((f for f in frames if _inside(f, item)), None)
        rules[workplace_id] = Rule(
            people=[p for p in payload.get("people") or [] if isinstance(p, int)],
            posts=[p for p in payload.get("posts") or [] if isinstance(p, str)],
            note=payload.get("note") or None,
            frame_label=((frame or {}).get("payload") or {}).get("label") or None,
        )
    return rules


async def effective_items(db: AsyncSession, day: date) -> tuple[str | None, list[dict[str, Any]]]:
    """The document the floor runs on that day: its own, else the default, else none."""
    wanted = day_key(day)
    rows = (
        await db.execute(
            select(CanvasDocument.doc_key, CanvasDocument.items).where(
                CanvasDocument.doc_key.in_([wanted, DEFAULT_KEY])
            )
        )
    ).all()
    by_key = {str(key): items for key, items in rows}
    if wanted in by_key:
        return wanted, list(by_key[wanted] or [])
    if DEFAULT_KEY in by_key:
        return DEFAULT_KEY, list(by_key[DEFAULT_KEY] or [])
    return None, []


async def rules_for_day(db: AsyncSession, day: date) -> dict[int, Rule]:
    """Every table's rule that day, read from the document (no cache: a list wants them all)."""
    _key, items = await effective_items(db, day)
    return rules_of(items)


def _cache_key(day: date, workplace_id: int) -> str:
    return f"{CACHE_PREFIX}{day.isoformat()}:{workplace_id}"


async def rule_for(db: AsyncSession, workplace_id: int, day: date) -> Rule | None:
    """One table's rule that day, or None when the plan has no card for it."""
    key = _cache_key(day, workplace_id)
    try:
        cached = await redis_get_str(key)
    except Exception as exc:
        logger.warning("[DAY PLAN] Cache unavailable, reading the board: %s", exc)
        cached = None
        key = ""
    if cached is not None:
        data = json.loads(cached)
        return Rule(**data) if data is not None else None

    rule = (await rules_for_day(db, day)).get(workplace_id)
    if key:
        try:
            await redis_client.set(
                key, json.dumps(asdict(rule) if rule else None), ex=CACHE_SECONDS
            )
        except Exception as exc:
            logger.warning("[DAY PLAN] Cache write failed: %s", exc)
    return rule


async def drop_cache() -> None:
    """Forget every cached rule. Called after every save of any board document.

    A save of the default reaches every day that has no document of its own,
    so the whole cache goes rather than one day's keys.
    """
    try:
        keys = [key async for key in redis_client.scan_iter(match=f"{CACHE_PREFIX}*")]
        if keys:
            await redis_client.delete(*keys)
    except Exception as exc:
        logger.warning("[DAY PLAN] Cache drop failed, rules expire in %ss: %s", CACHE_SECONDS, exc)


def changed_tables(before: list[dict[str, Any]] | None, after: list[dict[str, Any]]) -> set[int]:
    """The tables whose rule differs between two versions of one document."""
    old, new = rules_of(before), rules_of(after)
    return {wid for wid in old.keys() | new.keys() if old.get(wid) != new.get(wid)}


def names_joined(names: list[str]) -> str:
    """«А», «А і Б», «А, Б і В»."""
    if len(names) <= 1:
        return "".join(names)
    return f"{', '.join(names[:-1])} і {names[-1]}"


async def plan_block(db: AsyncSession, workplace_id: int, day: date) -> dict[str, Any] | None:
    """What the station and the phone show about today's plan for one table, or None.

    None when the plan has no card for the table, or the card says «Будь-хто»
    and carries no note: an open table says nothing.
    """
    rule = await rule_for(db, workplace_id, day)
    if rule is None or (not rule.reserved and not rule.note):
        return None
    people: list[dict[str, Any]] = []
    if rule.people:
        rows = (
            await db.execute(
                select(Worker.id, Worker.full_name, Worker.unique_code, WorkerPhoto.version)
                .outerjoin(WorkerPhoto, WorkerPhoto.worker_id == Worker.id)
                .where(Worker.id.in_(rule.people))
            )
        ).all()
        by_id = {row.id: row for row in rows}
        for worker_id in rule.people:
            row = by_id.get(worker_id)
            if row is None:
                continue
            people.append(
                {
                    "worker_id": row.id,
                    "full_name": row.full_name,
                    "unique_code": row.unique_code,
                    "photo_version": int(row.version) if row.version is not None else None,
                }
            )
    return {
        "people": people,
        "posts": [post_label(code) for code in rule.posts],
        "note": rule.note,
        "frame_label": rule.frame_label,
        "reserved": rule.reserved,
    }
