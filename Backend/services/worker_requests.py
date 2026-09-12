"""The «Оплата» tab's three buttons: pay me, raise me, this day is wrong.

A request is a worklist row for the office, never a transaction. Resolving one
moves no money and corrects no day — the payment happens in «Оплати», the
override in the dossier — the row records what was asked and what the office
answered, with both halves dated. That is the whole feature: «я ж просив» and
«вам відповіли» stop being two memories.

Duplicates are the schema's problem, not this module's: one open request per
kind per person, one open dispute per day (partial uniques on the table). The
second tap of an impatient thumb gets the named refusal from
CONSTRAINT_MESSAGES, and no select-then-insert race can open two rows
(invariant 8's reasoning, enforced by the index instead of ON CONFLICT
because a refusal here must be an answer, not a silent no-op).
"""

import asyncio
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ConflictError, NotFoundError, ValidationError
from core.logger import logger
from core.permissions import Permission
from core.timeutils import now_kyiv, to_kyiv, today_kyiv
from database.models import AdminActionLog, Worker, WorkerRequest
from services import worker_journal
from services.notification_prefs import filter_chats
from services.role_service import workers_with_permission
from services.telegram_service import escape_html, notify_chats

# What the buttons send. Importable so a test that invents a kind fails
# against the same tuple the CHECK enforces.
REQUEST_KINDS = ("payout", "raise", "dispute")

# The cabinet shows a person their own recent asks; the office list is the
# open worklist plus a short tail of answered ones. Both bounded (invariant 20).
OWN_LIST_LIMIT = 50
OFFICE_LIST_LIMIT = 200

# Ukrainian names for the codes, for journal lines and Telegram — the UI has
# its own copy of this map, these are for text composed on the server.
KIND_LABELS = {
    "payout": "виплата",
    "raise": "підвищення ставки",
    "dispute": "оскарження дня",
}


def _row(req: WorkerRequest) -> dict[str, Any]:
    return {
        "id": req.id,
        "worker_id": req.worker_id,
        "worker_name": req.worker_name,
        "kind": req.kind,
        "work_date": req.work_date.isoformat() if req.work_date else None,
        "message": req.message,
        "status": req.status,
        "created_at": to_kyiv(req.created_at).isoformat() if req.created_at else None,
        "resolved_at": to_kyiv(req.resolved_at).isoformat() if req.resolved_at else None,
        "resolved_by_name": req.resolved_by_name,
        "resolution_comment": req.resolution_comment,
    }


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


async def create_request(
    db: AsyncSession,
    worker: Worker,
    *,
    kind: str,
    work_date: date | None,
    message: str | None,
) -> dict[str, Any]:
    """One ask from the phone. Validates shape here, uniqueness in the schema.

    The dispute must say which day and in whose words — a bare «день не той»
    gives the office nothing to check. The day must exist already: disputing
    tomorrow is not a dispute, it is a prediction. And it must be a day this
    person was here for — see below.
    """
    if kind == "dispute":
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
                f"Ви працюєте на заводі з {started:%d.%m.%Y} — "
                f"оскаржити можна лише цей день або пізніший. "
                f"Якщо дата початку роботи у вашій картці неправильна, "
                f"скажіть про це у відділі кадрів."
            )
        if not (message or "").strip():
            raise ValidationError("Опишіть своїми словами, що не так із цим днем")
    elif work_date is not None:
        raise ValidationError("День вказується лише для оскарження")

    req = WorkerRequest(
        worker_id=worker.id,
        worker_name=worker.full_name,
        kind=kind,
        work_date=work_date,
        message=(message or "").strip() or None,
    )
    db.add(req)
    # A duplicate raises IntegrityError out of this commit and the global
    # handler answers with the named Ukrainian refusal — nothing to catch here.
    await db.commit()
    await db.refresh(req)

    await _tell_the_office(db, req)
    return _row(req)


async def own_requests(db: AsyncSession, worker: Worker) -> list[dict[str, Any]]:
    """The cabinet's own list, newest first: every ask and what came of it."""
    rows = (
        (
            await db.execute(
                select(WorkerRequest)
                .where(WorkerRequest.worker_id == worker.id)
                .order_by(WorkerRequest.created_at.desc())
                .limit(OWN_LIST_LIMIT)
            )
        )
        .scalars()
        .all()
    )
    return [_row(r) for r in rows]


async def list_requests(db: AsyncSession) -> dict[str, Any]:
    """The office worklist: everything open (oldest ask first — the person
    who has waited longest is on top), and a short tail of answered ones so
    «а що з учорашнім?» is answerable from the same card."""
    open_rows = (
        (
            await db.execute(
                select(WorkerRequest)
                .where(WorkerRequest.status == "open")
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
                select(WorkerRequest)
                .where(WorkerRequest.status != "open")
                .order_by(WorkerRequest.resolved_at.desc())
                .limit(OFFICE_LIST_LIMIT)
            )
        )
        .scalars()
        .all()
    )
    return {
        "open": [_row(r) for r in open_rows],
        "closed": [_row(r) for r in closed_rows],
    }


