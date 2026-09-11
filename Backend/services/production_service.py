"""The shop floor's QR book-keeping, the writing half («З-4», 11.09.2026).

Every assembled battery carries a ten-digit serial (`core/serials.py`), and
every station scan moves it one stage along: assembled, welded, soldered, then
the testing table's verdict. This module is everything that writes those
facts, plus the reads the station and the phone need to decide what to show
before they write. The dashboard, the reconciliation with the foreman's book
and the norms live in the other half (`services/norms_service.py` and the
board router), and read what this one writes.

**Who a scan credits.** The open binding on that table at the moment of the
scan, and nobody else. Nobody bound means the event is still written with
`worker_id = NULL` — refusing it would teach people to skip scanning — and the
station says so in a sentence that names the repair. There is no retro-credit:
a worker who binds at 10:05 does not collect the 10:00 scans. The dashboard
counts the unattributed ones so the brigadier fixes the stand within the hour.

**One transition table.** `_next_stage` is the whole of the rule, written once,
with the contract's refusal sentences. The duplicate check before an insert is
the friendly half (it names the time and the person); the partial unique index
`uq_stage_events_unit_stage_pass` is the race backstop, and a collision on it
answers the same sentence.

**Signals after commit.** `ws_manager.manager.notify_topic` is called only
after the write has committed, never for a write that rolled back: a station
that refetches on a signal for a change that does not exist shows stale data
under a fresh timestamp.

Refusals are `core.errors` domain errors (the house mapping in `main.py` turns
them into `{"detail": ...}` with their status); the printer's own refusals
arrive from `services.unit_labels` as HTTPException and pass through.
"""

from __future__ import annotations

import asyncio
import os
import re
from collections.abc import Iterable
from datetime import datetime
from typing import Any, Literal

from fastapi import HTTPException
from sqlalchemy import ColumnElement, func, or_, select, update
from sqlalchemy import text as sa_text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from core.defects import DEFECT_STAGES, QC_STAGE, clean_reason
from core.errors import ConflictError, NotFoundError, ValidationError
from core.logger import logger
from core.schemas import post_label
from core.serials import SERIAL_RE, serial_is_wellformed
from core.serials import mint_serial as _mint_serial
from core.timeutils import now_kyiv, start_of_day_kyiv, to_kyiv, today_kyiv
from database.config import AsyncSessionLocal
from database.models import (
    AdminActionLog,
    BatteryCell,
    BatteryConfig,
    BatteryUnit,
    CellManufacturer,
    DefectReason,
    ProductionSettings,
    StageEvent,
    TaskType,
    Worker,
    WorkerPhoto,
    WorkerSession,
    Workplace,
    WorkplaceBinding,
)
from services import unit_labels
from services.defect_service import get_defect_reasons
from services.station_pin import STATION_SESSION_LABEL
from services.workplace_qr import render_qr_sheet
from services.ws_manager import manager

ScanSource = Literal["station", "handheld", "manual"]
Verdict = Literal["ok", "defect"]

# The journal's type for every production decision a person makes from the
# panel. Outside journal_policy.COSMETIC_ACTIONS, so it is kept forever and
# needs no registration: who set the current article or scrapped a pack is
# exactly what an audit asks.
JOURNAL_ACTION = "Виробництво"

# How many labels one press may ask for. The contract's bound; a roll holds a
# few hundred and a typo of 2000 must not empty it.
MAX_UNITS_PER_RUN = 200

# Where a table's QR points when FRONTEND_URL is unset. The sticker is scanned
# by a phone camera, so it has to be the address the phones actually open.
DEFAULT_PUBLIC_BASE_URL = "https://svarog.net.ua"

# The two stages a plain scan records, by the kind of table it happens at.
_SCAN_STAGE = {"welding": "welded", "soldering": "soldered"}

# The workplace code rule, the same regex as ck_workplaces_code. Checked here
# first because a code past 16 characters would reach Postgres as a
# truncation error, not a CHECK violation, and answer 500.
_WORKPLACE_CODE_RE = re.compile(r"[0-9a-z_]{1,16}")
_STATION_KINDS = ("assembly", "welding", "soldering", "testing")
_LABEL_MAX = 80

# The admin's word for each kind, for the journal — never the English code.
# The task names work_logs already stores, and «ВТК» for the testing table:
# the same words the station screens show (stageLabels.ts).
_KIND_LABELS = {
    "assembly": TaskType.ASSEMBLY.value,
    "welding": TaskType.WELDING.value,
    "soldering": TaskType.SOLDERING.value,
    "testing": QC_STAGE,
}

# --- The contract's sentences (verbatim; the frontend shows `detail` as is) ---

UNATTRIBUTED_MESSAGE = (
    "Стіл не закріплений — виробіток нікому не зараховано. Відскануйте QR зі столу своїм телефоном."
)
NOT_WELDED = "Цей виріб ще не зварений. Спершу зварювання."
NOT_SOLDERED = "Цей виріб ще не пройшов паяння — відправте його на ділянку паяння."
ALREADY_READY = "Цей виріб уже готовий. Для повторної перевірки скануйте на столі ВТК."
IN_DEFECT = "Виріб у браку. Бригадир відкриває його на повторний прохід."
SCRAPPED = "Виріб списаний — сканування не зараховується."
DUPLICATE_SCAN = (
    "Цей номер уже відсканований на цьому етапі о {time}, {name}. "
    "Якщо це інший акумулятор — скануйте його власну етикетку; "
    "якщо цей пішов на переробку — бригадир відкриває його на повторний прохід."
)
UNKNOWN_SCANNER = "невідомо ким"
MALFORMED_SERIAL = "Номер виробу — рівно 10 цифр. Відскануйте етикетку ще раз."
BAD_CHECK_DIGIT = (
    "Номер {serial} не пройшов перевірку контрольної цифри. "
    "Відскануйте етикетку ще раз або введіть номер уважно."
)
UNKNOWN_SERIAL = "Виріб з номером {serial} не знайдено. Перевірте етикетку."
UNKNOWN_WORKPLACE = "Стіл «{code}» не знайдено. Перевірте QR на столі."
INACTIVE_WORKPLACE = "Стіл «{label}» вимкнено. Попросіть керівника зміни увімкнути його."
NO_STAGES_HERE = "На цьому столі не сканують етапи — це стіл «{label}»."
NO_CURRENT_BATTERY = (
    "Поточний виріб не вибрано. "
    "Виберіть батарею зі списку або попросіть керівника зміни встановити поточну."
)

