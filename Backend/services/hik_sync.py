"""The plant's staff, mirrored into the Hik-Connect portal that opens the door («ХК-1»).

**What it does.** `reconcile` diffs who should be able to walk in
(`employment_dates.hik_desired()` -- the whole staff, the hidden included)
against who the portal holds, and closes the gap one person at a time: a new
hire is added into the department that carries the access level, with their
ERP photograph; a renamed card is renamed in the portal; an archived,
not-yet-started or outside-partner card loses the door. **Access is membership
of that department, and only that** (amendment I, H-1): the ERP never grants a
person a level of their own, so a leaver moved out of the department has no
second source of access left behind. **Nobody is ever deleted from the portal**
(the owner's fork of 17.10.2026, «только снимать доступ»): an archived person
keeps their record and face, so a restore is one call.

**When it runs.** Twice over, on purpose (design §3):

  * the hook -- `wake(background_tasks)` after every HR commit that can change
    the answer (create, card save, archive, restore, the three photo routes).
    The router queues `wake_now`, which opens its own session (the request's
    is gone by then), and never raises into anything: a failure is the row's
    state, the card and the log, not a 500 on a save that succeeded.
  * the job «Hik-Connect: звірка» every ten minutes under `job_guard` -- the net
    under the hooks: the failed trial, the 00:05 release, stealth, the portal's
    own drift, and every writer the hooks do not see. It re-raises a database
    error (invariant 22); a portal failure is a report, not a crash.

Single-flight behind Redis `hik:lock` -- the dry run included, since a preview
over rows another run is rewriting is noise. The lock is refreshed after every
commit, and only while this run still owns it (compare-and-expire); a run that
finds it gone stops. A wake that finds the lock taken leaves `hik:again`, and
the run holding the lock goes round once more when it finishes -- otherwise a
trainee saved during a run would wait for the next ten minutes.

**The walk** (design §3, amendments A, D, H and I):

  0. the reads -- the person list, then the departments with the level each
     carries. The configured department's level is the gate before anybody is
     added: none, and the run adds nobody and says why (`NO_LEVEL_LINE`, the
     department named). A list that lost more than
     max(5, 10 %) of the people known to be in the portal is a fault (M-3):
     nobody is marked `absent` and nobody is added from it.
  1. the linking pass -- every portal person is matched to a row by the
     platform's own id first, then by the code (amendment B), and a write
     whose answer was lost by the name it sent (M-2). A row the portal no
     longer has goes `absent` (one journal line; a desired worker is added
     again on the walk, under a new id -- amendment C); a code the ERP made
     (`hik_codes.HIK_CODE_PATTERN`) whose digits name an existing worker
     without a row is **adopted** -- the Excel bridge of 17.10.2026 imported the
     staff with the sync's own codes, and a second `add_person` would be a
     duplicate; any other unknown person becomes a `foreign` row for the card's
     «Невідомі в Hik».
  2. the re-check -- every `revoked` row against the list: a leaver the portal
     shows back in a level-bearing department with an open period goes back to
     `pending` and loses the door again in the same run (H-2).
  3. the revoke walk, before anything is added -- every row whose worker is not
     desired and still has the door: access removed by the effective period,
     else by a move to «Архів» (amendment D), the person and the face left in
     place. Until the read side says whether a person carries a period at all
     the row waits `pending` with «спосіб визначить проба»; with neither way
     available it fails with a sentence the owner can act on. Never held back
     by the retry ladder.
  4. the desired walk -- every desired worker: added if the portal lacks them,
     renamed if the portal's name differs from `hik_codes.split_name` (surname
     and given name, the patronymic dropped -- amendment E), given back the
     door if `revoked` by undoing the way it was taken, sent a face by the face
     rule (amendment F).

Every portal write commits its own row state and journal pair (`AdminActionLog`
+ the person's `worker_journal` line) before the next one is sent (M-1), so a
later refusal or a crash keeps what the portal already did, and a re-run does
the rest, never twice.

**Failures** decide the next step by type (`services/hik_types.py`): a refusal
fails that person and climbs the backoff ladder; an outage stops the walk; a
refused key stops it, turns the card red and tells management once a day; an
operation still `HikContractPending` stops it with the card saying so; a write
whose answer was lost (`HikUncertain`) fails that person with
`UNCERTAIN_WRITE` and is never resent blind: the next list decides.

`preview` is the same walk over a `PreviewGateway` inside a savepoint that is
rolled back: the portal is read, nothing is written anywhere, and the result is
the list «Що буде зроблено» the owner reads before the switch goes on.
"""

import json
import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Any, Protocol

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from core import hik_codes
from core.errors import NotFoundError, ValidationError
from core.logger import logger
from core.observability import report as report_exception
from core.plural import plural
from core.quarantine import QuarantineRefusalError, is_quarantined
from core.redis_client import redis_client, redis_get_str
from core.timeutils import now_kyiv, today_kyiv
from database.config import AsyncSessionLocal
from database.models import AdminActionLog, HikPerson, Worker
from services import hik_api, hik_settings, photo_service, worker_journal
from services.door_ingest import relink_door_events
from services.employment_dates import hik_desired, on_the_staff
from services.hik_gateway import (
    HikAuthError,
    HikCatalogItem,
    HikContractPending,
    HikGateway,
    HikOutage,
    HikRef,
    HikRefused,
    HikUncertain,
    HttpHikGateway,
    PortalDepartment,
    PortalPerson,
)
from services.hik_types import UNCERTAIN_WRITE
from services.telegram_service import escape_html, management_chat_ids, notify_chats

# ---- the states of a row (`core/hik_codes.STATUSES`) -----------------------
PENDING = "pending"
ACTIVE = "active"
REVOKED = "revoked"
FAILED = "failed"
FOREIGN = "foreign"
IGNORED = "ignored"
ABSENT = "absent"

# ---- the states of a run, as the card reads them ---------------------------
OK = "ok"
DISABLED = "disabled"
NO_LEVEL = "no_level"
NO_KEYS = "no_keys"
QUARANTINE = "quarantine"
CONTRACT_PENDING = "contract_pending"
AUTH_ERROR = "auth_error"
OUTAGE = "outage"
REFUSED = "refused"
BUSY = "busy"

# Who the journal names for what the sync did on its own. A person's own act --
# a link, an ignore, the settings -- is journaled under that person instead.
ACTOR = "Hik-Connect"
JOURNAL_ACTION = hik_settings.JOURNAL_ACTION

LOCK_KEY = "hik:lock"
# Five minutes, refreshed after every person: the first run adds ≈ 100 people
# at three requests a second, two or three requests each.
LOCK_TTL_SECONDS = 300
AGAIN_KEY = "hik:again"
REPORT_KEY = "hik:last_report"
ALERT_AUTH_KEY = "hik:alert:auth:{day}"
ALERT_FAILED_KEY = "hik:alert:failed:{day}"
# Two days, so the key outlives the day it dedupes whatever the clock does.
ALERT_TTL_SECONDS = 2 * 24 * 3600

# The notification kind both alerts travel as (`core/notification_kinds.py`).
NOTIFY_KIND = "hik_sync"

# A refused person waits this long before the next attempt, by how many times
# in a row they were refused; the last step repeats.
BACKOFF = (
    timedelta(minutes=10),
    timedelta(minutes=30),
    timedelta(hours=2),
    timedelta(hours=6),
    timedelta(hours=24),
)

# A wake that found the lock taken gets one more pass, not a loop.
MAX_PASSES = 2

MESSAGES = {
    DISABLED: "Синхронізацію вимкнено",
    NO_KEYS: "Ключ API не задано",
    QUARANTINE: "Резервний сервер (QUARANTINE=1): до Hik-Connect нічого не надсилається",
    AUTH_ERROR: "Ключ недійсний або відкликаний",
    BUSY: "Звірка вже виконується",
}
# The gate before any add (amendment I, H-1): the level is the department's.
NO_LEVEL_LINE = "підрозділ «{name}» не має рівня доступу - призначте його в порталі"
# Until «ХК-2b» fills `upload_face` (amendment F): no attempt, no failure.
FACES_AT_TERMINAL = "обличчя: завантажено мостом / реєструється на терміналі"
FACE_NO_PHOTO = "обличчя: немає фото на сайті"
FACE_KEPT = "обличчя в порталі залишено (фото на сайті видалено)"
NO_WAY = "немає способу зняти доступ: потрібен підрозділ «Архів» або термін дії особи"
REOPENED = "Hik-Connect: доступ знову відкрито порталом - знімаю ({name})"
PARTIAL_LIST = "портал повернув неповний список: {missing} з {known} відомих відсутні - пропускаю"
LOCK_LOST = "Звірку зупинено: блокування перейшло до іншого запуску"

