"""The «Оплата» tab's three buttons, and the «Звернення» tab's written asks.

A request is a worklist row for the office, never a transaction. Resolving one
moves no money and corrects no day — the payment happens in «Оплати», the
override in the dossier — the row records what was asked and what the office
answered, with both halves dated. That is the whole feature: «я ж просив» and
«вам відповіли» stop being two memories.

Since «ЗК-1» the same table carries three WRITTEN kinds (`pay`, `other`,
`bug`): free words up to 2 000 characters, up to five files
(`services/request_files.py`), each kind read by its own right (`KIND_RIGHT`) —
pay questions by the people who run pay, «інше» by the director and HR, bugs
by the programmer. A reader marks a row seen, may hand it to another part, and
closes it only with words.

Duplicates are the schema's problem, not this module's: one open payout or
raise ask per person, one open dispute per day (partial uniques on the table).
The second tap of an impatient thumb gets the named refusal from
CONSTRAINT_MESSAGES, and no select-then-insert race can open two rows
(invariant 8's reasoning, enforced by the index instead of ON CONFLICT
because a refusal here must be an answer, not a silent no-op). The written
kinds have no such index — two bugs are two rows — and are bounded by a daily
count instead (`WRITTEN_PER_DAY`).
"""

import asyncio
from datetime import date
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ConflictError, NotFoundError, TooSoonError, ValidationError
from core.logger import logger
from core.permissions import Permission
from core.role_registry import role_label
from core.schemas import post_label
from core.security import permissions_for
from core.stealth import StealthMask, mask_authors, stealth_mask
from core.timeutils import now_kyiv, start_of_day_kyiv, to_kyiv, today_kyiv
from database.models import AdminActionLog, Worker, WorkerRequest
from services import request_files, worker_journal
from services.notification_prefs import filter_chats
from services.role_service import permission_predicate, workers_with_permission
from services.spec_order import name_sort_key
from services.telegram_service import escape_html, notify_chats, with_panel_button

# What the buttons send. Importable so a test that invents a kind fails
# against the same tuple the CHECK enforces.
REQUEST_KINDS = ("payout", "raise", "dispute", "pay", "other", "bug")

# The written kinds of «Мій профіль › Звернення» — words required, files
# allowed, closed only with an answer in words (D1, D8).
WRITTEN_KINDS = request_files.WRITTEN_KINDS

# Who reads which kind (D4). The pay kinds stay with the right that opens
# «Оплати»; the two new rights each own one part.
KIND_RIGHT: dict[str, Permission] = {
    "payout": Permission.EXPORT_SALARY,
    "raise": Permission.EXPORT_SALARY,
    "dispute": Permission.EXPORT_SALARY,
    "pay": Permission.EXPORT_SALARY,
    "other": Permission.ANSWER_STAFF_REQUESTS,
    "bug": Permission.ANSWER_BUG_REPORTS,
}

# The cabinet shows a person their own recent asks; the office list is the
# open worklist plus a short tail of answered ones. Both bounded (invariant 20).
OWN_LIST_LIMIT = 50
OFFICE_LIST_LIMIT = 200

# The words of a written ask, and of the old three (the form's own ceiling).
WRITTEN_MESSAGE_MAX = 2000
SHORT_MESSAGE_MAX = 500

# A person may send this many written asks a day (D1). Counted in SQL from the
# rows themselves, so the bound survives a Redis flush and a restart.
WRITTEN_PER_DAY = 5
WRITTEN_DAY_LIMIT = "Сьогодні ви вже надіслали 5 звернень. Наступне можна надіслати завтра."

# The bug report's own description of where it was written (D10). Only these
# keys survive, each cut short: the client fills them, and a client is not
# trusted to keep a token or a name out.
CONTEXT_KEYS = ("version", "page", "browser", "screen", "online", "table")
CONTEXT_VALUE_MAX = 200

# The first words of a bug that reach the programmer's Telegram (D9).
BUG_PREVIEW_CHARS = 120

# Ukrainian names for the codes, for journal lines and Telegram — the UI has
# its own copy of this map, these are for text composed on the server.
KIND_LABELS = {
    "payout": "виплата",
    "raise": "підвищення ставки",
    "dispute": "оскарження дня",
    "pay": "питання про оплату",
    "other": "інше",
    "bug": "помилка в програмі",
}

