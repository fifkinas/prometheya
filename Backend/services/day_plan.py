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
`note` -- and never the board's geometry: a card nudged two pixels must not
silently unlock a table. A card for a table still on paper names it by
`planned_code` and rules nothing: no station knows that table yet.

The hall's scheme lies under every plan since «Я» (17.10.2026), and its zones
carry `posts` of their own -- «Посади за замовчуванням». A table whose own
card names nobody and no post takes the posts of the scheme's zone its hall
box stands in (`zone_of`); the card's rule always wins over the zone's. The
zone's label is the table's `frame_label`; the board's frame is read only for
a table no zone holds.

A card remembers who seated each person since «ТГ-1» (P-65): `assigned_by_id`,
person id to the id of the saver who first put them at that table
(`stamp_authors`). It is JSONB on the card like the rest of the assignment, set
by the server and never read from the client, and a seat from before it says
nothing. `seats_of` is the plan read as «who sits where», for the morning
message (`seat_notice`).

Only people on the floor count («И-6» review, 18.10.2026). A card that still
names somebody archived or hidden since reads as if he were not on it: he
reserves nothing and is never named, on the station, the phone or the sheet
(`present_people`); the save refuses such a card without naming him.

`bind_worker` asks `rule_for` on every seat. The answer is cached in Redis per
(day, table) for thirty seconds under a version: `day_plan:ver:<day>` and
`day_plan:ver:default` are INCRed after every save (the day's own document,
or the default and the hall's scheme, which reach every day), and the rule
key carries both, so a read racing a save can only ever write under the
version the save has already left behind. With Redis down the document is
read (one JSONB row).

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
# The hall's scheme (`canvas_service.HALL`), read here for its zones («Я-4»).
HALL_KEY = "hall"
DAY_PREFIX = "personnel_"
CACHE_PREFIX = "day_plan:"
CACHE_SECONDS = 30
VERSION_PREFIX = f"{CACHE_PREFIX}ver:"
DEFAULT_VERSION = f"{VERSION_PREFIX}default"
# A day's counter outlives its day by a margin; the default's lives for good.
DAY_VERSION_SECONDS = 3 * 86_400

_DAY_RE = re.compile(r"\d{4}-\d{2}-\d{2}")

BAD_DAY = "Дата плану має бути у форматі РРРР-ММ-ДД, наприклад 2026-10-17."


@dataclass(frozen=True)
class Seat:
    """One person named at one table of a plan, and where that table stands."""

    worker_id: int
    workplace_id: int
    zone: str | None = None
    room: str | None = None
    assigned_by_id: int | None = None


@dataclass(frozen=True)
class Rule:
    """One table's line in the day's plan."""

    people: list[int] = field(default_factory=list)
    posts: list[str] = field(default_factory=list)
    note: str | None = None
    frame_label: str | None = None
    # «Я-4»: the posts are the zone's default, not the card's own rule.
    from_zone: bool = False

    @property
    def reserved(self) -> bool:
        """The plan names who may sit here; «Будь-хто» is not a reservation."""
        return bool(self.people or self.posts)

    @property
    def own(self) -> bool:
        """The card itself names people or posts -- a reservation, not a zone's default."""
        return self.reserved and not self.from_zone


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


def inside(frame: dict[str, Any], item: dict[str, Any]) -> bool:
    cx = item["x"] + item["w"] / 2
    cy = item["y"] + item["h"] / 2
    return bool(
        frame["x"] <= cx <= frame["x"] + frame["w"] and frame["y"] <= cy <= frame["y"] + frame["h"]
    )


def _topmost(
    items: list[dict[str, Any]] | None, box: dict[str, Any], kind: str
) -> dict[str, Any] | None:
    """The item of this kind a box's centre lies in, or None: the highest `z`, then the later."""
    best: tuple[int, int] | None = None
    found: dict[str, Any] | None = None
    for index, item in enumerate(items or []):
        if not isinstance(item, dict) or item.get("kind") != kind:
            continue
        if not inside(item, box):
            continue
        rank = (int(item.get("z") or 0), index)
        if best is None or rank >= best:
            best, found = rank, item
    return found


def zone_of(items: list[dict[str, Any]] | None, box: dict[str, Any]) -> dict[str, Any] | None:
    """The scheme's zone a box's centre lies in, or None («Я-4»).

    The topmost zone wins -- the highest `z`, and the later one in the list
    within one `z` -- which is how the screens draw and group them
    (`hallCodes.zoneAt`, `tableGroups`), so a table reads one zone everywhere.
    """
    return _topmost(items, box, "zone")


def room_of(items: list[dict[str, Any]] | None, box: dict[str, Any]) -> dict[str, Any] | None:
    """The scheme's room a box's centre lies in, or None («Я-3»), by the zone's rule."""
    return _topmost(items, box, "room")


def scheme_boxes(scheme: list[dict[str, Any]] | None) -> dict[int, dict[str, Any]]:
    """Every table the scheme places, by workplace id: its hall item."""
    boxes: dict[int, dict[str, Any]] = {}
    for item in scheme or []:
        if not isinstance(item, dict) or item.get("kind") != "workplace":
            continue
        workplace_id = (item.get("payload") or {}).get("workplace_id")
        if isinstance(workplace_id, int):
            boxes[workplace_id] = item
    return boxes


def _zone_words(zone: dict[str, Any] | None) -> tuple[str | None, list[str]]:
    payload = (zone or {}).get("payload") or {}
    posts = [p for p in payload.get("posts") or [] if isinstance(p, str)]
    return payload.get("label") or None, posts


def rules_of(
    items: list[dict[str, Any]] | None,
    scheme: list[dict[str, Any]] | None = None,
    present: set[int] | None = None,
) -> dict[int, Rule]:
    """Every table's rule in one document over the scheme, by workplace id.

    `present`, when given, is who of the named people is on the floor: the
    rest are read as if the card did not name them -- a card left naming
    nobody falls to its zone like any other («И-6» review).

    A table card gives its own rule, labelled with the scheme's zone it stands
    in; a table without a card -- or with a card that says nothing -- in a
    zone that names posts gets the zone's posts, unless the card says
    «Будь-хто» (`open_to_all`). A table without a card in a zone without posts has no rule: it is
    open, and saying nothing keeps a scheme save from signalling every table.
    """
    items = [item for item in (items or []) if isinstance(item, dict)]
    frames = [item for item in items if item.get("kind") == "frame"]
    boxes = scheme_boxes(scheme)
    rules: dict[int, Rule] = {}
    for item in items:
        if item.get("kind") != "workplace":
            continue
        payload = item.get("payload") or {}
        workplace_id = payload.get("workplace_id")
        if not isinstance(workplace_id, int):
            continue
        people = [
            p
            for p in payload.get("people") or []
            if isinstance(p, int) and (present is None or p in present)
        ]
        posts = [p for p in payload.get("posts") or [] if isinstance(p, str)]
        box = boxes.get(workplace_id)
        zone = zone_of(scheme, box) if box is not None else None
        zone_posts: list[str] = []
        if zone is not None:
            label, zone_posts = _zone_words(zone)
        else:
            frame = next((f for f in frames if inside(f, item)), None)
            label = ((frame or {}).get("payload") or {}).get("label") or None
        # «Будь-хто» said on the card (`open_to_all`) opens the table over the
        # zone's default posts: no people, no posts, no zone.
        open_to_all = payload.get("open_to_all") is True and not people and not posts
        from_zone = not people and not posts and not open_to_all and bool(zone_posts)
        rules[workplace_id] = Rule(
            people=people,
            posts=zone_posts if from_zone else posts,
            note=payload.get("note") or None,
            frame_label=label,
            from_zone=from_zone,
        )
    for workplace_id, box in boxes.items():
        if workplace_id in rules:
            continue
        zone = zone_of(scheme, box)
        if zone is None:
            continue
        label, zone_posts = _zone_words(zone)
        if zone_posts:
            rules[workplace_id] = Rule(posts=zone_posts, frame_label=label, from_zone=True)
    return rules


def seats_of(
    items: list[dict[str, Any]] | None,
    scheme: list[dict[str, Any]] | None = None,
    present: set[int] | None = None,
) -> list[Seat]:
    """Every person a plan names at a table of the floor («ТГ-1»).

    A post rule names no one, and a card for a table still on paper seats no
    one: no station knows that table yet. `present` narrows as in `rules_of`.
    """
    rules = rules_of(items, scheme, present)
    boxes = scheme_boxes(scheme)
    seats: list[Seat] = []
    for item in items or []:
        if not isinstance(item, dict) or item.get("kind") != "workplace":
            continue
        payload = item.get("payload") or {}
        workplace_id = payload.get("workplace_id")
        if not isinstance(workplace_id, int) or workplace_id not in rules:
            continue
        rule = rules[workplace_id]
        box = boxes.get(workplace_id)
        room = room_of(scheme, box) if box is not None else None
        room_label = ((room or {}).get("payload") or {}).get("label") or None
        authors = _authors_on(payload)
        seats.extend(
            Seat(person, workplace_id, rule.frame_label, room_label, authors.get(person))
            for person in rule.people
        )
    return seats


def _authors_on(payload: dict[str, Any]) -> dict[int, int]:
    """A card's `assigned_by_id`, keyed by person; JSON keeps the person's id as text."""
    stored = payload.get("assigned_by_id")
    if not isinstance(stored, dict):
        return {}
    return {
        int(person): author
        for person, author in stored.items()
        if str(person).isdigit() and isinstance(author, int)
    }


def stamp_authors(items: list[dict[str, Any]], before: list[dict[str, Any]], actor_id: int) -> None:
    """Write onto each cleaned card who seated each person, in place («ТГ-1»).

    The board saves whole every few seconds, whoever is arranging, so the saver
    is the author only of a seat the document did not already hold: a person
    new at this table. A seat that stays keeps its author, and a seat from
    before the column keeps saying nothing. `before` is what the save replaces,
    which for a day's first save is «Типовий план».
    """
    seated: dict[tuple[Any, int], int | None] = {}
    for entry in before:
        if not isinstance(entry, dict) or entry.get("kind") != "workplace":
            continue
        payload = entry.get("payload") or {}
        table = payload.get("workplace_id") or payload.get("planned_code")
        authors = _authors_on(payload)
        for person in payload.get("people") or []:
            seated[(table, person)] = authors.get(person)
    for item in items:
        if item.get("kind") != "workplace":
            continue
        payload = item["payload"]
        table = payload.get("workplace_id") or payload.get("planned_code")
        stamped: dict[str, int] = {}
        for person in payload.get("people") or []:
            author = seated.get((table, person), actor_id)
            if author is not None:
                stamped[str(person)] = author
        if stamped:
            payload["assigned_by_id"] = stamped


async def effective_items(db: AsyncSession, day: date) -> tuple[str | None, list[dict[str, Any]]]:
    """The document the floor runs on that day: its own, else the default, else none."""
    key, items, _scheme = await effective_plan(db, day)
    return key, items


async def effective_plan(
    db: AsyncSession, day: date
) -> tuple[str | None, list[dict[str, Any]], list[dict[str, Any]]]:
    """The day's document as `effective_items` reads it, and the hall's scheme, in one read."""
    wanted = day_key(day)
    rows = (
        await db.execute(
            select(CanvasDocument.doc_key, CanvasDocument.items).where(
                CanvasDocument.doc_key.in_([wanted, DEFAULT_KEY, HALL_KEY])
            )
        )
    ).all()
    by_key = {str(key): items for key, items in rows}
    scheme = list(by_key.get(HALL_KEY) or [])
    if wanted in by_key:
        return wanted, list(by_key[wanted] or []), scheme
    if DEFAULT_KEY in by_key:
        return DEFAULT_KEY, list(by_key[DEFAULT_KEY] or []), scheme
    return None, [], scheme


def named_people(items: list[dict[str, Any]] | None) -> set[int]:
    """Every worker id a table card in the document names."""
    return {
        pid
        for item in items or []
        if isinstance(item, dict) and item.get("kind") == "workplace"
        for pid in (item.get("payload") or {}).get("people") or []
        if isinstance(pid, int)
    }


def on_the_floor() -> tuple:
    """Who a plan may still reserve a table for: not archived, not hidden («И-6» review).

    `isnot(True)`, never `== False` (invariant 4): a legacy NULL is a visible card.
    """
    return (Worker.archived_at.is_(None), Worker.is_hidden.isnot(True))


async def present_people(db: AsyncSession, ids: set[int]) -> set[int]:
    """Which of these worker ids are on the floor: the rest reserve nothing and are never named."""
    if not ids:
        return set()
    rows = await db.execute(select(Worker.id).where(Worker.id.in_(ids), *on_the_floor()))
    return {int(wid) for wid in rows.scalars()}


async def rules_for_day(db: AsyncSession, day: date) -> dict[int, Rule]:
    """Every table's rule that day, read from the document (no cache: a list wants them all)."""
    _key, items, scheme = await effective_plan(db, day)
    return rules_of(items, scheme, await present_people(db, named_people(items)))


def _day_version_key(day: date) -> str:
    return f"{VERSION_PREFIX}{day.isoformat()}"


async def _cache_key(day: date, workplace_id: int) -> str:
    """The rule's key under the two versions it depends on: the day's own and the default's.

    Raises when Redis cannot answer -- the caller then reads the board.
    """
    day_ver, default_ver = (
        value.decode() if isinstance(value, bytes) else (value or "0")
        for value in await redis_client.mget([_day_version_key(day), DEFAULT_VERSION])
    )
    return f"{CACHE_PREFIX}{day.isoformat()}:{day_ver}.{default_ver}:{workplace_id}"


def _cached_rule(cached: str) -> tuple[bool, Rule | None]:
    """A cached entry read back: (usable, rule). A shape from before a deploy is not usable."""
    try:
        data = json.loads(cached)
        return True, (Rule(**data) if data is not None else None)
    except (TypeError, ValueError) as exc:
        logger.warning("[DAY PLAN] A cached rule of an old shape is dropped: %s", exc)
        return False, None


async def rule_for(db: AsyncSession, workplace_id: int, day: date) -> Rule | None:
    """One table's rule that day, or None when the plan has no card for it."""
    try:
        key = await _cache_key(day, workplace_id)
        cached = await redis_get_str(key)
    except Exception as exc:
        logger.warning("[DAY PLAN] Cache unavailable, reading the board: %s", exc)
        cached = None
        key = ""
    if cached is not None:
        usable, cached_rule = _cached_rule(cached)
        if usable:
            return cached_rule
        try:
            await redis_client.delete(key)
        except Exception as exc:
            logger.warning("[DAY PLAN] Could not drop a stale cached rule: %s", exc)

    rule = (await rules_for_day(db, day)).get(workplace_id)
    if key:
        try:
            await redis_client.set(
                key, json.dumps(asdict(rule) if rule else None), ex=CACHE_SECONDS
            )
        except Exception as exc:
            logger.warning("[DAY PLAN] Cache write failed: %s", exc)
    return rule


async def drop_cache(key: str | None = None) -> None:
    """Move the version the cached rules live under. Called after every save, past the commit.

    A day's own document moves that day's counter; the default, the hall's
    scheme or no key at all move the default's, which every day's rule key
    carries. The old entries are never read again and expire by their TTL.
    """
    day = day_of(key) if key is not None else None
    try:
        if day is not None:
            counter = _day_version_key(day)
            pipe = redis_client.pipeline(transaction=False)
            pipe.incr(counter)
            pipe.expire(counter, DAY_VERSION_SECONDS)
            await pipe.execute()
        else:
            await redis_client.incr(DEFAULT_VERSION)
    except Exception as exc:
        logger.warning(
            "[DAY PLAN] Cache version not moved, rules expire in %ss: %s", CACHE_SECONDS, exc
        )


def changed_tables(
    before: list[dict[str, Any]] | None,
    after: list[dict[str, Any]],
    scheme_before: list[dict[str, Any]] | None = None,
    scheme_after: list[dict[str, Any]] | None = None,
) -> set[int]:
    """The tables whose rule differs between two versions of a plan, or of the scheme under it."""
    old, new = rules_of(before, scheme_before), rules_of(after, scheme_after)
    return {wid for wid in old.keys() | new.keys() if old.get(wid) != new.get(wid)}


def names_joined(names: list[str]) -> str:
    """«А», «А і Б», «А, Б і В»."""
    if len(names) <= 1:
        return "".join(names)
    return f"{', '.join(names[:-1])} і {names[-1]}"


async def plan_block(db: AsyncSession, workplace_id: int, day: date) -> dict[str, Any] | None:
    """What the station and the phone show about today's plan for one table, or None.

    None when the plan has no card for the table, or the card says «Будь-хто»
    and carries no note: an open table says nothing. A table whose zone names
    posts says them, with the zone's label as `frame_label` («Я-4»).

    «Р-27n» (P-165 D4): each person carries `post_label`, and `seated_by`
    names who saved today's plan -- only when today's own document knows it
    (`seated_by_of`), never for the standing plan.
    """
    rule = await rule_for(db, workplace_id, day)
    if rule is None or (not rule.reserved and not rule.note):
        return None
    people: list[dict[str, Any]] = []
    if rule.people:
        # The name, the post and the photo version, and never the payroll
        # number: the free table's screen draws the face large through the
        # kiosk's narrow photo read («Р-27n»), the phone through its own.
        rows = (
            await db.execute(
                select(Worker.id, Worker.full_name, Worker.specialization, WorkerPhoto.version)
                .outerjoin(WorkerPhoto, WorkerPhoto.worker_id == Worker.id)
                .where(Worker.id.in_(rule.people), *on_the_floor())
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
                    "post_label": post_label(row.specialization) if row.specialization else None,
                    "photo_version": int(row.version) if row.version is not None else None,
                }
            )
    return {
        "people": people,
        "posts": [post_label(code) for code in rule.posts],
        "note": rule.note,
        "frame_label": rule.frame_label,
        "reserved": rule.reserved,
        "seated_by": await seated_by_of(db, day) if people else None,
    }


async def seated_by_of(db: AsyncSession, day: date) -> str | None:
    """Who saved the day's own plan, as the wall may name them, or None.

    The document keeps a copied name (`updated_by_name`), not an id, so the
    name is given only when it is exactly one person on the floor and nobody
    hidden or archived carries it -- a hidden person is never named, and an
    unknown or ambiguous saver says nothing. The standing plan
    (`DEFAULT_KEY`) is not «today's seating» and names nobody.
    """
    name = (
        await db.execute(
            select(CanvasDocument.updated_by_name).where(CanvasDocument.doc_key == day_key(day))
        )
    ).scalar_one_or_none()
    if not name:
        return None
    rows = (
        await db.execute(
            select(Worker.archived_at, Worker.is_hidden).where(Worker.full_name == name)
        )
    ).all()
    if len(rows) != 1:
        return None
    archived_at, is_hidden = rows[0]
    if archived_at is not None or is_hidden is True:
        return None
    return str(name)