# The two ways a door is taken away, in the order tried; the restore undoes
# the one recorded. Their values are literals of `ck_hik_persons_revoked_via`.
# That CHECK also still allows 'level' -- the per-person unassign the first
# build counted as a way. Amendment I took it out (under a department's level it
# takes nothing away), the value is never written any more, and the literal
# stays only because changing a CHECK is a migration this fix does not need.
VIA_VALIDITY = "validity"
VIA_ARCHIVE = "department"
WAY_UNKNOWN = "спосіб визначить проба"
# The dry run's ops for a revoke this run will not perform: the way is not yet
# known, there is none, or the portal refused it. The card groups each apart
# from «Зняти доступ», which lists only doors this run would shut.
OP_REVOKE_WAITING = "revoke_waiting"
OP_REVOKE_NO_WAY = "revoke_no_way"
OP_REVOKE_REFUSED = "revoke_refused"

# A list is a fault, not a portal that lost people, when more than this many of
# the persons known to be there are missing from it (amendment I, M-3): at least
# five, or a tenth of the known rows, whichever is larger.
PARTIAL_MIN_MISSING = 5
PARTIAL_SHARE = 0.10

# The lock is extended and released only by the run that holds it.
_REFRESH_LOCK = (
    "if redis.call('get', KEYS[1]) == ARGV[1] then "
    "return redis.call('expire', KEYS[1], ARGV[2]) else return 0 end"
)
_RELEASE_LOCK = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end"

# How many causes the daily line names before «та ще N».
ALERT_CAUSES = 3


# ===========================================================================
# The report
# ===========================================================================


@dataclass
class SyncReport:
    """What one run did -- the card's «Остання звірка», kept in Redis `hik:last_report`."""

    state: str
    message: str = ""
    started_at: str | None = None
    finished_at: str | None = None
    added: int = 0
    adopted: int = 0
    renamed: int = 0
    granted: int = 0
    revoked: int = 0
    faces: int = 0
    failed: int = 0
    foreign: int = 0
    absent: int = 0
    # The portal cannot take a face over the API (yet, or ever): the card says
    # «обличчя: реєструється на терміналі», the portal's «From Device» path.
    faces_pending: bool = False
    # The operation that stopped a `contract_pending` run, by its `hik_api` name.
    pending_operation: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


_COUNT_WORDS = (
    ("added", "додано"),
    ("adopted", "прийнято з порталу"),
    ("renamed", "перейменовано"),
    # A door given back after it was taken: the journal's own word.
    ("granted", "доступ повернуто"),
    ("revoked", "доступ знято"),
    ("faces", "облич надіслано"),
    ("failed", "помилок"),
    ("foreign", "нових невідомих"),
    ("absent", "зникли з порталу"),
)


def summary(report: SyncReport) -> str:
    """The counts as the card prints them: «додано 2, доступ знято 1»."""
    parts = [
        f"{word} {getattr(report, name)}" for name, word in _COUNT_WORDS if getattr(report, name)
    ]
    text = ", ".join(parts) if parts else "змін немає"
    if report.faces_pending:
        text = f"{text}; {FACES_AT_TERMINAL}"
    return text


async def last_report() -> dict[str, Any] | None:
    """The last run's report for the card, or None before the first one."""
    raw = await redis_get_str(REPORT_KEY)
    if not raw:
        return None
    try:
        stored = json.loads(raw)
    except ValueError:
        return None
    return stored if isinstance(stored, dict) else None


# ===========================================================================
# The dry run's gateway
# ===========================================================================


def _ref_label(ref: HikRef) -> str:
    return ref.code or ref.person_id or "-"


class PreviewGateway:
    """The portal read for real and written to not at all («Що буде зроблено»).

    Reads go to the gateway it wraps; every write is appended to `calls` and
    answers as a success would. The walk over it is the real walk, so the list
    the owner reads is the list the switch will do -- not a second
    implementation of the rules that could drift from the first.
    """

    def __init__(self, inner: HikGateway) -> None:
        self._inner = inner
        self.calls: list[tuple[str, str]] = []

    async def list_departments(self) -> list[PortalDepartment]:
        return await self._inner.list_departments()

    async def list_access_levels(self) -> list[HikCatalogItem]:
        return await self._inner.list_access_levels()

    async def list_persons(self) -> list[PortalPerson]:
        return await self._inner.list_persons()

    async def add_person(
        self,
        code: str,
        first_name: str,
        last_name: str,
        full_name: str,
        department_id: str | None,
    ) -> HikRef:
        self.calls.append(("add_person", code))
        return HikRef(code, None)

    async def rename_person(
        self, ref: HikRef, first_name: str, last_name: str, full_name: str
    ) -> None:
        self.calls.append(("rename_person", _ref_label(ref)))

    async def grant_access(self, ref: HikRef, level_id: str) -> None:
        self.calls.append(("grant_access", _ref_label(ref)))

    async def set_validity(self, ref: HikRef, ends_on: date | None) -> bool:
        self.calls.append(("set_validity", _ref_label(ref)))
        return True

    async def move_person(self, ref: HikRef, department_id: str | None) -> None:
        self.calls.append(("move_person", _ref_label(ref)))

    async def revoke_access(self, ref: HikRef) -> None:
        self.calls.append(("revoke_access", _ref_label(ref)))

    async def upload_face(self, ref: HikRef, jpeg: bytes) -> None:
        self.calls.append(("upload_face", _ref_label(ref)))

    async def face_state(self, ref: HikRef) -> bool | None:
        return await self._inner.face_state(ref)


@dataclass(frozen=True)
class PreviewAct:
    """One line of «Що буде зроблено»: what, to whom, and the line itself."""

    op: str
    code: str
    worker_id: int | None
    line: str


@dataclass
class PreviewResult:
    report: SyncReport
    acts: list[PreviewAct]

    def as_dict(self) -> dict[str, Any]:
        return {"report": self.report.as_dict(), "acts": [asdict(act) for act in self.acts]}


# ===========================================================================
# One run's working state
# ===========================================================================


@dataclass(frozen=True)
class _Settings:
    """The settings row copied out of the ORM: a rollback expires the row, and an
    expired attribute read outside the greenlet is a crash. Exactly
    `hik_settings.FIELDS` -- one list of the row's choices."""

    enabled: bool = False
    department_id: str | None = None
    department_name: str | None = None
    access_level_id: str | None = None
    access_level_name: str | None = None
    archive_department_id: str | None = None
    archive_department_name: str | None = None


class _LockLostError(Exception):
    """The run's lock expired and another run holds it now: stop walking."""


@dataclass(frozen=True)
class _Person:
    """A worker as the walk needs them -- plain data, for the same reason."""

    id: int
    full_name: str
    desired: bool
    archived: bool
    not_started: bool
    staff: bool