# Where a handed-over row goes, as the office card names the destination.
HAND_LABELS = {
    "bug": "програмісту",
    "pay": "тим, хто веде оплату",
    "other": "керівництву",
}

# The written kinds' two ends (D8a), for the journal and the author's Telegram.
VERDICTS = {
    "bug": {"resolve": "виправлено", "decline": "не помилка"},
    "other": {"resolve": "погоджено", "decline": "відмовлено"},
    "pay": {"resolve": "виконано", "decline": "відхилено"},
}


def kinds_for(permissions: frozenset[Permission] | set[Permission]) -> tuple[str, ...]:
    """The kinds a reader holding these rights may see, in `REQUEST_KINDS` order."""
    return tuple(kind for kind in REQUEST_KINDS if KIND_RIGHT[kind] in permissions)


def post_of(worker: Worker) -> str:
    """The person's post as the office reads it: the job title, else the bundle."""
    return post_label(worker.specialization) or role_label(worker.system_role)


def _stamp(value: Any) -> str | None:
    return to_kyiv(value).isoformat() if value else None


def _row(req: WorkerRequest, files: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Everything a row holds, files included. The office reads it through `_office_view`."""
    return {
        "id": req.id,
        "worker_id": req.worker_id,
        "worker_name": req.worker_name,
        "worker_post": req.worker_post,
        "kind": req.kind,
        "work_date": req.work_date.isoformat() if req.work_date else None,
        "message": req.message,
        "status": req.status,
        "created_at": _stamp(req.created_at),
        "resolved_at": _stamp(req.resolved_at),
        "resolved_by_name": req.resolved_by_name,
        "resolution_comment": req.resolution_comment,
        "context": req.context,
        "seen_at": _stamp(req.seen_at),
        "seen_by_name": req.seen_by_name,
        "handed_at": _stamp(req.handed_at),
        "handed_by_name": req.handed_by_name,
        "handed_from": req.handed_from,
        "files": files or [],
    }


def _office_view(
    req: WorkerRequest,
    files: list[dict[str, Any]] | None,
    reader: Worker,
    mask: StealthMask,
) -> dict[str, Any]:
    """The one drawing of a row for a reader of the office: the list and every write answer it.

    «Ж-15c»: an ask about pay names a hidden asker to whoever may read what
    people are paid (`export_salary`); any other ask stays on the worklist,
    because dropping it would lose a worker's request, and names nobody. The
    kind and the right are both asked here, not once per list: a row handed to
    another part changes its kind and not its reader.
    """
    row: dict[str, Any] = mask_authors(_row(req, files), mask)
    about_pay = KIND_RIGHT[req.kind] is Permission.EXPORT_SALARY
    if about_pay and Permission.EXPORT_SALARY in permissions_for(reader):
        return row
    asker, name = mask.person(req.worker_id, req.worker_name)
    row.update(worker_id=asker, worker_name=name)
    if name == mask.word:
        row.update(worker_id=None, worker_post=None)
    return row


def _own_row(req: WorkerRequest, files: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """The author's view: when it was read, never by whom, and none of the
    office's bookkeeping (D8 — «Прочитано» is a state, the reader's name is
    the office's business)."""
    row = _row(req, files)
    for key in ("seen_by_name", "handed_at", "handed_by_name", "handed_from", "context"):
        row.pop(key)
    return row


def _clean_context(kind: str, context: dict[str, Any] | None) -> dict[str, Any] | None:
    """D10: a bug's own description of where it was written, whitelisted."""
    if kind != "bug" or not context:
        return None
    out: dict[str, Any] = {}
    for key in CONTEXT_KEYS:
        value = context.get(key)
        if value is None:
            continue
        if isinstance(value, bool):
            out[key] = value
        elif isinstance(value, (str, int, float)):
            text = str(value).strip()[:CONTEXT_VALUE_MAX]
            if text:
                out[key] = text
    return out or None


def _first_day_at_the_plant(worker: Worker) -> date | None:
    """The earliest day this person could possibly be disputing, or None.

    `employed_since` is the fact and `starts_on` is the plan — the plan is
    cleared the moment it arrives, so at most one of them is set and either
    one answers the question. Both are nullable and much of the roster is
    still NULL (the office fills them in from «До заповнення»), and a person
    whose first day nobody recorded must not be refused for it: no date means
    no bound.
    """
    return worker.employed_since or worker.starts_on


async def _written_today(db: AsyncSession, worker_id: int) -> int:
    return int(
        (
            await db.execute(
                select(func.count(WorkerRequest.id)).where(
                    WorkerRequest.worker_id == worker_id,
                    WorkerRequest.kind.in_(WRITTEN_KINDS),
                    WorkerRequest.created_at >= start_of_day_kyiv(today_kyiv()),
                )
            )
        ).scalar_one()
    )


async def create_request(
    db: AsyncSession,
    worker: Worker,
    *,
    kind: str,
    work_date: date | None,
    message: str | None,
    context: dict[str, Any] | None = None,
    photos: int = 0,
    videos: int = 0,
) -> dict[str, Any]:
    """One ask from the phone. Validates shape here, uniqueness in the schema.

    The dispute must say which day and in whose words — a bare «день не той»
    gives the office nothing to check. The day must exist already: disputing
    tomorrow is not a dispute, it is a prediction. And it must be a day this
    person was here for — see below.

    A written kind must say something, and is created with its words before
    any file: the text is never hostage to an upload (D6). `photos` and
    `videos` are what the form is about to send — only the programmer's
    Telegram line reads them («· 2 фото, 1 відео»), because that line leaves
    before the files arrive.
    """
    text = (message or "").strip()
    if kind in WRITTEN_KINDS:
        if work_date is not None:
            raise ValidationError("День вказується лише для оскарження")
        if not text:
            raise ValidationError("Напишіть текст - тоді звернення можна надіслати.")
        if len(text) > WRITTEN_MESSAGE_MAX:
            raise ValidationError(f"Текст звернення - до {WRITTEN_MESSAGE_MAX} символів.")
        if await _written_today(db, worker.id) >= WRITTEN_PER_DAY:
            raise TooSoonError(WRITTEN_DAY_LIMIT)
    elif len(text) > SHORT_MESSAGE_MAX:
        raise ValidationError(f"Текст запиту - до {SHORT_MESSAGE_MAX} символів.")
    elif kind == "dispute":
        if work_date is None:
            raise ValidationError("Оберіть день, який оскаржуєте")
        if work_date > today_kyiv():
            raise ValidationError("Не можна оскаржити день, який ще не настав")
        # The other end of the same rule, and the one that was missing: with a
        # future day refused and nothing underneath, one person could open a
        # dispute for every day since the calendar began — each of them a row
        # on the office worklist and a Telegram message to every EXPORT_SALARY
        # holder, because the partial unique is per (worker, day) and distinct
        # days never collide.
        #
        # The bound is the person's own first day, not a number of months: a
        # day before you worked here is not a day you can have been marked
        # wrong on. An attendance row is deliberately NOT required, because
        # «я був, а мене не відмітили» is the main reason this button exists.
        started = _first_day_at_the_plant(worker)
        if started is not None and work_date < started:
            raise ValidationError(
                f"Ви працюєте на заводі з {started:%d.%m.%Y} - "
                f"оскаржити можна лише цей день або пізніший. "
                f"Якщо дата початку роботи у вашій картці неправильна, "
                f"скажіть про це у відділі кадрів."
            )
        if not text:
            raise ValidationError("Опишіть своїми словами, що не так із цим днем")
    elif work_date is not None:
        raise ValidationError("День вказується лише для оскарження")

    req = WorkerRequest(
        worker_id=worker.id,
        worker_name=worker.full_name,
        worker_post=(post_of(worker) or None) if kind in WRITTEN_KINDS else None,
        kind=kind,
        work_date=work_date,
        message=text or None,
        context=_clean_context(kind, context),
    )
    db.add(req)
    if kind in WRITTEN_KINDS:
        # D12: the topic, never the words — the journal is read by more
        # people than the request is.
        worker_journal.record(
            db,
            worker_id=worker.id,
            actor_name=worker.full_name,
            action_type="payout" if kind == "pay" else "other",
            details=f"Надіслано звернення: {KIND_LABELS[kind]}",
        )
    # A duplicate raises IntegrityError out of this commit and the global
    # handler answers with the named Ukrainian refusal — nothing to catch here.
    await db.commit()
    await db.refresh(req)

    await _tell_the_office(db, req, photos=photos, videos=videos)
    return _own_row(req)


async def own_requests(
    db: AsyncSession, worker: Worker, *, without_bugs: bool = False
) -> list[dict[str, Any]]:
    """The cabinet's own list, newest first: every ask and what came of it.

    `without_bugs` is the view-as mode: a bug report is read by the programmer
    alone (`ANSWER_BUG_REPORTS`), and a director looking through a worker's
    screen would otherwise read that worker's bug reports as the worker.
    """
    query = select(WorkerRequest).where(WorkerRequest.worker_id == worker.id)
    if without_bugs:
        query = query.where(WorkerRequest.kind != "bug")
    rows = (
        (await db.execute(query.order_by(WorkerRequest.created_at.desc()).limit(OWN_LIST_LIMIT)))
        .scalars()
        .all()
    )
    files = await request_files.files_of(db, [r.id for r in rows])
    return [_own_row(r, files.get(r.id)) for r in rows]


async def readers_of(db: AsyncSession) -> dict[str, list[str]]:
    """D2a: for each written kind, the posts of the people who will read it.

    Read from who holds the kind's right at this moment — the rights are
    editable, and a person deciding whether to write about their pay is owed
    the true audience. Posts, never names: the label of the bundle that
    carries the right («Директор», «HR-Менеджер», «Програміст») — a director
    whose craft column still reads «Паяльщик» reads the panel as the director.
    Hidden people count (they read the panel all the same); archived people
    do not.
    """
    out: dict[str, list[str]] = {}
    for kind in WRITTEN_KINDS:
        roles = (
            (
                await db.execute(
                    select(Worker.system_role)
                    .where(
                        permission_predicate(KIND_RIGHT[kind]),
                        Worker.archived_at.is_(None),
                    )
                    .distinct()
                )
            )
            .scalars()
            .all()
        )
        seen: dict[str, str] = {}
        for role in roles:
            label = role_label(role)
            if label:
                seen.setdefault(label.casefold(), label)
        out[kind] = sorted(seen.values(), key=name_sort_key)
    return out


async def list_requests(
    db: AsyncSession, reader: Worker, kinds: tuple[str, ...] | None = None
) -> dict[str, Any]:
    """The office worklist (D11a): everything open, the OLDEST ask on top (the
    person who has waited longest is answered first), then a short tail of answered ones, newest answer first, so «а що з учорашнім?» is
    answerable from the same card.

    `kinds` is the reader's part, filtered here in SQL (D4) — the client never
    receives a row its rights do not cover. None means every kind.
    """
    if kinds is not None and not kinds:
        return {"open": [], "closed": []}

    def scoped(stmt: Any) -> Any:
        return stmt.where(WorkerRequest.kind.in_(kinds)) if kinds is not None else stmt

    open_rows = (
        (
            await db.execute(
                scoped(select(WorkerRequest).where(WorkerRequest.status == "open"))
                .order_by(WorkerRequest.created_at)
                .limit(OFFICE_LIST_LIMIT)
            )
        )
        .scalars()
        .all()
    )
    closed_rows = (
        (
            await db.execute(
                scoped(select(WorkerRequest).where(WorkerRequest.status != "open"))
                .order_by(WorkerRequest.resolved_at.desc())
                .limit(OFFICE_LIST_LIMIT)
            )
        )
        .scalars()
        .all()
    )
    files = await request_files.files_of(db, [r.id for r in (*open_rows, *closed_rows)])
    mask = await stealth_mask(db, reader)
    return {
        "open": [_office_view(r, files.get(r.id), reader, mask) for r in open_rows],
        "closed": [_office_view(r, files.get(r.id), reader, mask) for r in closed_rows],
    }


async def _office_row(db: AsyncSession, request_id: int, kinds: tuple[str, ...]) -> WorkerRequest:
    """The row, locked, if the reader's part covers it — else the same 404 as
    a row that does not exist (a bug report's existence is not the HR's
    business either)."""
    req = (
        await db.execute(
            select(WorkerRequest)
            .where(WorkerRequest.id == request_id, WorkerRequest.kind.in_(kinds))
            .with_for_update()
        )
    ).scalar_one_or_none()
    if req is None:
        raise NotFoundError("Запит не знайдено")
    return req


async def _with_files(db: AsyncSession, req: WorkerRequest, reader: Worker) -> dict[str, Any]:
    files = await request_files.files_of(db, [req.id])
    return _office_view(req, files.get(req.id), reader, await stealth_mask(db, reader))


async def mark_seen(
    db: AsyncSession, request_id: int, *, actor: Worker, kinds: tuple[str, ...]
) -> dict[str, Any]:
    """D8: the first reader to open a row stamps it «Прочитано». Idempotent —
    a second open changes nothing — except after a hand-over, when the new
    part's first open stamps it again (the row is new to them)."""
    req = await _office_row(db, request_id, kinds)
    fresh = req.seen_at is None or (req.handed_at is not None and req.seen_at < req.handed_at)
    if fresh and req.status == "open":
        req.seen_at = now_kyiv()
        req.seen_by_name = actor.full_name
        db.add(
            AdminActionLog(
                admin_name=actor.full_name,
                action_type="Звернення",
                description=(
                    f"Прочитано звернення ({KIND_LABELS.get(req.kind, req.kind)}) "
                    f"від {req.worker_name}"
                ),
                subject_worker_id=req.worker_id,
            )
        )
        await db.commit()
        await db.refresh(req)
    return await _with_files(db, req, actor)


async def hand_over(
    db: AsyncSession,
    request_id: int,
    *,
    to: str,
    actor: Worker,
    kinds: tuple[str, ...],
) -> dict[str, Any]:
    """D4: a reader moves a written row to another part — workers WILL file a
    pay question as a bug. The destination's readers are told as if it had
    just arrived; the journal keeps both parts and the reader's name."""
    if to not in WRITTEN_KINDS:
        raise ValidationError("Передати можна програмісту, тим, хто веде оплату, або керівництву")
    req = await _office_row(db, request_id, kinds)
    if req.kind not in WRITTEN_KINDS:
        raise ValidationError("Передати можна лише звернення з «Мого профілю»")
    if req.status != "open":
        raise ConflictError("Звернення вже закрито - передати його не можна")
    if req.kind == to:
        raise ValidationError("Звернення вже в цій частині")

    was = req.kind
    req.handed_from = was
    req.kind = to
    req.handed_at = now_kyiv()
    req.handed_by_name = actor.full_name
    if to != "bug":
        # D10: the page and the browser belong to a bug report only.
        req.context = None
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type="Звернення",
            description=(
                f"Звернення від {req.worker_name} передано {HAND_LABELS[to]}: "
                f"«{KIND_LABELS[was]}» → «{KIND_LABELS[to]}»"
            ),
            subject_worker_id=req.worker_id,
        )
    )
    await db.commit()
    await db.refresh(req)

    files = await request_files.files_of(db, [req.id])
    mine = files.get(req.id, [])
    photos = sum(1 for f in mine if f["kind"] == "photo")
    videos = sum(1 for f in mine if f["kind"] == "video")
    await _tell_the_office(db, req, photos=photos, videos=videos)
    return _office_view(req, mine, actor, await stealth_mask(db, actor))