async def resolve_request(
    db: AsyncSession,
    request_id: int,
    *,
    action: str,
    comment: str | None,
    actor: Worker,
) -> dict[str, Any]:
    """The office answers: done, or no — with the refusal in words.

    A decline without a comment is refused: «відхилено» alone on a phone
    screen is the notebook problem this table exists to end. Both outcomes
    land in the plant journal and the person's own journal; the answer also
    goes to the worker's Telegram when the bot knows them.
    """
    if action not in ("resolve", "decline"):
        raise ValidationError("Дія має бути «виконано» або «відхилено»")
    if action == "decline" and not (comment or "").strip():
        raise ValidationError("Вкажіть причину відмови — працівник побачить її дослівно")

    req = (
        await db.execute(
            select(WorkerRequest).where(WorkerRequest.id == request_id).with_for_update()
        )
    ).scalar_one_or_none()
    if req is None:
        raise NotFoundError("Запит не знайдено")
    if req.status != "open":
        stamped = f"{to_kyiv(req.resolved_at):%d.%m %H:%M}" if req.resolved_at else "раніше"
        raise ConflictError(f"Запит уже закрито ({req.resolved_by_name}, {stamped})")

    req.status = "resolved" if action == "resolve" else "declined"
    req.resolved_at = now_kyiv()
    req.resolved_by_name = actor.full_name
    req.resolution_comment = (comment or "").strip() or None

    kind_uk = KIND_LABELS.get(req.kind, req.kind)
    verdict = "виконано" if action == "resolve" else "відхилено"
    line = f"Запит працівника ({kind_uk}): {verdict}"
    if req.kind == "dispute" and req.work_date:
        line += f", день {req.work_date:%d.%m.%Y}"
    if req.resolution_comment:
        line += f" — {req.resolution_comment}"

    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type="Оплати",
            description=f"{line}. Подав(ла): {req.worker_name}",
        )
    )
    # 'payout' for the two money kinds so the journal tab files them under
    # «Оплата»; a dispute is about a day's mark, which has its own rows, so
    # its verdict goes under «Інше».
    worker_journal.record(
        db,
        worker_id=req.worker_id,
        actor_name=actor.full_name,
        action_type="payout" if req.kind in ("payout", "raise") else "other",
        details=line,
    )
    await db.commit()

    await _tell_the_worker(db, req)
    return _row(req)


# Fire-and-forget tasks must be referenced until done: asyncio keeps only a
# weak reference, so an unreferenced task can be collected mid-flight and its
# exception lost. Same set-and-discard as `auth_bot._spawn_background`.
_background_tasks: set[asyncio.Task] = set()


def _spawn_fanout(chat_ids: set[str], text: str, failure: str) -> None:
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
            await notify_chats(chat_ids, text)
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


async def _tell_the_office(db: AsyncSession, req: WorkerRequest) -> None:
    """Telegram to whoever holds EXPORT_SALARY — the right that opens the
    panel where the request lands. Best-effort, after the commit: a request
    that could not be announced is still a request.

    The recipient lookup is inside the guard for that reason. It used to sit
    outside, so a failure there turned an ask that was already in the table
    into a 500 on the phone — and took the office's WebSocket signal, which
    the route sends after this, down with it.
    """
    try:
        recipients = await workers_with_permission(db, Permission.EXPORT_SALARY)
        chat_ids = await filter_chats(db, "worker_request_new", recipients)
        if not chat_ids:
            return
        kind_uk = KIND_LABELS.get(req.kind, req.kind)
        # Escaped: the message is the worker's own 500 characters and the text
        # around it carries our <b> tags, so a bare «<» would cost Telegram's
        # unretryable 400 and the office would never hear about the request.
        text = f"<b>ЗАПИТ ПРАЦІВНИКА</b>\n\n{escape_html(req.worker_name)}: {kind_uk}"
        if req.kind == "dispute" and req.work_date:
            text += f" за {req.work_date:%d.%m.%Y}"
        if req.message:
            text += f"\n«{escape_html(req.message)}»"
        text += "\n\nВідповісти: Панель керування → «Оплати»."
    except Exception:
        logger.exception("[ЗАПИТИ] Could not announce the request to the office")
        return
    _spawn_fanout(chat_ids, text, "[ЗАПИТИ] Could not announce the request to the office")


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
        verdict = "виконано" if req.status == "resolved" else "відхилено"
        text = f"<b>ВІДПОВІДЬ НА ЗАПИТ</b>\n\nВаш запит ({kind_uk}): {verdict}."
        if req.resolution_comment:
            # The office typed this one, and it is quoted to the worker
            # verbatim — same escaping, same reason.
            text += f"\n«{escape_html(req.resolution_comment)}»"
    except Exception:
        logger.exception("[ЗАПИТИ] Could not send the verdict to the worker")
        return
    _spawn_fanout(chat_ids, text, "[ЗАПИТИ] Could not send the verdict to the worker")