@dataclass
class _Run:
    db: AsyncSession
    gateway: HikGateway
    settings: _Settings
    report: SyncReport
    dry_run: bool
    now: datetime
    people: dict[int, _Person] = field(default_factory=dict)
    portal: list[PortalPerson] = field(default_factory=list)
    # Which portal person each row is, by row id (the linking pass).
    matched: dict[int, PortalPerson] = field(default_factory=dict)
    row_by_code: dict[str, int] = field(default_factory=dict)
    row_by_person_id: dict[str, int] = field(default_factory=dict)
    row_by_worker: dict[int, int] = field(default_factory=dict)
    photo_versions: dict[int, int] = field(default_factory=dict)
    lock_token: str | None = None
    faces_unsupported: bool = False
    acts: list[PreviewAct] = field(default_factory=list)
    # The departments by id, each with the level it carries (the reads).
    departments: dict[str, PortalDepartment] = field(default_factory=dict)
    department_name: str = "-"
    # The list lost too many known people to be acted on (M-3).
    partial_list: bool = False
    # Doors owed but not taken: the read side cannot yet say how (H-2).
    revoke_waiting: int = 0

    async def commit(self) -> None:
        # The dry run writes into a savepoint `preview` rolls back; a flush
        # keeps the walk's own reads consistent with what it «did».
        if self.dry_run:
            await self.db.flush()
        else:
            await self.db.commit()
        if self.lock_token is not None and not await _refresh_lock(self.lock_token):
            raise _LockLostError()

    async def rollback(self) -> None:
        if not self.dry_run:
            await self.db.rollback()

    @property
    def level_name(self) -> str:
        return self.settings.access_level_name or self.settings.access_level_id or "-"

    async def row(self, row_id: int) -> HikPerson:
        # From the identity map when fresh; one SELECT after a rollback expired it.
        row = await self.db.get(HikPerson, row_id)
        assert row is not None  # noqa: S101 — the walk created or read it this run
        return row

    def note(self, op: str, code: str, worker_id: int | None, line: str) -> None:
        self.acts.append(PreviewAct(op=op, code=code, worker_id=worker_id, line=line))


def _journal(run: _Run, worker_id: int | None, sentence: str) -> None:
    """The pair every act writes: the management journal and the person's own."""
    run.db.add(
        AdminActionLog(
            admin_name=ACTOR,
            action_type=JOURNAL_ACTION,
            description=sentence,
            subject_worker_id=worker_id,
        )
    )
    if worker_id is not None:
        worker_journal.record(
            run.db, worker_id=worker_id, actor_name=ACTOR, action_type="other", details=sentence
        )


def _label(row: HikPerson) -> str:
    """How a sentence names a portal person: the code, else the platform's id."""
    return row.hik_code or row.hik_person_id or "-"


def _portal_name(person: PortalPerson) -> str:
    """The portal's name as one: the two fields, or the one it stores."""
    return hik_codes.joined(person.last_name, person.first_name) or " ".join(
        person.full_name.split()
    )


def _renamed(person: PortalPerson, surname: str, given: str) -> bool:
    """Whether the portal's name differs from the ERP's two words.

    The pair only (amendment E), compared in whichever form the portal stores
    it: two fields as two, one field as «Прізвище Ім'я».
    """
    last, first = person.last_name.strip(), person.first_name.strip()
    if last or first:
        return (last, first) != (surname, given)
    return " ".join(person.full_name.split()) != hik_codes.joined(surname, given)


def _way_words(run: "_Run", way: str) -> str:
    """The way a door was taken away, as the journal names it (amendment D)."""
    if way == VIA_VALIDITY:
        return "термін дії"
    return f"переміщено в «{run.settings.archive_department_name or 'Архів'}»"


def _way_known(portal_person: PortalPerson) -> bool:
    """Whether the read side has said if this person carries an effective period.

    A runtime fact of each person read («ХК-2a»): the list either carried the
    period fields or did not. A list that cannot say leaves `has_validity` None,
    and the row waits `pending` rather than being recorded `revoked` on a guess
    (amendment I, H-2).
    """
    return portal_person.has_validity is not None


def _door_open(
    run: "_Run", portal_person: PortalPerson, today: date, *, taken_by_period: bool = False
) -> bool:
    """Whether the list shows this person able to walk in: in a department that
    carries a level, with no period that has ended (amendment I, H-2).

    For a door the ERP took by the period, an end on today's Kyiv date counts as
    closed (`validity_taken`): the ERP wrote yesterday, and a UTC end shows as
    today in Kyiv -- read as open, it would reopen and revoke every run.
    """
    department = (
        run.departments.get(portal_person.department_id) if portal_person.department_id else None
    )
    if department is None or not department.carries_level:
        return False
    if taken_by_period:
        return not portal_person.validity_taken(today)
    return not portal_person.validity_closed(today)


def _uncertain_add(row: HikPerson) -> bool:
    """A worker's row whose add left and never answered: the portal may hold them
    or not, and only the next list can say (amendment I, M-2)."""
    return (
        row.worker_id is not None
        and row.last_error == UNCERTAIN_WRITE
        and row.hik_person_id is None
        and row.last_synced_at is None
    )


def _known_in_portal(row: HikPerson) -> bool:
    """A row the portal is known to hold: written there or read from there, not
    since lost, and not an add whose answer never came."""
    return (
        row.synced_name is not None
        and row.status not in (ABSENT, IGNORED)
        and not (_uncertain_add(row))
    )


def face_line(face_version: int | None, photo_version: int | None) -> str | None:
    """The card's word on a person's face when there is one to say (amendment F).

    No photo on the site: either nothing was ever sent, or the portal keeps the
    face of a photo HR has since removed -- it is never taken from the door.
    """
    if photo_version is not None:
        return None
    return FACE_KEPT if face_version is not None else FACE_NO_PHOTO


def _face_baseline(face: bool | None, version: int | None) -> int | None:
    """`face_version` for a person the ERP did not upload a face to (adopted, linked).

    Amendment A: a face the portal reports is taken as the current photo (the
    bridge uploaded the ERP's own); none reported means nothing was sent; a
    portal that cannot say gets the premise -- the current version -- so the
    face rule fires only on a later photo, and a face enrolled at the terminal
    is never overwritten by an unchanged ERP photo.
    """
    if version is None or face is False:
        return None
    return version


def _waiting(row: HikPerson, now: datetime) -> bool:
    """A refused person whose next attempt is still ahead."""
    return row.status == FAILED and row.next_attempt_at is not None and row.next_attempt_at > now


def _mark_failed(row: HikPerson, message: str, now: datetime) -> None:
    row.attempts = (row.attempts or 0) + 1
    step = BACKOFF[min(row.attempts, len(BACKOFF)) - 1]
    row.status = FAILED
    row.last_error = message[:300]
    row.next_attempt_at = now + step
    row.updated_at = now


def _mark_settled(row: HikPerson, status: str, now: datetime) -> None:
    row.status = status
    row.attempts = 0
    row.next_attempt_at = None
    row.last_error = None
    row.last_synced_at = now
    row.updated_at = now


def _why_not(person: _Person) -> str:
    """The reason the revoke sentence names, in the order HR would say it."""
    if person.archived:
        return "архів"
    if person.not_started:
        return "ще не вийшов"
    if not person.staff:
        return "не в штаті"
    return "поза списком проходу"


# ===========================================================================
# Loading
# ===========================================================================


async def _load_people(run: _Run) -> None:
    today = today_kyiv()
    rows = (
        await run.db.execute(
            select(
                Worker.id,
                Worker.full_name,
                hik_desired().label("desired"),
                Worker.archived_at.isnot(None).label("archived"),
                (Worker.starts_on.isnot(None) & (Worker.starts_on > today)).label("not_started"),
                on_the_staff().label("staff"),
            ).order_by(Worker.id)
        )
    ).all()
    run.people = {
        r.id: _Person(
            id=r.id,
            full_name=" ".join((r.full_name or "").split()),
            desired=bool(r.desired),
            archived=bool(r.archived),
            not_started=bool(r.not_started),
            staff=bool(r.staff),
        )
        for r in rows
    }
    desired_ids = [p.id for p in run.people.values() if p.desired]
    run.photo_versions = await photo_service.photo_versions(run.db, desired_ids)


async def _load_rows(run: _Run) -> list[int]:
    rows = (await run.db.execute(select(HikPerson).order_by(HikPerson.id))).scalars().all()
    for row in rows:
        if row.hik_code is not None:
            run.row_by_code[row.hik_code] = row.id
        if row.hik_person_id is not None:
            run.row_by_person_id[row.hik_person_id] = row.id
        if row.worker_id is not None:
            run.row_by_worker[row.worker_id] = row.id
    return [row.id for row in rows]