async def resolve_request(
    db: AsyncSession,
    request_id: int,
    *,
    action: str,
    comment: str | None,
    actor: Worker,
    kinds: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """The office answers: done, or no — with the refusal in words.

    A decline without a comment is refused: «відхилено» alone on a phone
    screen is the notebook problem this table exists to end. A written kind
    is not closed without words either way (D8), whichever end is pressed.
    Both outcomes land in the plant journal and
    the person's own journal; the answer also goes to the worker's Telegram
    when the bot knows them.

    `kinds` is the reader's part (D4): a row outside it answers 404, as if it
    did not exist. None means every kind (the old pay-only callers).
    """
    if action not in ("resolve", "decline"):
        raise ValidationError("Дія має бути «виконано» або «відхилено»")
    words = (comment or "").strip()

    req = await _office_row(db, request_id, kinds if kinds is not None else REQUEST_KINDS)
    if req.status != "open":
        stamped = f"{to_kyiv(req.resolved_at):%d.%m %H:%M}" if req.resolved_at else "раніше"
        first = (await stealth_mask(db, actor)).author(req.resolved_by_name)
        raise ConflictError(f"Запит уже закрито ({first}, {stamped})")
    if req.kind in WRITTEN_KINDS and not words:
        raise ValidationError("Без тексту відповіді звернення не закривається.")
    if action == "decline" and not words:
        raise ValidationError("Вкажіть причину відмови - працівник побачить її дослівно")

    req.status = "resolved" if action == "resolve" else "declined"
    req.resolved_at = now_kyiv()
    req.resolved_by_name = actor.full_name
    req.resolution_comment = words or None
    if req.seen_at is None:
        # An answer is a reading; the author's steps never skip «Прочитано».
        req.seen_at = req.resolved_at
        req.seen_by_name = actor.full_name

    kind_uk = KIND_LABELS.get(req.kind, req.kind)
    verdict = _verdict(req)
    if req.kind in WRITTEN_KINDS:
        line = f"Звернення ({kind_uk}): {verdict}"
    else:
        line = f"Запит працівника ({kind_uk}): {verdict}"
    if req.kind == "dispute" and req.work_date:
        line += f", день {req.work_date:%d.%m.%Y}"
    if req.resolution_comment:
        line += f" - {req.resolution_comment}"

    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type="Звернення" if req.kind in WRITTEN_KINDS else "Оплати",
            description=f"{line}. Подав(ла): {req.worker_name}",
            subject_worker_id=req.worker_id,
        )
    )
    # 'payout' for the money kinds so the journal tab files them under
    # «Оплата»; a dispute is about a day's mark, which has its own rows, so
    # its verdict goes under «Інше» — as do «інше» and a bug.
    worker_journal.record(
        db,
        worker_id=req.worker_id,
        actor_name=actor.full_name,
        action_type="payout" if req.kind in ("payout", "raise", "pay") else "other",
        details=line,
    )
    await db.commit()

    await _tell_the_worker(db, req)
    return await _with_files(db, req, actor)


