"""The door's events coming in: three doors, one table («ХК-6», design §3).

  * **the webhook** -- `ingest_body` takes a verified pushed body (the router
    checks the signature), stores every record, read or not;
  * **the poll** -- `poll_events`, the job «Hik-Connect: події прохідної» every
    five minutes, asks `DoorEventSource.list_events` since the watermark; until
    the guide is read it stops on `HikContractPending` with one line a day,
    never a Telegram storm;
  * **the import** -- `import_file` reads a portal export (xlsx or csv, by
    content), a dry run first, then the write.

Every door inserts with ON CONFLICT DO NOTHING against (`source`,
`external_id`) (invariant 8), so a delivery repeated, a poll overlapping and a
file imported twice add nothing. A record without the portal's own id gets one
computed: the sha1 of person · time · device for a readable one, the sha1 of the
raw record for an unreadable one -- both stable, so both idempotent.

`relink_door_events` fills `worker_id` on the events whose person became known
-- after every «ХК-1» reconcile and every import -- and recomputes their days.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core import door_events as parser
from core import hik_codes
from core.errors import ValidationError
from core.logger import logger
from core.plural import plural
from core.redis_client import redis_client
from core.timeutils import KYIV_TZ, as_aware, now_kyiv, today_kyiv
from database.config import AsyncSessionLocal
from database.models import AdminActionLog, DoorEvent, HikPerson, Worker
from services import door_event_source, hik_settings, presence
from services.hik_types import HikContractPending, HikError
from services.spec_order import name_sort_key

WEBHOOK = "webhook"
POLL = "poll"
IMPORT = "import"

# The poll's overlap behind the newest event it has seen (design §3b).
WATERMARK_OVERLAP = timedelta(minutes=10)
# The first poll on an empty watermark reaches this far back.
FIRST_POLL_SPAN = timedelta(days=1)
# The poll's last state, read by `presence.door_summary` for the Hik card.
POLL_STATE_KEY = presence.POLL_STATE_KEY
# One log line a day while the poll waits on the guide (the NX key per day).
POLL_PENDING_DAY_KEY = "hik:events:poll:pending:{day}"
POLL_PENDING_TTL_SECONDS = 2 * 24 * 3600

IMPORT_LIMIT_BYTES = 5 * 1024 * 1024
# How far down a sheet the header row is looked for -- portal exports print a
# title and a period above it.
HEADER_SCAN_ROWS = 15
INSERT_CHUNK = 500
XLSX_MAGIC = b"PK\x03\x04"

JOURNAL_ACTION = "Прохідна"


# ===========================================================================
# The people
# ===========================================================================


@dataclass
class PersonIndex:
    """Who a portal id stands for, by the three keys the import tries in turn."""

    by_person_id: dict[str, int] = field(default_factory=dict)
    by_code: dict[str, int] = field(default_factory=dict)
    by_name: dict[str, int] = field(default_factory=dict)
    # A name two synced people share names neither (the «ХК-6» review: the
    # last one read used to take every row).
    ambiguous_names: set[str] = field(default_factory=set)
    worker_ids: set[int] = field(default_factory=set)

    def by_id(self, value: str | None) -> int | None:
        """The portal's person id, the bridge's code, or a code naming a worker."""
        if not value:
            return None
        found = self.by_person_id.get(value) or self.by_code.get(value)
        if found is not None:
            return found
        coded = hik_codes.worker_id_of(value)
        return coded if coded in self.worker_ids else None


async def person_index(db: AsyncSession) -> PersonIndex:
    index = PersonIndex()
    rows = await db.execute(
        select(
            HikPerson.worker_id,
            HikPerson.hik_person_id,
            HikPerson.hik_code,
            HikPerson.synced_name,
        ).where(HikPerson.worker_id.isnot(None))
    )
    for worker_id, person_id, code, name in rows.all():
        if person_id:
            index.by_person_id[person_id] = int(worker_id)
        if code:
            index.by_code[code] = int(worker_id)
        if name:
            key = name_sort_key(name)
            held = index.by_name.get(key)
            if held is not None and held != int(worker_id):
                index.ambiguous_names.add(key)
            else:
                index.by_name[key] = int(worker_id)
    for key in index.ambiguous_names:
        index.by_name.pop(key, None)
    index.worker_ids = {int(w) for w in (await db.execute(select(Worker.id))).scalars()}
    return index


# ===========================================================================
# The insert
# ===========================================================================


def _raw_key(payload: dict[str, Any] | None) -> str:
    basis = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return "raw:" + hashlib.sha1(basis.encode("utf-8"), usedforsecurity=False).hexdigest()


def natural_key(event: parser.ParsedEvent) -> str:
    """The portal's id, else a stable digest of the record (see the module docstring)."""
    if event.external_id:
        return event.external_id
    if not event.parsed:
        return _raw_key(event.payload)
    return parser.import_external_id(event.hik_person_id, event.occurred_at, event.device_id)