async def _claim(
    run: _Run, row: HikPerson, attr: str, index: dict[str, int], value: str | None
) -> None:
    """Give `row` this portal code or platform id, taking it from a stale row that held it.

    Both columns are UNIQUE and checked per statement, so the stale holder lets
    go in a flush of its own before the new holder takes the value. The portal
    is the authority here: it says which person carries which id now.
    """
    current = getattr(row, attr)
    if current == value:
        return
    if value is not None:
        holder_id = index.get(value)
        if holder_id is not None and holder_id != row.id:
            holder = await run.row(holder_id)
            setattr(holder, attr, None)
            holder.updated_at = run.now
            await run.db.flush()
    if current is not None and index.get(current) == row.id:
        del index[current]
    setattr(row, attr, value)
    if value is not None:
        index[value] = row.id


# ===========================================================================
# 1. The linking pass
# ===========================================================================


def _match(run: _Run, rows: list[HikPerson]) -> set[int]:
    """Which portal person each row is, by identity first (amendment B).

    The platform's own id, then the code; a portal person is taken by one row
    at most. Answers the portal persons left over, by `id()`.
    """
    by_id = {p.person_id: p for p in run.portal if p.person_id}
    by_code = {p.code: p for p in run.portal if p.code}
    taken: set[int] = set()
    for row in rows:
        if row.hik_person_id is not None and row.hik_person_id in by_id:
            person = by_id[row.hik_person_id]
            run.matched[row.id] = person
            taken.add(id(person))
    for row in rows:
        if row.id in run.matched or row.hik_code is None:
            continue
        by_its_code = by_code.get(row.hik_code)
        if by_its_code is not None and id(by_its_code) not in taken:
            run.matched[row.id] = by_its_code
            taken.add(id(by_its_code))
    return {id(p) for p in run.portal} - taken


def _partial(run: _Run, rows: list[HikPerson]) -> tuple[int, int] | None:
    """(missing, known) when this list lost too many known people to be believed.

    A lost page, a pagination fault, a portal answering half: taken at its
    word it would mark those people `absent` and the desired walk would add
    them again -- duplicates and seats of the 100-person cap (amendment I, M-3).
    At or under the threshold the portal may really have lost a few, and the
    usual `absent` → re-add path runs.
    """
    known = [row for row in rows if _known_in_portal(row)]
    missing = sum(1 for row in known if row.id not in run.matched)
    if missing > max(PARTIAL_MIN_MISSING, PARTIAL_SHARE * len(known)):
        return missing, len(known)
    return None


async def _settle_uncertain_adds(run: _Run, rows: list[HikPerson], unclaimed: set[int]) -> None:
    """An add whose answer was lost, decided by this list (amendment I, M-2).

    Found by its code, `_match` already took it. Else by the name it sent,
    when exactly one stranger carries it -- a platform that keeps its own codes
    answers the add with an id the ERP never saw. Either way the add happened,
    and the journal says so now. Not there at all: the add did not happen, and
    it goes again now. Both leave the ladder this run -- the list has decided.
    """
    for row in rows:
        if not _uncertain_add(row):
            continue
        if row.id not in run.matched:
            same_name = [
                p for p in run.portal if id(p) in unclaimed and _portal_name(p) == row.synced_name
            ]
            if len(same_name) == 1:
                run.matched[row.id] = same_name[0]
                unclaimed.discard(id(same_name[0]))
            elif run.partial_list:
                continue
            else:
                row.synced_name = None
        if row.id in run.matched:
            found = run.matched[row.id]
            label = found.code or found.person_id or _label(row)
            _journal(
                run,
                row.worker_id,
                f"Hik-Connect: додавання підтверджено списком порталу ({label})",
            )
        row.next_attempt_at = None
        row.updated_at = run.now
        await run.commit()


async def _link_pass(run: _Run, row_ids: list[int]) -> None:
    now = run.now
    rows = [await run.row(row_id) for row_id in row_ids]
    unclaimed = _match(run, rows)
    partial = _partial(run, rows)
    if partial is not None:
        missing, known = partial
        run.partial_list = True
        logger.warning("[HIK] Partial person list: %s of %s known persons missing", missing, known)
        run.report.message = PARTIAL_LIST.format(missing=missing, known=known)
    await _settle_uncertain_adds(run, rows, unclaimed)

    # Rows the portal no longer has -- unless the list itself is in doubt.
    for row_id in row_ids:
        if run.partial_list:
            break
        if row_id in run.matched:
            continue
        row = await run.row(row_id)
        if row.status in (ABSENT, IGNORED):
            continue
        # Never in the portal: a pending row whose add has not happened yet.
        if row.synced_name is None:
            continue
        person = run.people.get(row.worker_id) if row.worker_id is not None else None
        label = _label(row)
        row.status = ABSENT
        row.access_level_id = None
        row.face_seen = None
        row.face_version = None
        # The platform's id and the way the door was taken stay. A person one
        # list missed is matched by that id when they come back -- a leaver's
        # door is taken again rather than the person becoming a stranger, which
        # a row without a code would otherwise be. Deleted by hand in the
        # portal (amendment C), the re-add claims the new id.
        row.updated_at = now
        if person is not None:
            sentence = f"Hik-Connect: {person.full_name} ({label}) відсутній у порталі"
            _journal(run, person.id, sentence)
            run.note(
                "absent", label, person.id, f"! {person.full_name} ({label}) → відсутній у порталі"
            )
        run.report.absent += 1
        await run.commit()

    # Rows the portal has: what it says about them now.
    for row_id, portal_person in list(run.matched.items()):
        row = await run.row(row_id)
        changed = False
        if row.status == ABSENT and row.worker_id is None:
            # A stranger who came back is a stranger again.
            row.status = FOREIGN
            changed = True
        if portal_person.person_id and row.hik_person_id != portal_person.person_id:
            await _claim(run, row, "hik_person_id", run.row_by_person_id, portal_person.person_id)
            changed = True
        if portal_person.code and row.hik_code != portal_person.code:
            # The code the portal keeps: one the platform generated, or the
            # read-back of an add that answered none. A list without codes
            # leaves the row's own alone.
            await _claim(run, row, "hik_code", run.row_by_code, portal_person.code)
            changed = True
        if portal_person.face is not None and row.face_seen != portal_person.face:
            row.face_seen = portal_person.face
            changed = True
        if row.access_level_id != portal_person.access_level_id:
            # The level the read-back shows on the person, NULL when none --
            # observed, never one the ERP set (amendment I, H-1).
            row.access_level_id = portal_person.access_level_id
            changed = True
        if row.worker_id is None:
            name = _portal_name(portal_person)
            if row.synced_name != name:
                row.synced_name = name
                changed = True
        if changed:
            row.updated_at = now
            await run.commit()

    # Portal persons no row stands for.
    adopted = 0
    for portal_person in run.portal:
        if id(portal_person) not in unclaimed:
            continue
        code = portal_person.code
        if not code and not portal_person.person_id:
            logger.warning("[HIK] A portal person with neither a code nor an id: skipped")
            continue
        worker_id = hik_codes.worker_id_of(code) if code else None
        person = run.people.get(worker_id) if worker_id is not None else None
        adopt = person is not None and person.id not in run.row_by_worker
        new = HikPerson(
            worker_id=person.id if adopt and person is not None else None,
            hik_person_id=portal_person.person_id,
            status=ACTIVE if adopt else FOREIGN,
            synced_name=_portal_name(portal_person),
            face_seen=portal_person.face,
            access_level_id=portal_person.access_level_id,
            attempts=0,
            last_synced_at=now if adopt else None,
            created_at=now,
            updated_at=now,
        )
        if adopt and person is not None:
            new.face_version = _face_baseline(portal_person.face, run.photo_versions.get(person.id))
        run.db.add(new)
        await run.db.flush()
        if portal_person.person_id:
            run.row_by_person_id[portal_person.person_id] = new.id
        # A code a stale row still holds goes to the person the portal gives it to.
        await _claim(run, new, "hik_code", run.row_by_code, code)
        run.matched[new.id] = portal_person
        label = _label(new)
        if adopt and person is not None:
            # Amendment A: the ERP's own code, imported by hand -- adopted.
            worker_journal.record(
                run.db,
                worker_id=person.id,
                actor_name=ACTOR,
                action_type="other",
                details=f"Hik-Connect: обліковий запис у порталі прийнято ({label})",
            )
            run.row_by_worker[person.id] = new.id
            run.note(
                "adopt", label, person.id, f"= {person.full_name} ({label}) → прийняти з порталу"
            )
            adopted += 1
            run.report.adopted += 1
        else:
            run.note(
                "foreign",
                label,
                None,
                f"? {_portal_name(portal_person)} ({label}) → невідомий у порталі",
            )
            run.report.foreign += 1
        await run.commit()

    if adopted:
        # One line for the whole bridge, not a hundred (amendment A); each
        # person's own journal already says it.
        run.db.add(
            AdminActionLog(
                admin_name=ACTOR,
                action_type=JOURNAL_ACTION,
                description=(
                    f"Hik-Connect: прийнято з порталу {adopted} "
                    f"{plural(adopted, 'особу', 'особи', 'осіб')} (міст 17.10.2026)"
                ),
            )
        )
        await run.commit()