def _verdict(req: WorkerRequest) -> str:
    """The closing word as the author reads it (D8a)."""
    action = "resolve" if req.status == "resolved" else "decline"
    words = VERDICTS.get(req.kind)
    if words:
        return words[action]
    return "виконано" if action == "resolve" else "відхилено"


# Fire-and-forget tasks must be referenced until done: asyncio keeps only a
# weak reference, so an unreferenced task can be collected mid-flight and its
# exception lost. Same set-and-discard as `auth_bot._spawn_background`.
_background_tasks: set[asyncio.Task] = set()


def _spawn_fanout(
    chat_ids: set[str], text: str, failure: str, reply_markup: dict | None = None
) -> None:
    """Send to Telegram after the answer has already gone to the phone.

    The row is committed before either caller gets here, so the HTTP response
    has nothing left to wait for — and waiting was the defect: one hanging
    Telegram call held the worker's request past the proxy timeout and the
    phone showed a failure for a write that had succeeded.

    Everything the send needs is a plain value by now (chat ids and finished
    text). The task must not touch the request-scoped session — that session
    belongs to a request which is, by design, already over.
    """

    async def fan_out() -> None:
        try:
            await notify_chats(chat_ids, text, reply_markup=reply_markup)
        except Exception:
            logger.exception(failure)

    task = asyncio.create_task(fan_out())
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