@dataclass
class Ingested:
    """What one batch came to: the rows added, and the days they touch."""

    received: int = 0
    inserted: int = 0
    unparsed: int = 0
    pairs: set[tuple[int, date]] = field(default_factory=set)


async def insert_events(
    db: AsyncSession,
    source: str,
    events: Sequence[tuple[parser.ParsedEvent, int | None]],
) -> Ingested:
    """Insert (event, worker) rows ON CONFLICT DO NOTHING; no commit.

    `pairs` holds the (worker, Kyiv day) of every readable row actually added.
    """
    result = Ingested(received=len(events))
    seen: set[str] = set()
    values: list[dict[str, Any]] = []
    for event, worker_id in events:
        key = natural_key(event)
        if key in seen:
            continue
        seen.add(key)
        values.append(
            {
                "source": source,
                "external_id": key,
                "occurred_at": event.occurred_at,
                "hik_person_id": event.hik_person_id,
                "worker_id": worker_id,
                "device_id": event.device_id,
                "device_name": event.device_name,
                "direction": event.direction,
                "event_code": event.event_code,
                "verify_mode": event.verify_mode,
                "parsed": event.parsed,
                "payload": event.payload,
            }
        )
    for offset in range(0, len(values), INSERT_CHUNK):
        statement = (
            pg_insert(DoorEvent)
            .values(values[offset : offset + INSERT_CHUNK])
            .on_conflict_do_nothing(
                index_elements=[DoorEvent.source, DoorEvent.external_id],
                index_where=DoorEvent.external_id.isnot(None),
            )
            .returning(DoorEvent.worker_id, DoorEvent.occurred_at, DoorEvent.parsed)
        )
        for worker_id, occurred_at, parsed in (await db.execute(statement)).all():
            result.inserted += 1
            if not parsed:
                result.unparsed += 1
            elif worker_id is not None:
                result.pairs.add((int(worker_id), presence.kyiv_day(occurred_at)))
    return result


def read_records(records: Iterable[Any], received_at: datetime) -> list[parser.ParsedEvent]:
    """Every record through the parser; the unreadable ones kept as `unparsed`."""
    return [parser.parse_portal_event(raw) or parser.unparsed(raw, received_at) for raw in records]


async def ingest_records(db: AsyncSession, source: str, records: Iterable[Any]) -> Ingested:
    """The webhook's and the poll's path: parse, find the person, insert. No commit."""
    events = read_records(records, now_kyiv())
    index = await person_index(db)
    return await insert_events(db, source, [(e, index.by_id(e.hik_person_id)) for e in events])


async def ingest_body(db: AsyncSession, body: Any) -> Ingested:
    """A verified webhook body, stored and committed; the days are the caller's."""
    result = await ingest_records(db, WEBHOOK, parser.extract_records(body))
    await db.commit()
    if result.unparsed:
        logger.warning("[ПРОХІДНА] Вебхук: не розібрано подій: %s", result.unparsed)
    return result


# ===========================================================================
# The relink
# ===========================================================================

RELINK = (
    update(DoorEvent)
    .where(
        DoorEvent.worker_id.is_(None),
        DoorEvent.hik_person_id.isnot(None),
        HikPerson.worker_id.isnot(None),
        or_(
            DoorEvent.hik_person_id == HikPerson.hik_person_id,
            DoorEvent.hik_person_id == HikPerson.hik_code,
        ),
    )
    .values(worker_id=HikPerson.worker_id)
    .returning(DoorEvent.worker_id, DoorEvent.occurred_at, DoorEvent.parsed)
    .execution_options(synchronize_session=False)
)
"""`UPDATE door_events ... FROM hik_persons`: the strangers whose person is now known."""