# ===========================================================================
# 3. The desired walk (runs after the revoke walk)
# ===========================================================================


async def _ensure_rows(run: _Run) -> None:
    """A `pending` row for every desired worker the table does not know yet.

    Committed before any portal write, so the row exists whatever happens to
    the add: a refusal then has somewhere to be written down.
    """
    created = False
    for person in run.people.values():
        if not person.desired or person.id in run.row_by_worker:
            continue
        code = hik_codes.code_for(person.id)
        existing_id = run.row_by_code.get(code)
        if existing_id is not None:
            # A row with this person's own code and no worker -- detached by a
            # re-link, or a stranger who turned out to be them. Theirs again.
            row = await run.row(existing_id)
            if row.worker_id is None:
                row.worker_id = person.id
                row.status = ACTIVE if row.id in run.matched else PENDING
                row.updated_at = run.now
                run.row_by_worker[person.id] = row.id
                created = True
            else:
                # Their own code is held by a row linked to somebody else: no
                # row for them this run, and the card cannot show why -- the log
                # at least can.
                logger.warning(
                    "[HIK] Worker %s gets no mirror row: code %s is held by worker %s",
                    person.id,
                    code,
                    row.worker_id,
                )
            continue
        new = HikPerson(
            worker_id=person.id,
            hik_code=code,
            status=PENDING,
            attempts=0,
            created_at=run.now,
            updated_at=run.now,
        )
        run.db.add(new)
        await run.db.flush()
        run.row_by_code[code] = new.id
        run.row_by_worker[person.id] = new.id
        created = True
    if created:
        await run.commit()


async def _face(run: _Run, person: _Person, row: HikPerson, ref: HikRef) -> bool:
    """The face rule (amendment F): the portal's face follows the ERP photo.

    Sent when the worker has a photo and the portal reports no face, or none
    was ever sent, or HR uploaded or re-cropped one since (a newer version). No
    photo on the site sends nothing and fails nothing -- a face the portal has
    stays, and `face_version` keeps its value, so the next photo goes out.
    """
    version = run.photo_versions.get(person.id)
    if version is None or run.faces_unsupported:
        return False
    wanted = row.face_seen is False or row.face_version is None or version > row.face_version
    if not wanted:
        return False
    try:
        jpeg = await photo_service.get_worker_photo(run.db, person.id, "full")
    except NotFoundError:
        # Deleted between the version read and now; the next run sees it gone.
        return False
    try:
        await run.gateway.upload_face(ref, jpeg)
    except HikContractPending:
        # No face over the API yet: the bridge uploaded them, the terminal
        # enrols the rest. Recorded, never a failure; the person's other acts
        # stand.
        run.faces_unsupported = True
        run.report.faces_pending = True
        return False
    row.face_version = version
    row.face_seen = True
    label = _label(row)
    sentence = f"Hik-Connect: обличчя надіслано - {person.full_name} (фото v{version})"
    _journal(run, person.id, sentence)
    run.note(
        "face",
        label,
        person.id,
        f"{person.full_name} ({label}) → надіслати обличчя (фото v{version})",
    )
    await run.commit()
    return True


async def _add(run: _Run, person: _Person, row: HikPerson, surname: str, given: str) -> HikRef:
    """The person added into the configured department -- and that is the grant.

    The department carries the level (amendment I, H-1), so no personal level
    follows. The row, the platform's id and the journal pair are committed
    together before anything else is sent (M-1). An add whose answer was lost
    records the name it sent, so the next list can find the person by it (M-2).
    """
    name = hik_codes.joined(surname, given)
    try:
        stored = await run.gateway.add_person(
            hik_codes.code_for(person.id), given, surname, name, run.settings.department_id
        )
    except HikUncertain:
        row.synced_name = name
        row.updated_at = run.now
        await run.commit()
        raise
    # What the portal stored: its own id, and the code it keeps -- the one sent,
    # one it generated, or none until a later list reads it back (amendment B).
    await _claim(run, row, "hik_code", run.row_by_code, stored.code)
    await _claim(run, row, "hik_person_id", run.row_by_person_id, stored.person_id)
    row.synced_name = name
    row.face_seen = False
    row.face_version = None
    row.access_level_id = None
    row.revoked_via = None
    row.updated_at = run.now
    label = _label(row)
    _journal(
        run,
        person.id,
        f"Hik-Connect: додано {person.full_name} ({label}), рівень «{run.level_name}»",
    )
    line = f"+ {person.full_name} ({label}) → додати, рівень «{run.level_name}»"
    if run.photo_versions.get(person.id) is None:
        line = f"{line}; {FACE_NO_PHOTO}"
    run.note("add", label, person.id, line)
    await run.commit()
    return HikRef(row.hik_code, row.hik_person_id)


async def _restore(run: _Run, ref: HikRef, row: HikPerson) -> None:
    """The door given back by undoing whichever way took it (amendment D).

    `level` -- the way amendment I retired -- and no way at all leave nothing to
    undo: the person never left the department that carries the level.
    """
    if row.revoked_via == VIA_VALIDITY:
        await run.gateway.set_validity(ref, None)
    elif row.revoked_via == VIA_ARCHIVE:
        await run.gateway.move_person(ref, run.settings.department_id)
    row.revoked_via = None


def _in_archive(run: _Run, portal_person: PortalPerson) -> bool:
    archive = run.settings.archive_department_id
    return archive is not None and portal_person.department_id == archive


async def _desired_acts(run: _Run, person: _Person, row_id: int) -> list[str]:
    """Everything one desired person is owed, in order. Raises on a refusal.

    Each act that reached the portal is committed with its journal line before
    the next is sent (amendment I, M-1): a refusal further down keeps it.
    """
    row = await run.row(row_id)
    surname, given = hik_codes.split_name(person.full_name)
    if not given:
        raise HikRefused("ERP", "у картці порожнє ім'я - нічого надсилати")
    portal_person = run.matched.get(row_id)
    acts: list[str] = []

    if portal_person is None:
        ref = await _add(run, person, row, surname, given)
        acts.append("added")
    else:
        ref = HikRef(row.hik_code, row.hik_person_id)
        label = _label(row)
        name = hik_codes.joined(surname, given)
        if _renamed(portal_person, surname, given):
            old = _portal_name(portal_person)
            await run.gateway.rename_person(ref, given, surname, name)
            row.synced_name = name
            sentence = f"Hik-Connect: ім'я оновлено {old} → {name} ({label})"
            _journal(run, person.id, sentence)
            run.note("rename", label, person.id, f"~ {old} → {name} ({label}) → перейменувати")
            await run.commit()
            acts.append("renamed")
        row.synced_name = name

        if row.status == REVOKED or row.revoked_via is not None or _in_archive(run, portal_person):
            # A door taken away and not yet given back -- a restore the portal
            # refused last time leaves the row `failed` with the way still on
            # it; a person somebody moved into «Архів» by hand is the same.
            if row.revoked_via is None and _in_archive(run, portal_person):
                row.revoked_via = VIA_ARCHIVE
            await _restore(run, ref, row)
            sentence = f"Hik-Connect: доступ повернуто - {person.full_name} ({label})"
            _journal(run, person.id, sentence)
            run.note(
                "restore", label, person.id, f"+ {person.full_name} ({label}) → повернути доступ"
            )
            await run.commit()
            acts.append("granted")

    if await _face(run, person, row, ref):
        acts.append("faces")
    return acts