async def wait_for_notifications() -> None:
    """Await whatever `_spawn_fanout` has in flight. For tests only.

    Nothing in production calls it: not waiting is the entire point above. A
    test that asserts on the outbound text has to, or it races the task it is
    checking.
    """
    while _background_tasks:
        await asyncio.gather(*tuple(_background_tasks), return_exceptions=True)


# The approved pictures' button under the two new messages (b7).
OPEN_IN_PANEL = "Відкрити в панелі"


def _files_suffix(photos: int, videos: int) -> str:
    parts = []
    if photos > 0:
        parts.append(f"{photos} фото")
    if videos > 0:
        parts.append(f"{videos} відео")
    return f" · {', '.join(parts)}" if parts else ""


def _office_text(req: WorkerRequest, *, photos: int, videos: int) -> tuple[str, str, dict | None]:
    """The notification kind, the text and its keyboard for one new row (D9).

    «Інше» goes with NO words and NO name — a lock screen is not the place for
    somebody's complaint. A bug carries the author's post and its first 120
    characters. The pay kinds keep the line the office already knows.
    """
    if req.kind == "other":
        text, markup = with_panel_button("Нове звернення працівника: інше.")
        return "worker_request_other_new", text, _relabel(markup)
    if req.kind == "bug":
        words = req.message or ""
        preview = words[:BUG_PREVIEW_CHARS] + ("…" if len(words) > BUG_PREVIEW_CHARS else "")
        post = req.worker_post or "працівник"
        # Escaped: the words are the worker's own and the post is data; a bare
        # «<» would cost Telegram's unretryable 400.
        body = (
            f"Помилка в програмі, пише {escape_html(post)}: "
            f"«{escape_html(preview)}»{_files_suffix(photos, videos)}"
        )
        text, markup = with_panel_button(body)
        return "worker_request_bug_new", text, _relabel(markup)
    kind_uk = KIND_LABELS.get(req.kind, req.kind)
    # Escaped: the message is the worker's own words and the text around it
    # carries our <b> tags, so a bare «<» would cost Telegram's unretryable
    # 400 and the office would never hear about the request.
    text = f"<b>ЗАПИТ ПРАЦІВНИКА</b>\n\n{escape_html(req.worker_name)}: {kind_uk}"
    if req.kind == "dispute" and req.work_date:
        text += f" за {req.work_date:%d.%m.%Y}"
    if req.message:
        text += f"\n«{escape_html(req.message)}»"
    text += "\n\nВідповісти: Панель керування → «Оплати»."
    return "worker_request_new", text, None