# Copies of CONSTRAINT_MESSAGES lines (main.py), for the places this module
# must refuse before the database would: main.py cannot be imported from here.
NO_SUCH_BATTERY = "Такої батареї немає в довіднику — виберіть картку зі списку"
ALREADY_PASSED = "Цей етап для цього номера вже відсканований"
WORKPLACE_CODE_RULE = "Код столу — латиниця, цифри й підкреслення, до 16 символів"
UNKNOWN_STATION_KIND = "Невідомий тип робочого місця"

# --- Sentences this lane wrote (reported to the owner as NEW COPY) ---

TESTING_NEEDS_VERDICT = "Це стіл ВТК: відскануйте виріб і натисніть «Готово» або «Брак»."
VERDICT_ONLY_AT_TESTING = "Результат перевірки ставлять лише на столі ВТК — це стіл «{label}»."
MINT_ONLY_AT_ASSEMBLY = "Номери виробів друкують лише на столі складання — це стіл «{label}»."
INACTIVE_BATTERY = (
    "Картку «{name}» знято з виробництва. Виберіть іншу батарею або поверніть картку в довіднику."
)
QUANTITY_RANGE = "Кількість етикеток — від 1 до 200 за раз."
UNKNOWN_DEFECT_REASON = "Причини браку «{reason}» немає в довіднику. Виберіть причину зі списку."
UNKNOWN_DEFECT_STAGE = "Етапу браку «{stage}» немає в списку. Виберіть етап зі списку."
REWORK_ONLY_DEFECT = "На повторний прохід відкривають лише виріб у браку."
SCRAP_ONLY_DEFECT = "Списати можна лише виріб у браку."
WORKPLACE_LABEL_EMPTY = "Вкажіть назву столу."
WORKPLACE_LABEL_LONG = "Назва столу — не довше 80 символів."
WORKPLACE_NOT_FOUND = "Стіл не знайдено. Оновіть сторінку."
TOO_MANY_TABLES = (
    "На аркуш A4 вміщується не більше 35 столів, а увімкнених — {count}. "
    "Вимкніть столи, яких немає в цеху, і сформуйте аркуш знову."
)


class _SamePassError(Exception):
    """The unit already passed this stage in its current pass: the duplicate case."""

    def __init__(self, stage: str):
        super().__init__(stage)
        self.stage = stage


# =============================================================================
# Shapes (the contract's, one function each)
# =============================================================================


def _iso(value: datetime | None) -> str | None:
    """Every time this module sends, in Kyiv.

    A value written a moment ago is still the Python one (+03:00) and a value
    read back from Postgres arrives in UTC; the same instant spelled two ways
    would make a repeated read of an unchanged binding look like a change.
    """
    return to_kyiv(value).isoformat() if value is not None else None


def workplace_dict(workplace: Workplace) -> dict[str, Any]:
    return {
        "id": workplace.id,
        "code": workplace.code,
        "station_kind": workplace.station_kind,
        "label_uk": workplace.label_uk,
        "is_active": workplace.is_active,
        "display_order": workplace.display_order,
    }


def _workplace_ref(workplace: Workplace) -> dict[str, str]:
    return {"code": workplace.code, "label_uk": workplace.label_uk}


def bound_worker_dict(
    binding: WorkplaceBinding, worker: Worker, photo_version: int | None
) -> dict[str, Any]:
    return {
        "worker_id": worker.id,
        "full_name": worker.full_name,
        "unique_code": worker.unique_code,
        "post_label": post_label(worker.specialization) or None,
        "photo_version": photo_version,
        "bound_at": _iso(binding.bound_at),
    }


def battery_dict(battery: BatteryConfig) -> dict[str, Any]:
    return {
        "id": battery.id,
        "name": battery.name,
        "display_name": battery.display_name,
        "norm": battery.norm,
        "norm_weld": battery.norm_weld,
    }


def unit_view(unit: BatteryUnit, battery_name: str) -> dict[str, Any]:
    return {
        "id": unit.id,
        "serial": unit.serial,
        "battery_id": unit.battery_id,
        "battery_name": battery_name,
        "current_stage": unit.current_stage,
        "rework_pass": unit.rework_pass,
        "defect_reason": unit.defect_reason,
        "defect_stage": unit.defect_stage,
        "created_at": _iso(unit.created_at),
    }


def _event_dict(
    event: StageEvent,
    serial: str,
    battery_name: str,
    worker_name: str | None,
    workplace_code: str | None,
) -> dict[str, Any]:
    return {
        "id": event.id,
        "serial": serial,
        "battery_name": battery_name,
        "stage": event.stage,
        "pass_no": event.pass_no,
        "worker_id": event.worker_id,
        "worker_name": worker_name,
        "workplace_code": workplace_code,
        "scanned_at": _iso(event.scanned_at),
        "source": event.source,
        "defect_reason": event.defect_reason,
        "defect_stage": event.defect_stage,
    }


async def event_views(
    db: AsyncSession,
    *conditions: ColumnElement[bool],
    limit: int | None = None,
    newest_first: bool = False,
) -> list[dict[str, Any]]:
    """ScanEvent rows matching `conditions`, oldest first unless asked otherwise.

    `outerjoin` for the person and the table: both are SET NULL pointers, and a
    scan whose worker card was deleted or whose table was renamed away is still
    a scan. Ordered by (scanned_at, id) so two events in one second keep the
    order they were written in.
    """
    order = (
        (StageEvent.scanned_at.desc(), StageEvent.id.desc())
        if newest_first
        else (StageEvent.scanned_at, StageEvent.id)
    )
    stmt = (
        select(StageEvent, BatteryUnit.serial, BatteryConfig.name, Worker.full_name, Workplace.code)
        .join(BatteryUnit, BatteryUnit.id == StageEvent.unit_id)
        .join(BatteryConfig, BatteryConfig.id == BatteryUnit.battery_id)
        .outerjoin(Worker, Worker.id == StageEvent.worker_id)
        .outerjoin(Workplace, Workplace.id == StageEvent.workplace_id)
        .where(*conditions)
        .order_by(*order)
    )
    if limit is not None:
        stmt = stmt.limit(limit)
    rows = (await db.execute(stmt)).all()
    return [
        _event_dict(event, serial, battery_name, worker_name, code)
        for event, serial, battery_name, worker_name, code in rows
    ]


# =============================================================================
# Lookups
# =============================================================================


def _constraint_name(exc: IntegrityError) -> str:
    return getattr(getattr(exc.orig, "diag", None), "constraint_name", None) or ""