async def _desired_walk(run: _Run) -> None:
    for person in run.people.values():
        if not person.desired:
            continue
        row_id = run.row_by_worker.get(person.id)
        if row_id is None:
            continue
        row = await run.row(row_id)
        if _waiting(row, run.now):
            continue
        before = (row.status, row.attempts, row.last_error)
        try:
            acts = await _desired_acts(run, person, row_id)
        except HikRefused as e:
            # The portal's sentence verbatim, a full portal's included
            # (amendment C): «Достигнуто максимальное количество людей».
            # That person climbs the ladder; the walk goes on to the next.
            # Whatever the portal already did for them was committed act by act.
            await run.rollback()
            row = await run.row(row_id)
            _mark_failed(row, e.message or str(e), run.now)
            run.report.failed += 1
            await run.commit()
            logger.warning("[HIK] %s: refused by the portal (%s)", _label(row), e.code)
            continue
        row = await run.row(row_id)
        if acts or before != (ACTIVE, 0, None) or run.db.is_modified(row):
            _mark_settled(row, ACTIVE, run.now)
            await run.commit()
        for act in acts:
            setattr(run.report, act, getattr(run.report, act) + 1)


# ===========================================================================
# 2. The re-check, 3. the revoke walk (both before the desired walk)
# ===========================================================================


async def _recheck_revoked(run: _Run) -> None:
    """Every `revoked` row against the list: is the door really still shut?

    A hand re-grant in the portal, a person moved back into the department, a
    period reopened, a person deleted and recreated and re-matched by code --
    the row says `revoked` and the door is open. Such a row goes back to
    `pending` for the revoke walk right after this, with one journal line
    (amendment I, H-2). A row taken by its period is judged only by a list
    that reports periods.
    """
    today = today_kyiv()
    for worker_id, row_id in list(run.row_by_worker.items()):
        person = run.people.get(worker_id)
        if person is None or person.desired:
            continue
        row = await run.row(row_id)
        if row.status != REVOKED:
            continue
        portal_person = run.matched.get(row_id)
        if portal_person is None:
            continue
        by_period = row.revoked_via == VIA_VALIDITY
        if by_period and portal_person.has_validity is None:
            continue
        if by_period and portal_person.validity_unreadable:
            # Neither open nor closed: the end is there but is not a day.
            logger.warning(
                "[HIK] %s: the period end is unreadable; the re-check skips it", _label(row)
            )
            continue
        if not _door_open(run, portal_person, today, taken_by_period=by_period):
            continue
        label = _label(row)
        row.status = PENDING
        row.revoked_via = None
        row.updated_at = run.now
        _journal(run, person.id, REOPENED.format(name=person.full_name))
        run.note(
            "reopened",
            label,
            person.id,
            f"! {person.full_name} ({label}) → доступ знову відкрито порталом, зняти",
        )
        await run.commit()


async def _take_away(run: _Run, ref: HikRef, portal_person: PortalPerson) -> str:
    """The door taken away by the first way the portal allows (amendments D, I).

    The level sits on the department, so the two ways are the ones that take a
    person out of it: the effective period ended yesterday, when the person
    carries one; else the move to the «Архів» department picked on the card.
    A way still `HikContractPending` is not «impossible» -- the run stops on it
    rather than failing anybody; with neither way available the person fails
    with a sentence the owner can act on.

    TODO(HK-2b): after either way, unassign a personal level the read-back
    shows on the person (`revoke_access`) -- the belt and braces of amendment
    I, H-1. An extra step, not a way: its refusal never fails the revoke.
    """
    pending: HikContractPending | None = None
    if portal_person.has_validity:
        try:
            if await run.gateway.set_validity(ref, today_kyiv() - timedelta(days=1)):
                return VIA_VALIDITY
        except HikContractPending as e:
            pending = e
    archive = run.settings.archive_department_id
    if archive:
        try:
            await run.gateway.move_person(ref, archive)
            return VIA_ARCHIVE
        except HikContractPending as e:
            pending = pending or e
    if pending is not None:
        raise pending
    raise HikRefused("ERP", NO_WAY)


async def _revoke_walk(run: _Run) -> None:
    for worker_id, row_id in list(run.row_by_worker.items()):
        person = run.people.get(worker_id)
        if person is None or person.desired:
            continue
        row = await run.row(row_id)
        # No ladder here: a refused add or rename must not keep a leaver's door
        # open for a day, so a revoke the portal refused is tried on every run.
        if row.status == REVOKED:
            continue
        portal_person = run.matched.get(row_id)
        if portal_person is None:
            if run.partial_list:
                # The list is in doubt: «not in the portal» proves nothing.
                continue
            # Not in the portal and not wanted there: nothing owed. A row that
            # was waiting for its add says so instead of «очікує».
            if row.status != ABSENT:
                row.status = ABSENT
                row.updated_at = run.now
                await run.commit()
            continue
        ref = HikRef(row.hik_code, row.hik_person_id)
        label = _label(row)
        reason = _why_not(person)
        if not _way_known(portal_person):
            # Nobody can yet say which way takes this door: `pending`, never a
            # guessed `revoked`, never a `failed` for a way not looked for.
            run.revoke_waiting += 1
            # A group of its own in «Що буде зроблено»: this run shuts nothing.
            run.note(
                OP_REVOKE_WAITING,
                label,
                person.id,
                f"− {person.full_name} ({label}) → зняти доступ ({reason}; {WAY_UNKNOWN})",
            )
            if (row.status, row.last_error) != (PENDING, WAY_UNKNOWN):
                row.status = PENDING
                row.last_error = WAY_UNKNOWN
                row.updated_at = run.now
                await run.commit()
            continue
        try:
            way = await _take_away(run, ref, portal_person)
        except HikRefused as e:
            # Said in «Що буде зроблено» too: without it a person with no way
            # to take the door (`NO_WAY`) never reaches the dry run.
            run.note(
                OP_REVOKE_NO_WAY if e.message == NO_WAY else OP_REVOKE_REFUSED,
                label,
                person.id,
                f"− {person.full_name} ({label}) → зняти доступ ({reason}; {e.message or e})",
            )
            await run.rollback()
            row = await run.row(row_id)
            _mark_failed(row, e.message or str(e), run.now)
            run.report.failed += 1
            await run.commit()
            logger.warning("[HIK] %s: refused by the portal (%s)", label, e.code)
            continue
        row = await run.row(row_id)
        row.revoked_via = way
        words = _way_words(run, way)
        sentence = f"Hik-Connect: доступ знято - {person.full_name} ({words}), {label}, {reason}"
        _journal(run, person.id, sentence)
        run.note(
            "revoke",
            label,
            person.id,
            f"− {person.full_name} ({label}) → зняти доступ ({reason}; {words})",
        )
        _mark_settled(row, REVOKED, run.now)
        run.report.revoked += 1
        await run.commit()


# ===========================================================================
# The run
# ===========================================================================


def _snapshot(row: Any) -> _Settings | None:
    if row is None:
        return None
    values = {name: getattr(row, name) for name in hik_settings.FIELDS}
    values["enabled"] = bool(values["enabled"])
    return _Settings(**values)


def _stamp(report: SyncReport, started: datetime) -> SyncReport:
    report.started_at = started.isoformat()
    report.finished_at = now_kyiv().isoformat()
    return report


async def _acquire_lock() -> str | None:
    token = uuid.uuid4().hex
    if await redis_client.set(LOCK_KEY, token, nx=True, ex=LOCK_TTL_SECONDS):
        return token
    return None


@asynccontextmanager
async def holding_the_lock() -> AsyncIterator[bool]:
    """The run's lock for a one-off reader (the probe): True while it holds it,
    False when a run does -- the reader then waits for the run, never walks
    beside it. Released only if it was taken, and only our own."""
    token = await _acquire_lock()
    try:
        yield token is not None
    finally:
        if token is not None:
            await _release_lock(token)