def _relabel(markup: dict | None) -> dict | None:
    """The shared panel keyboard, its button worded as the pictures show."""
    if markup:
        for row in markup.get("inline_keyboard", []):
            for button in row:
                button["text"] = OPEN_IN_PANEL
    return markup


async def _tell_the_office(
    db: AsyncSession, req: WorkerRequest, *, photos: int = 0, videos: int = 0
) -> None:
    """Telegram to whoever holds the right of the row's kind (`KIND_RIGHT`) —
    the right that opens the panel where the request lands. Best-effort, after
    the commit: a request that could not be announced is still a request.

    The recipient lookup is inside the guard for that reason. It used to sit
    outside, so a failure there turned an ask that was already in the table
    into a 500 on the phone — and took the office's WebSocket signal, which
    the route sends after this, down with it.
    """
    try:
        code, text, markup = _office_text(req, photos=photos, videos=videos)
        recipients = await workers_with_permission(db, KIND_RIGHT[req.kind])
        chat_ids = await filter_chats(db, code, recipients)
        if not chat_ids:
            return
    except Exception:
        logger.exception("[ЗАПИТИ] Could not announce the request to the office")
        return
    _spawn_fanout(chat_ids, text, "[ЗАПИТИ] Could not announce the request to the office", markup)


async def _tell_the_worker(db: AsyncSession, req: WorkerRequest) -> None:
    """The answer, to the person who asked — only if the bot knows them.

    `worker_id` is NULL once the card is deleted (the row keeps the name); the
    verdict is then recorded and unannounceable, which is not a failure.
    """
    try:
        if req.worker_id is None:
            return
        worker = (
            await db.execute(select(Worker).where(Worker.id == req.worker_id))
        ).scalar_one_or_none()
        if worker is None or not worker.tg_chat_id:
            return
        chat_ids = {worker.tg_chat_id}
        kind_uk = KIND_LABELS.get(req.kind, req.kind)
        verdict = _verdict(req)
        if req.kind in WRITTEN_KINDS:
            text = f"<b>ВІДПОВІДЬ НА ЗВЕРНЕННЯ</b>\n\nВаше звернення ({kind_uk}): {verdict}."
        else:
            text = f"<b>ВІДПОВІДЬ НА ЗАПИТ</b>\n\nВаш запит ({kind_uk}): {verdict}."
        if req.resolution_comment:
            # The office typed this one, and it is quoted to the worker
            # verbatim — same escaping, same reason.
            text += f"\n«{escape_html(req.resolution_comment)}»"
    except Exception:
        logger.exception("[ЗАПИТИ] Could not send the verdict to the worker")
        return
    _spawn_fanout(chat_ids, text, "[ЗАПИТИ] Could not send the verdict to the worker")