async def _workplace(db: AsyncSession, code: str) -> Workplace:
    """The table a code names, or the contract's 404. Codes are stored lower-case."""
    wanted = (code or "").strip()
    workplace = (
        await db.execute(select(Workplace).where(Workplace.code == wanted.lower()))
    ).scalar_one_or_none()
    if workplace is None:
        raise NotFoundError(UNKNOWN_WORKPLACE.format(code=wanted))
    return workplace


async def _active_workplace(db: AsyncSession, code: str) -> Workplace:
    workplace = await _workplace(db, code)
    if not workplace.is_active:
        raise ConflictError(INACTIVE_WORKPLACE.format(label=workplace.label_uk))
    return workplace


def _clean_serial(text: str) -> str:
    """The ten digits a wedge scanner typed, or the contract's 422.

    Stripped first: the scanner ends every read with a newline, and a phone
    keyboard's autocorrect adds spaces.
    """
    serial = (text or "").strip()
    if not SERIAL_RE.fullmatch(serial):
        raise ValidationError(MALFORMED_SERIAL)
    if not serial_is_wellformed(serial):
        raise ValidationError(BAD_CHECK_DIGIT.format(serial=serial))
    return serial


async def _unit_for_update(db: AsyncSession, serial: str) -> BatteryUnit:
    """The pack a serial names, row-locked until the transaction ends.

    The lock serialises two stations scanning the same pack at once: the second
    waits, then reads the stage the first one wrote. `populate_existing` so a
    unit already in the session is refreshed by the locking read rather than
    handed back as it was before the other transaction committed.
    """
    clean = _clean_serial(serial)
    unit = (
        await db.execute(
            select(BatteryUnit)
            .where(BatteryUnit.serial == clean)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if unit is None:
        raise NotFoundError(UNKNOWN_SERIAL.format(serial=clean))
    return unit


async def _battery_name(db: AsyncSession, battery_id: int) -> str:
    name = (
        await db.execute(select(BatteryConfig.name).where(BatteryConfig.id == battery_id))
    ).scalar_one()
    return str(name)


async def _open_binding_at(db: AsyncSession, workplace_id: int) -> WorkplaceBinding | None:
    """Who holds a table now, read without a lock (a bind locks through `_open_bindings_locked`)."""
    stmt = select(WorkplaceBinding).where(
        WorkplaceBinding.workplace_id == workplace_id, WorkplaceBinding.released_at.is_(None)
    )
    return (await db.execute(stmt)).scalar_one_or_none()


async def _open_binding_of(
    db: AsyncSession, worker_id: int, *, lock: bool = False
) -> WorkplaceBinding | None:
    stmt = select(WorkplaceBinding).where(
        WorkplaceBinding.worker_id == worker_id, WorkplaceBinding.released_at.is_(None)
    )
    if lock:
        stmt = stmt.with_for_update()
    return (await db.execute(stmt)).scalar_one_or_none()


async def _open_bindings_locked(
    db: AsyncSession, workplace_id: int, worker_id: int
) -> tuple[WorkplaceBinding | None, WorkplaceBinding | None]:
    """The table's open binding and the worker's own, locked in one statement.

    One statement in id order, never two (review of 11.09.2026): two workers
    swapping tables at the same moment each need both rows, and taken one at a
    time each held the row the other wanted next — a deadlock Postgres broke by
    aborting one phone with a 500. Locked in one order, the second waits, then
    reads both rows closed. `populate_existing` so a row already in the session
    is refreshed by the locking read. One row can be both: he holds this table.
    """
    rows = (
        (
            await db.execute(
                select(WorkplaceBinding)
                .where(
                    WorkplaceBinding.released_at.is_(None),
                    or_(
                        WorkplaceBinding.workplace_id == workplace_id,
                        WorkplaceBinding.worker_id == worker_id,
                    ),
                )
                .order_by(WorkplaceBinding.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    occupant = next((row for row in rows if row.workplace_id == workplace_id), None)
    own = next((row for row in rows if row.worker_id == worker_id), None)
    return occupant, own


async def _photo_version(db: AsyncSession, worker_id: int) -> int | None:
    version = (
        await db.execute(select(WorkerPhoto.version).where(WorkerPhoto.worker_id == worker_id))
    ).scalar_one_or_none()
    return int(version) if version is not None else None


async def _bound_worker(
    db: AsyncSession, binding: WorkplaceBinding | None
) -> dict[str, Any] | None:
    """The BoundWorker for an open binding, or None when nobody is behind it.

    A binding whose worker card was deleted (SET NULL) names nobody; the table
    reads as free.
    """
    if binding is None or binding.worker_id is None:
        return None
    worker = await db.get(Worker, binding.worker_id)
    if worker is None:
        return None
    return bound_worker_dict(binding, worker, await _photo_version(db, worker.id))


async def _credited_worker(db: AsyncSession, workplace_id: int) -> Worker | None:
    """Whoever holds this table right now — the person a scan here pays."""
    binding = await _open_binding_at(db, workplace_id)
    if binding is None or binding.worker_id is None:
        return None
    return await db.get(Worker, binding.worker_id)


def _release(binding: WorkplaceBinding, reason: str, at: datetime) -> None:
    binding.released_at = at
    binding.release_reason = reason


# What «Пристрої» says ended a table PIN's device (below).
STATION_SESSION_ENDED = "Автоматично (стіл звільнено)"


async def _end_station_sessions(db: AsyncSession, seats: Iterable[tuple[int | None, str]]) -> None:
    """Revoke the device a PIN login opened at a table, once its person no longer holds it.

    `POST /auth/station-login` leaves a 12-hour cookie in the station PC's
    browser, on a `worker_sessions` row labelled «Стіл {code}». The seat can end
    long before that — «Звільнити стіл» on the phone, a colleague taking the
    table, the move to another one, the 23:50 close — and the cookie would stay
    live on a shared PC for somebody who has walked away, with the own-PIN page
    (which asks for no old PIN) one address away. So the device ends with the
    seat (wave 3 review, 11.09.2026). The caller commits.
    """
    now = now_kyiv()
    for worker_id, code in seats:
        if worker_id is None:
            continue
        await db.execute(
            update(WorkerSession)
            .where(
                WorkerSession.worker_id == worker_id,
                WorkerSession.device_label == STATION_SESSION_LABEL.format(code=code),
                WorkerSession.revoked_at.is_(None),
            )
            .values(revoked_at=now, revoked_reason=STATION_SESSION_ENDED)
            .execution_options(synchronize_session=False)
        )


def _journal(db: AsyncSession, actor: Worker, description: str) -> None:
    db.add(
        AdminActionLog(
            admin_name=actor.full_name, action_type=JOURNAL_ACTION, description=description
        )
    )


async def _notify(topics: Iterable[str], reason: str) -> None:
    """Signal each topic once. Called only after a commit.

    A failure here is logged and swallowed: the write has already happened,
    and the screens' refetch interval covers a lost signal.
    """
    for topic in dict.fromkeys(topics):
        try:
            await manager.notify_topic(topic, reason)
        except Exception as exc:
            logger.warning("[PRODUCTION] Topic signal %s failed: %s", topic, exc)


def _station_topic(code: str) -> str:
    return f"station:{code}"


# =============================================================================
# The transition rule
# =============================================================================


def _next_stage(current: str, kind: str, verdict: Verdict | None = None) -> str:
    """The stage a pack moves to when it is scanned at a table of this kind.

    The contract's table, in one place. Raises ConflictError with the refusal
    sentence, or `_SamePassError` when the pack has already passed this very stage in
    its current pass — the caller turns that into the duplicate sentence, which
    needs the earlier event's time and person. A `defect` pack may be re-tested
    freely; re-entry at welding or soldering needs the shift lead's `/rework`,
    which is what makes a genuine second weld legal and a second beep illegal.

    A `ready` pack may be re-tested too: the refusal it gets at welding and
    soldering sends it to the testing table «для повторної перевірки», so that
    table has to take it — a pack that fails a second check goes to `defect`
    like any other (11.09.2026).
    """
    if current == "scrapped":
        raise ConflictError(SCRAPPED)
    if kind == "testing":
        if current in ("soldered", "defect", "ready"):
            return "ready" if verdict == "ok" else "defect"
        raise ConflictError(NOT_SOLDERED)
    if current == "ready":
        raise ConflictError(ALREADY_READY)
    if current == "defect":
        raise ConflictError(IN_DEFECT)
    if kind == "welding":
        if current == "assembled":
            return "welded"
        raise _SamePassError("welded")
    if kind == "soldering":
        if current == "welded":
            return "soldered"
        if current == "assembled":
            raise ConflictError(NOT_WELDED)
        raise _SamePassError("soldered")
    raise ValueError(f"no stage is scanned at a {kind!r} workplace")


async def _duplicate_refusal(db: AsyncSession, unit: BatteryUnit, stage: str) -> ConflictError:
    """The duplicate sentence, naming when and by whom this stage was scanned.

    HH:MM in Kyiv; «невідомо ким» when the earlier scan paid nobody. When no
    such event exists at all (a pack whose stage was set by hand), the unique
    index's own sentence stands in, since there is no time to name.
    """
    row = (
        await db.execute(
            select(StageEvent.scanned_at, Worker.full_name)
            .outerjoin(Worker, Worker.id == StageEvent.worker_id)
            .where(
                StageEvent.unit_id == unit.id,
                StageEvent.stage == stage,
                StageEvent.pass_no == unit.rework_pass,
            )
            .order_by(StageEvent.id)
            .limit(1)
        )
    ).first()
    if row is None:
        return ConflictError(ALREADY_PASSED)
    scanned_at, full_name = row
    return ConflictError(
        DUPLICATE_SCAN.format(
            time=to_kyiv(scanned_at).strftime("%H:%M"), name=full_name or UNKNOWN_SCANNER
        )
    )


async def _defect_fields(
    db: AsyncSession, reason: str | None, stage: str | None
) -> tuple[str | None, str]:
    """A defect's reason and stage, checked against what the foreman may pick.

    The reason is optional (owner decision of 18.08.2026: a cause nobody can
    name must not block the record) and, when given, must be a reason still in
    use; the dictionary's own spelling is stored, as a text copy. The stage
    defaults to «ВТК», the table where a failed test is found.
    """
    name = clean_reason(reason)
    if name is not None:
        known = (
            (
                await db.execute(
                    select(DefectReason.code).where(
                        func.lower(DefectReason.code) == name.lower(),
                        DefectReason.is_retired.isnot(True),
                    )
                )
            )
            .scalars()
            .first()
        )
        if known is None:
            raise ValidationError(UNKNOWN_DEFECT_REASON.format(reason=name))
        name = known
    where = clean_reason(stage) or QC_STAGE
    if where not in DEFECT_STAGES:
        raise ValidationError(UNKNOWN_DEFECT_STAGE.format(stage=where))
    return name, where


# =============================================================================
# Settings: the current article
# =============================================================================


async def ensure_settings(db: AsyncSession) -> ProductionSettings:
    """The one settings row, created if a hand-made database lacks it."""
    row = await db.get(ProductionSettings, 1)
    if row is None:
        await db.execute(pg_insert(ProductionSettings).values(id=1).on_conflict_do_nothing())
        row = await db.get(ProductionSettings, 1)
    assert row is not None  # noqa: S101 — the insert above guarantees it
    return row


async def current_battery(db: AsyncSession) -> BatteryConfig | None:
    settings = await ensure_settings(db)
    if settings.current_battery_id is None:
        return None
    return await db.get(BatteryConfig, settings.current_battery_id)


async def settings_view(db: AsyncSession) -> dict[str, Any]:
    battery = await current_battery(db)
    return {"current_battery": battery_dict(battery) if battery else None}


async def set_current_battery(
    db: AsyncSession, battery_id: int | None, actor: Worker
) -> dict[str, Any]:
    """Set (or clear, with None) what the assembly station mints for by default.

    A card taken out of production is refused: the station would print labels
    for an article the plant no longer builds. Setting the value it already
    holds writes nothing and signals nobody.
    """
    settings = await ensure_settings(db)
    battery: BatteryConfig | None = None
    if battery_id is not None:
        battery = await db.get(BatteryConfig, battery_id)
        if battery is None:
            raise NotFoundError(NO_SUCH_BATTERY)
        if not battery.is_active:
            raise ConflictError(INACTIVE_BATTERY.format(name=battery.name))

    new_id = battery.id if battery is not None else None
    if settings.current_battery_id == new_id:
        return {"current_battery": battery_dict(battery) if battery else None}

    settings.current_battery_id = new_id
    _journal(
        db,
        actor,
        f"Поточний виріб: «{battery.name}»" if battery else "Поточний виріб знято",
    )
    await db.commit()

    codes = (
        (await db.execute(select(Workplace.code).where(Workplace.is_active.is_(True))))
        .scalars()
        .all()
    )
    await _notify(["production", *(_station_topic(c) for c in codes)], "current_battery")
    return {"current_battery": battery_dict(battery) if battery else None}


# =============================================================================
# Units: minting and reprinting
# =============================================================================


async def create_units(
    db: AsyncSession, workplace_code: str, battery_id: int | None, quantity: int
) -> dict[str, Any]:
    """Mint `quantity` serials at an assembly table and queue one label each.

    One `nextval` per unit, never a Python max+1: two assembly stations minting
    in the same second must not collide on the unique index. The labels are
    queued BEFORE the commit, so a printer refusal (404/409/503/422 from
    `unit_labels`) rolls the units back; the sequence numbers it burnt are
    gone, which is right for a serial. `created_by_id` is whoever holds the
    assembly table, when anybody does.
    """
    if not 1 <= quantity <= MAX_UNITS_PER_RUN:
        raise ValidationError(QUANTITY_RANGE)
    workplace = await _active_workplace(db, workplace_code)
    if workplace.station_kind != "assembly":
        raise ConflictError(MINT_ONLY_AT_ASSEMBLY.format(label=workplace.label_uk))

    battery: BatteryConfig | None
    if battery_id is not None:
        battery = await db.get(BatteryConfig, battery_id)
        if battery is None:
            raise NotFoundError(NO_SUCH_BATTERY)
    else:
        battery = await current_battery(db)
        if battery is None:
            raise ConflictError(NO_CURRENT_BATTERY)
    if not battery.is_active:
        raise ConflictError(INACTIVE_BATTERY.format(name=battery.name))

    maker = await _credited_worker(db, workplace.id)
    serials: list[str] = []
    for _ in range(quantity):
        n = (await db.execute(sa_text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
        serials.append(_mint_serial(int(n)))

    now = now_kyiv()
    db.add_all(
        [
            BatteryUnit(
                serial=serial,
                battery_id=battery.id,
                current_stage="assembled",
                rework_pass=1,
                created_at=now,
                created_by_id=maker.id if maker is not None else None,
            )
            for serial in serials
        ]
    )
    await db.flush()

    snapshot = battery_dict(battery)
    try:
        printer_label = await unit_labels.queue_unit_labels(db, serials, battery, today_kyiv())
    except HTTPException:
        await db.rollback()
        raise
    await db.commit()

    logger.info(
        "[PRODUCTION] Minted %s serials for %s at %s",
        len(serials),
        snapshot["name"],
        workplace_code,
    )
    await _notify([_station_topic(workplace.code), "production"], "units")
    return {
        "units": [{"serial": serial} for serial in serials],
        "battery": snapshot,
        "printer_label": printer_label,
    }


async def reprint_unit(db: AsyncSession, serial: str, workplace_code: str) -> dict[str, Any]:
    """Print the SAME serial again and record that it happened. Never mints.

    The label is dated with the day the pack was made, not today. Any active
    table may ask: a label too scuffed to scan is found at welding or at the
    testing table as often as at assembly, and the event records where.
    """
    workplace = await _active_workplace(db, workplace_code)
    unit = await _unit_for_update(db, serial)
    battery = await db.get(BatteryConfig, unit.battery_id)
    assert battery is not None  # noqa: S101 — battery_id is RESTRICT, NOT NULL
    printer_label = await unit_labels.queue_unit_labels(
        db, [unit.serial], battery, to_kyiv(unit.created_at).date()
    )

    worker = await _credited_worker(db, workplace.id)
    db.add(
        StageEvent(
            unit_id=unit.id,
            stage="reprint",
            pass_no=unit.rework_pass,
            worker_id=worker.id if worker is not None else None,
            specialization_code=worker.specialization if worker is not None else None,
            workplace_id=workplace.id,
            scanned_at=now_kyiv(),
            source="station",
        )
    )
    unit_serial = unit.serial
    await db.commit()

    await _notify([_station_topic(workplace.code), "production"], "units")
    return {"serial": unit_serial, "printer_label": printer_label}


# =============================================================================
# Scans and test results
# =============================================================================


async def _scan_result(
    db: AsyncSession, unit: BatteryUnit, event: StageEvent, worker: Worker | None, code: str
) -> dict[str, Any]:
    battery_name = await _battery_name(db, unit.battery_id)
    return {
        "unit": unit_view(unit, battery_name),
        "event": _event_dict(
            event, unit.serial, battery_name, worker.full_name if worker else None, code
        ),
        "credited": (
            {"worker_id": worker.id, "full_name": worker.full_name} if worker is not None else None
        ),
        "message": f"Зараховано: {worker.full_name}."
        if worker is not None
        else UNATTRIBUTED_MESSAGE,
    }


async def record_scan(
    db: AsyncSession, serial: str, workplace_code: str, source: ScanSource = "station"
) -> dict[str, Any]:
    """A plain scan at a welding or soldering table.

    The event is credited to whoever holds the table at this moment, and its
    `specialization_code` is that person's post now — a promotion next month
    must not reprice this scan. `pass_no` is the pack's rework pass, so the
    second weld after a rework is a new fact and a second beep is a duplicate.
    """
    workplace = await _active_workplace(db, workplace_code)
    kind = workplace.station_kind
    if kind == "testing":
        raise ConflictError(TESTING_NEEDS_VERDICT)
    if kind not in _SCAN_STAGE:
        raise ConflictError(NO_STAGES_HERE.format(label=workplace.label_uk))
    assert kind is not None  # noqa: S101 — narrowed by the membership test above

    unit = await _unit_for_update(db, serial)
    try:
        target = _next_stage(unit.current_stage, kind)
    except _SamePassError as same:
        raise await _duplicate_refusal(db, unit, same.stage) from None

    worker = await _credited_worker(db, workplace.id)
    event = StageEvent(
        unit_id=unit.id,
        stage=target,
        pass_no=unit.rework_pass,
        worker_id=worker.id if worker is not None else None,
        specialization_code=worker.specialization if worker is not None else None,
        workplace_id=workplace.id,
        scanned_at=now_kyiv(),
        source=source,
    )
    # The unique index is the backstop for a race the row lock above did not
    # see (a pack whose stage cache disagrees with its events). A savepoint, so
    # the collision can still be answered with the time and the person.
    try:
        async with db.begin_nested():
            db.add(event)
            await db.flush()
    except IntegrityError as exc:
        if _constraint_name(exc) != "uq_stage_events_unit_stage_pass":
            raise
        raise await _duplicate_refusal(db, unit, target) from None

    unit.current_stage = target
    await db.flush()
    result = await _scan_result(db, unit, event, worker, workplace.code)
    await db.commit()

    await _notify([_station_topic(workplace.code), "production"], "scan")
    return result


async def record_test_result(
    db: AsyncSession,
    serial: str,
    workplace_code: str,
    verdict: Verdict,
    defect_reason: str | None = None,
    defect_stage: str | None = None,
) -> dict[str, Any]:
    """The testing table's verdict: «Готово» moves the pack to ready, «Брак» to defect.

    A defect pack may be tested again as often as anyone likes (re-test is
    free); an ok verdict clears its defect fields. Only a testing table gives a
    verdict.
    """
    workplace = await _active_workplace(db, workplace_code)
    kind = workplace.station_kind
    if kind != "testing":
        if kind in _SCAN_STAGE:
            raise ConflictError(VERDICT_ONLY_AT_TESTING.format(label=workplace.label_uk))
        raise ConflictError(NO_STAGES_HERE.format(label=workplace.label_uk))

    ok = verdict == "ok"
    reason: str | None = None
    stage: str | None = None
    if not ok:
        reason, stage = await _defect_fields(db, defect_reason, defect_stage)

    unit = await _unit_for_update(db, serial)
    target = _next_stage(unit.current_stage, "testing", verdict)

    worker = await _credited_worker(db, workplace.id)
    event = StageEvent(
        unit_id=unit.id,
        stage="tested_ok" if ok else "tested_defect",
        pass_no=unit.rework_pass,
        worker_id=worker.id if worker is not None else None,
        specialization_code=worker.specialization if worker is not None else None,
        workplace_id=workplace.id,
        scanned_at=now_kyiv(),
        source="station",
        defect_reason=reason,
        defect_stage=stage,
    )
    db.add(event)
    unit.current_stage = target
    unit.defect_reason = reason
    unit.defect_stage = stage
    await db.flush()
    result = await _scan_result(db, unit, event, worker, workplace.code)
    await db.commit()

    await _notify([_station_topic(workplace.code), "production"], "scan" if ok else "defect")
    return result


# =============================================================================
# The defect shelf: manual defect, rework, scrap (MANAGE_PRODUCTION)
# =============================================================================


async def mark_defect(
    db: AsyncSession,
    serial: str,
    defect_reason: str | None,
    defect_stage: str | None,
    actor: Worker,
) -> dict[str, Any]:
    """A defect spotted away from the testing table (the K5 «any stage» case).

    The same effect as a failed test: a `tested_defect` event, source `manual`,
    no table. The event names the person who marked it, so the defect shelf can
    say who found it and the dashboard's «nobody bound» count is not inflated
    by decisions made at a desk.
    """
    reason, stage = await _defect_fields(db, defect_reason, defect_stage)
    unit = await _unit_for_update(db, serial)
    if unit.current_stage == "scrapped":
        raise ConflictError(SCRAPPED)

    db.add(
        StageEvent(
            unit_id=unit.id,
            stage="tested_defect",
            pass_no=unit.rework_pass,
            worker_id=actor.id,
            specialization_code=actor.specialization,
            workplace_id=None,
            scanned_at=now_kyiv(),
            source="manual",
            defect_reason=reason,
            defect_stage=stage,
        )
    )
    unit.current_stage = "defect"
    unit.defect_reason = reason
    unit.defect_stage = stage
    battery_name = await _battery_name(db, unit.battery_id)
    _journal(
        db,
        actor,
        f"Брак вручну: виріб {unit.serial} («{battery_name}»), "
        f"причина «{reason or 'не вказано'}», етап «{stage}»",
    )
    await db.flush()
    view = unit_view(unit, battery_name)
    await db.commit()

    await _notify(["production"], "defect")
    return view


async def rework_unit(db: AsyncSession, serial: str, actor: Worker) -> dict[str, Any]:
    """Open a defect pack for another pass through the line.

    Back to `assembled`, `rework_pass + 1`, defect fields cleared: the next weld
    is a new pass and therefore a new fact. Nine passes are eight reworks; past
    that `ck_battery_units_rework_pass` refuses at the flush and main.py answers
    with its sentence.
    """
    unit = await _unit_for_update(db, serial)
    if unit.current_stage != "defect":
        raise ConflictError(REWORK_ONLY_DEFECT)
    unit.current_stage = "assembled"
    unit.rework_pass = unit.rework_pass + 1
    unit.defect_reason = None
    unit.defect_stage = None
    await db.flush()

    battery_name = await _battery_name(db, unit.battery_id)
    _journal(
        db,
        actor,
        f"Повторний прохід: виріб {unit.serial} («{battery_name}»), прохід {unit.rework_pass}",
    )
    view = unit_view(unit, battery_name)
    await db.commit()

    await _notify(["production"], "defect")
    return view


async def scrap_unit(db: AsyncSession, serial: str, actor: Worker) -> dict[str, Any]:
    """Take a defect pack off the shelf for good. It keeps why it failed."""
    unit = await _unit_for_update(db, serial)
    if unit.current_stage != "defect":
        raise ConflictError(SCRAP_ONLY_DEFECT)
    unit.current_stage = "scrapped"
    await db.flush()

    battery_name = await _battery_name(db, unit.battery_id)
    _journal(db, actor, f"Списано: виріб {unit.serial} («{battery_name}»)")
    view = unit_view(unit, battery_name)
    await db.commit()

    await _notify(["production"], "defect")
    return view


# =============================================================================
# Bindings: who stands at which table
# =============================================================================


async def bind_worker(
    db: AsyncSession,
    worker: Worker,
    workplace_code: str,
    displace: bool = False,
    expected_occupant_id: int | None = None,
) -> dict[str, Any]:
    """Put a worker at a table from his phone.

    - the table he already holds: nothing changes (a second scan of the same
      sticker is harmless);
    - somebody else holds it and `displace` is false: `occupied`, with who, and
      nothing is written — the phone names the occupant before it offers to
      take the table;
    - `displace`: the occupant is released `displaced` — unless the phone said
      whom it showed (`expected_occupant_id`) and somebody else sits there by
      now; then `occupied` again, with the person actually there. Only the
      server can close the gap between the phone's last read and this write,
      and a worker must never remove someone he was not shown (11.09.2026);
    - he holds another table: that one is released `moved`, and the answer
      carries which, so the phone can say it.

    The two partial unique indexes settle a race between two phones; their
    violation reaches main.py and answers the index's own sentence.
    """
    workplace = await _active_workplace(db, workplace_code)
    occupant, own = await _open_bindings_locked(db, workplace.id, worker.id)
    here = workplace_dict(workplace)

    if own is not None and own.workplace_id == workplace.id:
        return {
            "result": "bound",
            "binding": await _bound_worker(db, own),
            "workplace": here,
            "occupant": None,
            "moved_from": None,
        }

    somebody_else = (
        occupant is not None
        and occupant.worker_id is not None
        and expected_occupant_id is not None
        and occupant.worker_id != expected_occupant_id
    )
    if occupant is not None and occupant.worker_id is not None and (not displace or somebody_else):
        return {
            "result": "occupied",
            "binding": None,
            "workplace": here,
            "occupant": await _bound_worker(db, occupant),
            "moved_from": None,
        }

    now = now_kyiv()
    touched = [workplace.code]
    ended: list[tuple[int | None, str]] = []
    # An open binding whose card was deleted names nobody; it is cleared
    # without asking, or the table would stay occupied by no one for good.
    if occupant is not None:
        _release(occupant, "displaced", now)
        ended.append((occupant.worker_id, workplace.code))
    moved_from: dict[str, str] | None = None
    if own is not None:
        previous = await db.get(Workplace, own.workplace_id)
        _release(own, "moved", now)
        if previous is not None:
            moved_from = _workplace_ref(previous)
            touched.append(previous.code)
            ended.append((worker.id, previous.code))
    # Releases first: the partial uniques must see the old rows closed before
    # the new one arrives.
    await db.flush()
    await _end_station_sessions(db, ended)

    binding = WorkplaceBinding(workplace_id=workplace.id, worker_id=worker.id, bound_at=now)
    db.add(binding)
    await db.flush()
    bound = bound_worker_dict(binding, worker, await _photo_version(db, worker.id))
    await db.commit()

    await _notify([*(_station_topic(c) for c in touched), "production"], "binding")
    return {
        "result": "bound",
        "binding": bound,
        "workplace": here,
        "occupant": None,
        "moved_from": moved_from,
    }


async def release_binding(db: AsyncSession, worker: Worker, reason: str = "left") -> dict[str, Any]:
    """Release whatever table this worker holds («Звільнити стіл»)."""
    own = await _open_binding_of(db, worker.id, lock=True)
    if own is None:
        return {"released": False, "workplace": None}
    workplace = await db.get(Workplace, own.workplace_id)
    _release(own, reason, now_kyiv())
    if workplace is not None:
        await _end_station_sessions(db, [(worker.id, workplace.code)])
    await db.commit()

    if workplace is None:
        return {"released": True, "workplace": None}
    await _notify([_station_topic(workplace.code), "production"], "binding")
    return {"released": True, "workplace": workplace_dict(workplace)}


async def close_open_bindings(db: AsyncSession | None = None) -> int:
    """Release every open binding with `shift_end` — the 23:50 job.

    Without it a worker who went home bound would be credited tomorrow morning
    for whoever scans at his table before he binds again. Opens its own session
    when the scheduler calls it; a test passes one.
    """
    if db is None:
        async with AsyncSessionLocal() as session:
            return await close_open_bindings(session)

    released = (
        await db.execute(
            update(WorkplaceBinding)
            .where(WorkplaceBinding.released_at.is_(None))
            .values(released_at=now_kyiv(), release_reason="shift_end")
            .returning(WorkplaceBinding.workplace_id, WorkplaceBinding.worker_id)
        )
    ).all()
    if not released:
        await db.commit()
        return 0

    code_of = dict(
        (
            await db.execute(
                select(Workplace.id, Workplace.code).where(
                    Workplace.id.in_({row.workplace_id for row in released})
                )
            )
        )
        .tuples()
        .all()
    )
    await _end_station_sessions(
        db,
        [
            (row.worker_id, code_of[row.workplace_id])
            for row in released
            if row.workplace_id in code_of
        ],
    )
    await db.commit()
    logger.info("[PRODUCTION] Shift end: released %s table bindings", len(released))
    await _notify([*(_station_topic(c) for c in code_of.values()), "production"], "binding")
    return len(released)


# =============================================================================
# Station and phone reads
# =============================================================================


async def station_view(db: AsyncSession, code: str) -> dict[str, Any]:
    """Everything one station's screen shows, in one read.

    `today.assembled` is plant-wide (a pack carries no table); the four event
    counts and `last_scan` are this table's, today in Kyiv. A reprint is a
    label, not a scan: it is in neither (review of 11.09.2026 — the tile and
    the counts disagreed). An inactive table is returned, not refused — its
    screen says it is switched off.
    """
    workplace = await _workplace(db, code)
    binding = await _open_binding_at(db, workplace.id)
    day_start = start_of_day_kyiv()

    assembled = (
        await db.execute(
            select(func.count(BatteryUnit.id)).where(BatteryUnit.created_at >= day_start)
        )
    ).scalar_one()
    counted = dict(
        (
            await db.execute(
                select(StageEvent.stage, func.count(StageEvent.id))
                .where(StageEvent.workplace_id == workplace.id, StageEvent.scanned_at >= day_start)
                .group_by(StageEvent.stage)
            )
        )
        .tuples()
        .all()
    )
    last = await event_views(
        db,
        StageEvent.workplace_id == workplace.id,
        StageEvent.scanned_at >= day_start,
        StageEvent.stage != "reprint",
        limit=1,
        newest_first=True,
    )
    battery = await current_battery(db)
    return {
        "workplace": workplace_dict(workplace),
        "binding": await _bound_worker(db, binding),
        "current_battery": battery_dict(battery) if battery else None,
        "today": {
            "assembled": int(assembled),
            "welded": int(counted.get("welded", 0)),
            "soldered": int(counted.get("soldered", 0)),
            "tested_ok": int(counted.get("tested_ok", 0)),
            "tested_defect": int(counted.get("tested_defect", 0)),
        },
        "last_scan": last[0] if last else None,
    }


async def station_batteries(db: AsyncSession) -> list[dict[str, Any]]:
    """The assembly picker's cards: `GET /foreman/batteries/active`'s rows plus two fields.

    The same `outerjoin`s and for the same reason (invariant 3): an inner join
    would drop every card whose cell has no maker, and take it off the picker.
    `id` stays a string, as the foreman route has always sent it.
    """
    rows = (
        await db.execute(
            select(BatteryConfig, CellManufacturer.name)
            .outerjoin(BatteryCell, BatteryCell.code == BatteryConfig.cell_code)
            .outerjoin(CellManufacturer, CellManufacturer.code == BatteryCell.manufacturer_code)
            .where(BatteryConfig.is_active.is_(True))
            .order_by(BatteryConfig.name)
        )
    ).all()
    return [
        {
            "id": str(battery.id),
            "name": battery.name,
            "norm": battery.norm,
            "weight": battery.weight,
            "manufacturer": manufacturer,
            "cell_code": battery.cell_code,
            "display_name": battery.display_name,
            "norm_weld": battery.norm_weld,
        }
        for battery, manufacturer in rows
    ]


async def station_defect_reasons(db: AsyncSession) -> dict[str, Any]:
    """The testing table's defect picker: the foreman's shape, retired reasons left out."""
    reasons = await get_defect_reasons(db)
    return {
        "reasons": [{"id": r.id, "code": r.code} for r in reasons],
        "stages": list(DEFECT_STAGES),
    }


async def phone_workplace(db: AsyncSession, worker: Worker, code: str) -> dict[str, Any]:
    """What the phone shows after scanning a table's QR, before any button.

    `occupant` is whoever holds this table now, the caller included;
    `own_binding` is the caller's open binding at ANOTHER table. An inactive
    table is returned with `is_active: false`, not refused.
    """
    workplace = await _workplace(db, code)
    occupant = await _bound_worker(db, await _open_binding_at(db, workplace.id))
    own = await _open_binding_of(db, worker.id)
    own_ref: dict[str, str] | None = None
    if own is not None and own.workplace_id != workplace.id:
        elsewhere = await db.get(Workplace, own.workplace_id)
        own_ref = _workplace_ref(elsewhere) if elsewhere is not None else None
    return {"workplace": workplace_dict(workplace), "occupant": occupant, "own_binding": own_ref}


# =============================================================================
# Workplaces (VIEW to list, MANAGE to change)
# =============================================================================


def _clean_label(value: str) -> str:
    label = " ".join((value or "").split())
    if not label:
        raise ValidationError(WORKPLACE_LABEL_EMPTY)
    if len(label) > _LABEL_MAX:
        raise ValidationError(WORKPLACE_LABEL_LONG)
    return label


def _clean_kind(value: str | None) -> str | None:
    kind = (value or "").strip() or None
    if kind is not None and kind not in _STATION_KINDS:
        raise ValidationError(UNKNOWN_STATION_KIND)
    return kind


async def list_workplaces(db: AsyncSession) -> list[dict[str, Any]]:
    """Every table in sheet order, with whoever holds it."""
    workplaces = (
        (await db.execute(select(Workplace).order_by(Workplace.display_order, Workplace.id)))
        .scalars()
        .all()
    )
    rows = (
        await db.execute(
            select(WorkplaceBinding, Worker, WorkerPhoto.version)
            .join(Worker, Worker.id == WorkplaceBinding.worker_id)
            .outerjoin(WorkerPhoto, WorkerPhoto.worker_id == Worker.id)
            .where(WorkplaceBinding.released_at.is_(None))
        )
    ).all()
    held = {
        binding.workplace_id: bound_worker_dict(binding, worker, version)
        for binding, worker, version in rows
    }
    return [{**workplace_dict(wp), "binding": held.get(wp.id)} for wp in workplaces]


async def create_workplace(
    db: AsyncSession,
    actor: Worker,
    code: str,
    station_kind: str | None,
    label_uk: str,
    display_order: int | None = None,
) -> dict[str, Any]:
    """A new table. The code is lower-cased: it travels in a URL nobody types."""
    clean_code = (code or "").strip().lower()
    if not _WORKPLACE_CODE_RE.fullmatch(clean_code):
        raise ValidationError(WORKPLACE_CODE_RULE)
    workplace = Workplace(
        code=clean_code,
        station_kind=_clean_kind(station_kind),
        label_uk=_clean_label(label_uk),
        is_active=True,
        display_order=display_order if display_order is not None else 9999,
    )
    db.add(workplace)
    await db.flush()
    _journal(db, actor, f"Додано стіл «{workplace.label_uk}» ({workplace.code})")
    view = workplace_dict(workplace)
    await db.commit()

    await _notify([_station_topic(clean_code), "production"], "workplaces")
    return view


async def update_workplace(
    db: AsyncSession, actor: Worker, workplace_id: int, changes: dict[str, Any]
) -> dict[str, Any]:
    """Change only the keys given: an absent key is «не чіпати».

    The code never changes — it is printed on a laminated sticker. A table is
    switched off rather than deleted, because where a scan happened outlives
    the furniture.
    """
    workplace = await db.get(Workplace, workplace_id)
    if workplace is None:
        raise NotFoundError(WORKPLACE_NOT_FOUND)

    said: list[str] = []
    if "station_kind" in changes:
        workplace.station_kind = kind = _clean_kind(changes["station_kind"])
        said.append(f"тип «{_KIND_LABELS[kind]}»" if kind else "без типу")
    if "label_uk" in changes:
        workplace.label_uk = _clean_label(changes["label_uk"])
        said.append(f"назва «{workplace.label_uk}»")
    if "is_active" in changes and changes["is_active"] is not None:
        workplace.is_active = bool(changes["is_active"])
        said.append("увімкнено" if workplace.is_active else "вимкнено")
    if "display_order" in changes and changes["display_order"] is not None:
        workplace.display_order = int(changes["display_order"])
        said.append(f"порядок {workplace.display_order}")
    await db.flush()

    view = workplace_dict(workplace)
    if said:
        _journal(db, actor, f"Змінено стіл {workplace.code}: " + ", ".join(said))
    await db.commit()

    if said:
        await _notify([_station_topic(workplace.code), "production"], "workplaces")
    return view


def qr_base_url() -> str:
    """The address a table's QR opens: the frontend's public origin."""
    return os.getenv("FRONTEND_URL", "").strip() or DEFAULT_PUBLIC_BASE_URL


async def qr_sheet_png(db: AsyncSession) -> bytes:
    """One A4 sheet of the active tables' QR codes, in sheet order."""
    pairs = [
        (code, label)
        for code, label in (
            await db.execute(
                select(Workplace.code, Workplace.label_uk)
                .where(Workplace.is_active.is_(True))
                .order_by(Workplace.display_order, Workplace.id)
            )
        ).all()
    ]
    try:
        return await asyncio.to_thread(render_qr_sheet, pairs, qr_base_url())
    except ValueError as exc:
        raise ConflictError(TOO_MANY_TABLES.format(count=len(pairs))) from exc