async def _refresh_lock(token: str) -> bool:
    """Extend the lock for another TTL -- only while this run still owns it.

    A run stalled past the TTL must not extend a newer run's lock and walk
    beside it; it learns here that it lost the lock and stops.
    """
    extended = await redis_client.eval(_REFRESH_LOCK, 1, LOCK_KEY, token, str(LOCK_TTL_SECONDS))
    return bool(extended)


async def _release_lock(token: str) -> None:
    # Only our own, in one step: a run that outlived its TTL must not free a
    # newer run's lock between a GET and a DEL.
    await redis_client.eval(_RELEASE_LOCK, 1, LOCK_KEY, token)


async def _alert_management(text: str) -> None:
    """One line to whoever runs the system (`hik_sync`, a mutable kind)."""
    chat_ids = await management_chat_ids(NOTIFY_KIND)
    await notify_chats(chat_ids, text)


async def _alert_once(key_template: str, day: date, text: str) -> None:
    if await redis_client.set(
        key_template.format(day=day.isoformat()), "1", nx=True, ex=ALERT_TTL_SECONDS
    ):
        await _alert_management(text)


async def _pushed_rows(run: _Run) -> int:
    """Rows the portal is known to hold: written there, and not since lost.

    The SQL twin of `_known_in_portal`: an add whose answer never came is not
    known to be there, so a portal that is empty but for it is believed.
    """
    return int(
        (
            await run.db.execute(
                select(func.count()).where(
                    HikPerson.synced_name.isnot(None),
                    HikPerson.status.not_in((ABSENT, IGNORED)),
                    or_(
                        HikPerson.worker_id.is_(None),
                        HikPerson.last_error.is_distinct_from(UNCERTAIN_WRITE),
                        HikPerson.hik_person_id.isnot(None),
                        HikPerson.last_synced_at.isnot(None),
                    ),
                )
            )
        ).scalar_one()
    )


async def _level_name(run: _Run, department: PortalDepartment) -> str | None:
    """The name of the level the department carries, for the card and the journal."""
    if department.access_level_name:
        return department.access_level_name
    if department.access_level_id == run.settings.access_level_id:
        return run.settings.access_level_name
    try:
        levels = await run.gateway.list_access_levels()
    except HikContractPending:
        return None
    return next((lvl.name for lvl in levels if lvl.id == department.access_level_id), None)


async def _read_departments(run: _Run) -> None:
    """The departments, and the level the configured one carries (amendment I, H-1).

    That level is the gate before anybody is added, and `hik_settings` keeps
    what the portal shows -- the card reads it from there. Observed, so no
    journal line: nobody chose it here.
    """
    departments = await run.gateway.list_departments()
    run.departments = {d.id: d for d in departments}
    wanted = run.settings.department_id
    department = run.departments.get(wanted) if wanted else None
    run.department_name = (
        department.name if department is not None else run.settings.department_name or "-"
    )
    level_id: str | None = None
    level_name: str | None = None
    if department is not None and department.carries_level:
        level_id = department.access_level_id
        level_name = await _level_name(run, department)
    if (level_id, level_name) == (run.settings.access_level_id, run.settings.access_level_name):
        return
    run.settings = replace(run.settings, access_level_id=level_id, access_level_name=level_name)
    stored = await hik_settings.load(run.db)
    if stored is not None:
        stored.access_level_id = level_id
        stored.access_level_name = level_name
        await run.commit()


async def _walk(run: _Run) -> None:
    await _load_people(run)
    row_ids = await _load_rows(run)
    run.portal = list(await run.gateway.list_persons())
    if not run.portal and await _pushed_rows(run) > 0:
        # An empty list where the ERP has put people is a broken answer, not
        # a portal emptied overnight: taken at its word it would mark the whole
        # staff absent and add them all again. Nothing is changed.
        raise HikOutage("портал повернув порожній список осіб")
    await _read_departments(run)
    await _link_pass(run, row_ids)
    await _recheck_revoked(run)
    # Doors are taken first: an outage or a pending operation while adding or
    # renaming must never leave a leaver's door open. A way of taking a door
    # that is still pending stops only the revocations -- the hires are still
    # added, and then the run reports the operation it is waiting for.
    pending: HikContractPending | None = None
    try:
        await _revoke_walk(run)
    except HikContractPending as e:
        pending = e
    if run.settings.access_level_id and not run.partial_list:
        await _ensure_rows(run)
        await _desired_walk(run)
    if pending is not None:
        raise pending


def _message(run: _Run) -> tuple[str, str]:
    """The run's state and the card's sentence, once the walk is through."""
    report = run.report
    text = summary(report)
    if run.revoke_waiting:
        text = (
            f"{text}; доступ не знято - {run.revoke_waiting} "
            f"{plural(run.revoke_waiting, 'особа', 'особи', 'осіб')}: {WAY_UNKNOWN}"
        )
    if run.partial_list:
        return OUTAGE, f"{report.message}; {text}"
    if not run.settings.access_level_id:
        return NO_LEVEL, f"{NO_LEVEL_LINE.format(name=run.department_name)}; {text}"
    return OK, text


async def _reconcile(
    db: AsyncSession, gateway: HikGateway | None, *, dry_run: bool
) -> tuple[SyncReport, list[PreviewAct]]:
    started = now_kyiv()
    settings = _snapshot(await hik_settings.load(db))
    # The dry run is read before the switch goes on -- that is its whole use.
    if not dry_run and (settings is None or not settings.enabled):
        return _stamp(SyncReport(state=DISABLED, message=MESSAGES[DISABLED]), started), []
    if settings is None:
        settings = _Settings()
    if gateway is None:
        return _stamp(SyncReport(state=NO_KEYS, message=MESSAGES[NO_KEYS]), started), []
    if is_quarantined():
        return _stamp(SyncReport(state=QUARANTINE, message=MESSAGES[QUARANTINE]), started), []

    # The dry run takes the lock too: a preview over rows another run is
    # rewriting would be noise, and its flushes could wait on that run's rows.
    token = await _acquire_lock()
    if token is None:
        return SyncReport(state=BUSY, message=MESSAGES[BUSY]), []

    run = _Run(
        db=db,
        gateway=gateway,
        settings=settings,
        report=SyncReport(state=OK),
        dry_run=dry_run,
        now=started,
        lock_token=token,
    )
    report = run.report
    try:
        await _walk(run)
        report.state, report.message = _message(run)
    except _LockLostError:
        await run.rollback()
        report.state = BUSY
        report.message = LOCK_LOST
        logger.warning("[HIK] The run lost its lock and stopped")
    except QuarantineRefusalError:
        await run.rollback()
        report.state = QUARANTINE
        report.message = MESSAGES[QUARANTINE]
    except HikContractPending as e:
        await run.rollback()
        report.state = CONTRACT_PENDING
        report.pending_operation = e.operation
        report.message = str(e)
    except HikAuthError as e:
        await run.rollback()
        report.state = AUTH_ERROR
        report.message = f"{MESSAGES[AUTH_ERROR]}: {e}" if str(e) else MESSAGES[AUTH_ERROR]
        logger.error("[HIK] The portal refused the key")
        if not dry_run:
            await _alert_once(
                ALERT_AUTH_KEY,
                today_kyiv(),
                "<b>Hik-Connect</b>: ключ API недійсний або відкликаний - "
                "синхронізація проходу зупинена. "
                f"{escape_html(str(e))}",
            )
    except HikOutage as e:
        await run.rollback()
        report.state = OUTAGE
        report.message = (
            f"Hik-Connect не відповідає ({e}); зроблене збережено, решта - наступною звіркою. "
            f"{summary(report)}"
        )
        logger.warning("[HIK] The portal is unreachable: %s", e)
    except HikRefused as e:
        # A refusal outside any one person -- a list itself.
        await run.rollback()
        report.state = REFUSED
        report.message = f"Hik-Connect відмовив: {e.message}"
        logger.error("[HIK] The portal refused a list read (%s)", e.code)
    finally:
        await _release_lock(token)

    _stamp(report, started)
    if not dry_run:
        await redis_client.set(REPORT_KEY, json.dumps(report.as_dict(), ensure_ascii=False))
    return report, run.acts