async def relink_door_events(db: AsyncSession) -> int:
    """Fill `worker_id` where the person has since become known; recompute and commit.

    The bridge's code is matched as well as the portal's id: the portal may
    report either as the person's number. Commits only when a row changed.
    """
    rows = (await db.execute(RELINK)).all()
    if not rows:
        return 0
    pairs = {(int(w), presence.kyiv_day(at)) for w, at, parsed in rows if parsed}
    await presence.recompute_days(db, pairs)
    await db.commit()
    logger.info("[ПРОХІДНА] Пов'язано подій з людьми: %s", len(rows))
    return len(rows)


# ===========================================================================
# The poll
# ===========================================================================


async def _poll_state(state: str, message: str, **extra: Any) -> None:
    payload = {"state": state, "message": message, "at": now_kyiv().isoformat(), **extra}
    await redis_client.set(POLL_STATE_KEY, json.dumps(payload, ensure_ascii=False))


async def poll_events(source: door_event_source.DoorEventSource | None = None) -> Ingested:
    """The job «Hik-Connect: події прохідної»: one read since the watermark.

    Read-only towards the portal, so it is not gated on the sync's switch. A
    portal that is pending, down or refusing is a state on the card, not an
    alert; a database error propagates to `job_guard` (invariant 22).
    """
    source = source if source is not None else door_event_source.source_factory()
    if source is None:
        await _poll_state("no_keys", "ключі Hik-Connect не задані")
        return Ingested()
    async with AsyncSessionLocal() as db:
        settings = await hik_settings.get_settings(db)
        until = now_kyiv()
        since = (
            as_aware(settings.events_since) if settings.events_since else until - FIRST_POLL_SPAN
        )
        try:
            records = await source.list_events(since, until)
        except HikContractPending as e:
            await _poll_state("pending", str(e))
            if await redis_client.set(
                POLL_PENDING_DAY_KEY.format(day=today_kyiv().isoformat()),
                "1",
                nx=True,
                ex=POLL_PENDING_TTL_SECONDS,
            ):
                logger.info("[ПРОХІДНА] Опитування подій чекає на контракт API: %s", e)
            return Ingested()
        except HikError as e:
            await _poll_state("error", str(e))
            logger.warning("[ПРОХІДНА] Портал не віддав події: %s", type(e).__name__)
            return Ingested()
        try:
            result = await ingest_records(db, POLL, records)
            newest = max(
                (
                    e.occurred_at
                    for e in read_records(records, until)
                    if e.parsed and e.occurred_at <= until
                ),
                default=None,
            )
            if newest is not None:
                mark = newest - WATERMARK_OVERLAP
                if settings.events_since is None or mark > as_aware(settings.events_since):
                    settings.events_since = mark
            await presence.recompute_days(db, result.pairs)
            await db.commit()
        except Exception:
            logger.error("[ПРОХІДНА] Опитування подій завершилося помилкою бази")
            raise
    await _poll_state(
        "ok",
        f"отримано {result.received}, нових {result.inserted}",
        inserted=result.inserted,
        unparsed=result.unparsed,
    )
    return result


async def run_poll() -> None:
    """The scheduler's entry for `hik_events_poll`."""
    await poll_events()


# ===========================================================================
# The import
# ===========================================================================


def sniff_kind(content: bytes) -> str:
    """`xlsx` or `csv` by the bytes, never by the name; anything else refused."""
    if content.startswith(XLSX_MAGIC):
        return "xlsx"
    head = content[:4096]
    if b"\x00" in head:
        raise ValidationError(
            "Файл не схожий на вивантаження порталу — завантажте Excel (.xlsx) або CSV"
        )
    return "csv"