async def reconcile(db: AsyncSession, gateway: HikGateway | None) -> SyncReport:
    """One full pass: link, add, grant, rename, revoke. Idempotent and single-flight.

    A database error propagates -- the caller decides: the job re-raises to
    `job_guard`, the hook logs it. Every portal failure is a state of the report.
    """
    report, _ = await _reconcile(db, gateway, dry_run=False)
    await relink_door_events(db)
    return report


async def preview(db: AsyncSession, gateway: HikGateway | None) -> PreviewResult:
    """«Що буде зроблено»: the real walk over a `PreviewGateway`, rolled back.

    The portal is read; nothing is sent to it, and nothing the walk wrote to
    the database survives the savepoint. Works with the switch off -- the owner
    reads this list before turning it on.
    """
    shadow = PreviewGateway(gateway) if gateway is not None else None
    nested = await db.begin_nested()
    try:
        report, acts = await _reconcile(db, shadow, dry_run=True)
    finally:
        await nested.rollback()
    return PreviewResult(report=report, acts=acts)


# ===========================================================================
# The doors: the hook, the job, the factory
# ===========================================================================


def gateway_factory() -> HikGateway | None:
    """The real gateway from the environment, or None without both keys.

    Read at call time: tests set the variables around themselves, and the
    suite's autouse `no_outbound_hik` replaces this function outright.
    """
    app_key = os.getenv(hik_settings.APP_KEY_ENV, "").strip()
    secret_key = os.getenv(hik_settings.SECRET_KEY_ENV, "").strip()
    if not app_key or not secret_key:
        return None
    base = os.getenv(hik_settings.BASE_ENV, "").strip() or hik_api.DEFAULT_BASE
    return HttpHikGateway(app_key, secret_key, base)


async def _run_until_settled() -> SyncReport:
    report = SyncReport(state=BUSY, message=MESSAGES[BUSY])
    for _ in range(MAX_PASSES):
        async with AsyncSessionLocal() as db:
            report = await reconcile(db, gateway_factory())
        if report.state == BUSY:
            # Whoever holds the lock goes round once more for us.
            await redis_client.set(AGAIN_KEY, "1", ex=LOCK_TTL_SECONDS)
            return report
        if not await redis_client.getdel(AGAIN_KEY):
            return report
    return report


async def wake_now() -> None:
    """The hook's body: one settled run, and never an exception out of it."""
    try:
        await _run_until_settled()
    except Exception as e:
        logger.exception("[HIK] The run after a save ended in an error")
        report_exception(e, job="Hik-Connect: звірка після збереження")


class _TaskQueue(Protocol):
    """What `wake` needs of FastAPI's BackgroundTasks -- and no import of FastAPI."""

    def add_task(self, func: Any, *args: Any, **kwargs: Any) -> None: ...


def wake(background_tasks: _TaskQueue) -> None:
    """Queue one run after the response -- the routers call this after their commit."""
    background_tasks.add_task(wake_now)


async def run_scheduled() -> None:
    """The job «Hik-Connect: звірка»: a run, then the daily line about refused persons.

    A database error propagates to `job_guard` (invariant 22).
    """
    report = await _run_until_settled()
    if report.state not in (OK, NO_LEVEL):
        return
    async with AsyncSessionLocal() as db:
        await _alert_failed_rows(db)


async def _alert_failed_rows(db: AsyncSession) -> None:
    """One line a day while anybody is refused, grouped by the portal's sentence.

    A full portal refuses every new hire with one sentence (amendment C), so
    eleven refusals read as one cause ×11, not eleven lines: the commonest
    three causes, then how many people the rest cover.
    """
    count = func.count().label("n")
    causes = (
        await db.execute(
            select(HikPerson.last_error, count)
            .where(HikPerson.status == FAILED)
            .group_by(HikPerson.last_error)
            .order_by(count.desc(), HikPerson.last_error)
        )
    ).all()
    total = sum(int(n) for _, n in causes)
    if not total:
        return
    named = causes[:ALERT_CAUSES]
    parts = [f"«{escape_html(cause or 'без пояснення')}» ×{int(n)}" for cause, n in named]
    rest = total - sum(int(n) for _, n in named)
    if rest:
        parts.append(f"та ще {rest}")
    await _alert_once(
        ALERT_FAILED_KEY,
        today_kyiv(),
        f"<b>Hik-Connect</b>: {total} {plural(total, 'особу', 'особи', 'осіб')} "
        f"не синхронізовано - {'; '.join(parts)}",
    )


# ===========================================================================
# The card's acts on one row («ХК-3» routes them; no commit here)
# ===========================================================================


async def _row_or_404(db: AsyncSession, row_id: int) -> HikPerson:
    row = await db.get(HikPerson, row_id)
    if row is None:
        raise NotFoundError("Запис Hik-Connect не знайдено")
    return row


async def link(db: AsyncSession, row_id: int, worker_id: int, actor: Worker) -> HikPerson:
    """«Зв'язати з …»: a stranger in the portal is this worker. Their face stays.

    Refused when the worker already has a record the portal holds -- two portal
    persons for one worker is the duplicate the whole linking exists to avoid.
    A record of theirs the portal never held (an add that has not happened, or
    one the portal lost) lets go of the worker instead: it mirrors nothing.
    """
    row = await _row_or_404(db, row_id)
    if row.worker_id is not None or row.status not in (FOREIGN, IGNORED):
        raise ValidationError("Зв'язати можна лише невідомий у порталі запис")
    worker = await db.get(Worker, worker_id)
    if worker is None:
        raise NotFoundError("Працівника не знайдено")

    existing = (
        await db.execute(select(HikPerson).where(HikPerson.worker_id == worker_id))
    ).scalar_one_or_none()
    now = now_kyiv()
    if existing is not None:
        if existing.synced_name is not None and existing.status != ABSENT:
            raise ValidationError(f"{worker.full_name} уже є у порталі як {_label(existing)}")
        existing.worker_id = None
        existing.status = ABSENT
        existing.updated_at = now
        # Released before it is taken: `uq_hik_persons_worker` is checked per
        # statement, and the flush must not order the two UPDATEs the wrong way.
        await db.flush()

    versions = await photo_service.photo_versions(db, [worker_id])
    row.worker_id = worker_id
    # Not `active`: the link says who the portal person is, not that their door
    # is open in the configured department. The run the route wakes settles it.
    row.status = PENDING
    row.face_version = _face_baseline(row.face_seen, versions.get(worker_id))
    row.updated_at = now
    sentence = f"Hik-Connect: зв'язано {worker.full_name} ↔ {_label(row)}"
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type=JOURNAL_ACTION,
            description=sentence,
            subject_worker_id=worker_id,
        )
    )
    worker_journal.record(
        db, worker_id=worker_id, actor_name=actor.full_name, action_type="other", details=sentence
    )
    return row


async def ignore(db: AsyncSession, row_id: int, actor: Worker) -> HikPerson:
    """«Ігнорувати»: a portal person who is nobody's card (the installer, a guest)."""
    row = await _row_or_404(db, row_id)
    if row.status == IGNORED:
        return row
    if row.status != FOREIGN:
        raise ValidationError("Ігнорувати можна лише невідомий у порталі запис")
    row.status = IGNORED
    row.updated_at = now_kyiv()
    name = row.synced_name or "-"
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type=JOURNAL_ACTION,
            description=f"Hik-Connect: {_label(row)} ({name}) ігнорується",
        )
    )
    return row


async def retry(db: AsyncSession, row_id: int) -> HikPerson:
    """«Повторити»: the refused person goes into the next run, whatever the ladder said.

    The attempt count stays: a refusal after the retry climbs on from where it
    was, not from ten minutes.
    """
    row = await _row_or_404(db, row_id)
    if row.status != FAILED:
        raise ValidationError("Повторити можна лише запис з помилкою")
    row.next_attempt_at = None
    row.updated_at = now_kyiv()
    return row