def _decode(content: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValidationError("Не вдалося прочитати CSV — збережіть його в кодуванні UTF-8")


def read_table(content: bytes) -> list[list[Any]]:
    """The file's cells as rows of values. Synchronous -- call through `to_thread`."""
    import pandas as pd

    kind = sniff_kind(content)
    try:
        if kind == "xlsx":
            frame = pd.read_excel(io.BytesIO(content), header=None, dtype=object, engine="openpyxl")
        else:
            textual = _decode(content)
            try:
                dialect: Any = csv.Sniffer().sniff(textual[:4096], delimiters=",;\t")
                separator = dialect.delimiter
            except csv.Error:
                separator = ","
            frame = pd.read_csv(
                io.StringIO(textual), header=None, dtype=str, sep=separator, keep_default_na=False
            )
    except ValidationError:
        raise
    except Exception as e:
        raise ValidationError(
            "Не вдалося прочитати файл — перевірте, що це вивантаження подій з порталу"
        ) from e
    rows: list[list[Any]] = []
    for values in frame.itertuples(index=False, name=None):
        rows.append([None if _blank(v) else v for v in values])
    return rows


def _blank(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and value != value:  # NaN
        return True
    return isinstance(value, str) and not value.strip()


def find_header(rows: Sequence[Sequence[Any]]) -> tuple[int, dict[str, int]]:
    """The header row and its columns: the first row naming a time."""
    for number, row in enumerate(rows[:HEADER_SCAN_ROWS]):
        columns = parser.import_columns(list(row))
        if "occurred_at" in columns or ("date" in columns and "time_of_day" in columns):
            return number, columns
    raise ValidationError(
        "У файлі не знайдено колонки з часом події — потрібна «Час події» "
        "або пара «Дата» і «Час доби»"
    )


def _cell(row: Sequence[Any], columns: dict[str, int], name: str) -> Any:
    at = columns.get(name)
    if at is None or at >= len(row):
        return None
    return row[at]


def _text(value: Any, limit: int) -> str | None:
    if _blank(value):
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()[:limit] or None


def _row_time(row: Sequence[Any], columns: dict[str, int]) -> datetime | None:
    moment = parser.parse_time(_cell(row, columns, "occurred_at"))
    if moment is not None:
        return moment
    day = _cell(row, columns, "date")
    clock = _cell(row, columns, "time_of_day")
    if _blank(day) or _blank(clock):
        return None
    if isinstance(day, datetime):
        day = day.date()
    if isinstance(clock, datetime):
        clock = clock.time()
    if isinstance(day, date) and isinstance(clock, time):
        return datetime.combine(day, clock, tzinfo=KYIV_TZ)
    return parser.parse_time(f"{day} {clock}")


@dataclass
class ImportRow:
    event: parser.ParsedEvent
    name: str | None


def rows_to_events(rows: Sequence[Sequence[Any]], received_at: datetime) -> list[ImportRow]:
    """The data rows under the header, each a readable event or an unparsed one."""
    header_at, columns = find_header(rows)
    headers = [str(h) if h is not None else "" for h in rows[header_at]]
    out: list[ImportRow] = []
    for row in rows[header_at + 1 :]:
        if all(_blank(v) for v in row):
            continue
        record = {
            headers[i] if i < len(headers) and headers[i] else f"col{i}": (
                v.isoformat() if isinstance(v, datetime | date | time) else v
            )
            for i, v in enumerate(row)
            if not _blank(v)
        }
        occurred_at = _row_time(row, columns)
        person = _text(_cell(row, columns, "person_id"), 64)
        name = _text(_cell(row, columns, "name"), 200)
        if occurred_at is None:
            out.append(ImportRow(parser.unparsed(record, received_at), name))
            continue
        device = _text(_cell(row, columns, "device_name"), 120)
        event = parser.ParsedEvent(
            occurred_at=occurred_at,
            external_id=parser.import_external_id(person or name, occurred_at, device),
            hik_person_id=person,
            device_name=device,
            direction=parser.direction_of(None, _cell(row, columns, "direction")),
            event_code=_text(_cell(row, columns, "event_code"), 16),
            verify_mode=_text(_cell(row, columns, "verify_mode"), 16),
            payload=parser.bounded_payload(record),
        )
        out.append(ImportRow(event, name))
    return out


@dataclass
class ImportResult:
    rows: int = 0
    unknown: int = 0
    by_name: int = 0
    ambiguous: int = 0
    unreadable: int = 0
    existing: int = 0
    inserted: int = 0
    dry_run: bool = True

    @property
    def message(self) -> str:
        line = (
            f"прочитано {self.rows} {plural(self.rows, 'рядок', 'рядки', 'рядків')}, "
            f"не впізнано особу у {self.unknown}, вже є {self.existing}"
        )
        if self.unreadable:
            line += f", без часу події {self.unreadable}"
        if self.by_name:
            line += f"; за ім'ям впізнано {self.by_name} — перевірте"
        if self.ambiguous:
            line += f"; однакові імена: {self.ambiguous} {plural(self.ambiguous, 'рядок', 'рядки', 'рядків')} не пов'язано"
        if not self.dry_run:
            line += f"; додано {self.inserted}"
        return line

    def as_dict(self) -> dict[str, Any]:
        return {
            "rows": self.rows,
            "unknown": self.unknown,
            "by_name": self.by_name,
            "ambiguous": self.ambiguous,
            "unreadable": self.unreadable,
            "existing": self.existing,
            "inserted": self.inserted,
            "dry_run": self.dry_run,
            "message": self.message,
        }


MATCH_ID = "id"
MATCH_NAME = "name"
MATCH_AMBIGUOUS = "ambiguous"
MATCH_NONE = "none"


def _match(index: PersonIndex, row: ImportRow) -> tuple[int | None, str]:
    """(worker, how) -- the id first, then the synced name exactly, if only one has it."""
    found = index.by_id(row.event.hik_person_id)
    if found is not None:
        return found, MATCH_ID
    if row.name:
        key = name_sort_key(row.name)
        if key in index.ambiguous_names:
            return None, MATCH_AMBIGUOUS
        named = index.by_name.get(key)
        if named is not None:
            return named, MATCH_NAME
    return None, MATCH_NONE


async def _existing(db: AsyncSession, keys: Sequence[str]) -> int:
    count = 0
    for offset in range(0, len(keys), INSERT_CHUNK):
        chunk = list(keys[offset : offset + INSERT_CHUNK])
        count += len(
            (
                await db.execute(
                    select(DoorEvent.id).where(
                        DoorEvent.source == IMPORT, DoorEvent.external_id.in_(chunk)
                    )
                )
            ).all()
        )
    return count


async def import_file(
    db: AsyncSession, content: bytes, filename: str, actor_name: str, *, dry_run: bool
) -> ImportResult:
    """Read an export; with `dry_run` count only, else write, relink, recompute, journal."""
    import asyncio

    if len(content) > IMPORT_LIMIT_BYTES:
        raise ValidationError("Файл завеликий — до 5 МБ; вивантажте коротший період")
    if not content:
        raise ValidationError("Файл порожній")
    rows = await asyncio.to_thread(read_table, content)
    parsed = rows_to_events(rows, now_kyiv())
    index = await person_index(db)
    result = ImportResult(rows=len(parsed), dry_run=dry_run)
    pairs: list[tuple[parser.ParsedEvent, int | None]] = []
    for row in parsed:
        if not row.event.parsed:
            result.unreadable += 1
            pairs.append((row.event, None))
            continue
        worker_id, how = _match(index, row)
        if how == MATCH_AMBIGUOUS:
            result.ambiguous += 1
        elif worker_id is None:
            result.unknown += 1
        elif how == MATCH_NAME:
            result.by_name += 1
        pairs.append((row.event, worker_id))
    keys = list(dict.fromkeys(natural_key(e) for e, _ in pairs))
    result.existing = await _existing(db, keys)
    if dry_run:
        return result
    written = await insert_events(db, IMPORT, pairs)
    result.inserted = written.inserted
    await presence.recompute_days(db, written.pairs)
    db.add(
        AdminActionLog(
            admin_name=actor_name,
            action_type=JOURNAL_ACTION,
            description=f"Прохідна: імпорт «{filename[:120]}» — {result.message}",
        )
    )
    await db.commit()
    await relink_door_events(db)
    return result
