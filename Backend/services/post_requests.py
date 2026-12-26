"""«Запросити видалення»: a post retired by request below rank 5 («Р-16»).

A post is never deleted. «Вивести з ужитку» retires it: it leaves every picker,
everybody wearing it keeps it (owner decision D-5), and «Повернути» brings it
back. Since 25.09.2026 only rank 5 and above -- «Керівник зміни», «Директор»,
«Програміст» -- retire one directly (`admin_posts.RETIRE_REFUSAL`); the group
leader and the HR manager ask here, with one line of reason, and the people who
decide are told. Accepting retires the post in the same transaction as the
answer; declining needs a line of its own, because «відхилено» without the why
is an answer nobody can act on. The asker is told either way.

Duplicates are the schema's problem: one open request per post, by a partial
unique index, and the second asker gets the named refusal from
CONSTRAINT_MESSAGES -- the `worker_requests` reasoning, same shape.

Telegram goes out through the route's BackgroundTasks, after the commit, the
way `admin_posts.create_specialization` announces a new post: a notice about a
request that failed to save is worse than no notice.
"""

import html
from datetime import timedelta
from typing import Any

from fastapi import BackgroundTasks
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from core.permissions import Permission
from core.role_registry import SUPERVISOR_RANK, refresh_roles, role_rank
from core.stealth import copied_name
from core.timeutils import now_kyiv, to_kyiv
from database.models import AdminActionLog, PostDeletionRequest, Specialization, Worker
from services.admin_posts import (
    assert_post_below,
    may_retire_posts,
    update_specialization_flags,
)
from services.notification_prefs import filter_chats
from services.role_service import workers_with_permission

# Imported as a module, not by name: the autouse test fixture stubs
# `telegram_service.send_message`, and a `from … import` here would bind the
# real function before the stub is installed (invariant 26).
from services import telegram_service  # isort: skip

# The panel shows what is open and what was answered lately: long enough that
# the asker reads the answer on the screen after a weekend away, short enough
# that the dictionary is not a history book. Both lists bounded (invariant 20).
DECIDED_SHOWN_DAYS = 30
LIST_LIMIT = 200

DECIDE_REFUSAL = "Прийняти чи відхилити запит може керівник зміни або директор"


def _row(req: PostDeletionRequest) -> dict[str, Any]:
    return {
        "id": req.id,
        "spec_code": req.spec_code,
        "spec_label": req.spec_label,
        "requested_by_name": copied_name(req.requested_by_name, req.requested_by_id),
        "reason": req.reason,
        "status": req.status,
        "created_at": to_kyiv(req.created_at).isoformat() if req.created_at else None,
        "decided_by_name": req.decided_by_name,
        "decided_at": to_kyiv(req.decided_at).isoformat() if req.decided_at else None,
        "decision_note": req.decision_note,
    }


async def open_request(
    db: AsyncSession,
    spec_id: int,
    *,
    reason: str | None,
    actor: Worker,
    background_tasks: BackgroundTasks | None = None,
) -> dict[str, Any]:
    """One ask. Validates the shape here, uniqueness in the schema."""
    spec = (
        await db.execute(select(Specialization).where(Specialization.id == spec_id))
    ).scalar_one_or_none()
    if spec is None:
        raise NotFoundError("Посаду не знайдено")
    if spec.is_retired:
        raise ValidationError("Посаду вже виведено з ужитку")
    text = (reason or "").strip()
    if not text:
        raise ValidationError("Напишіть, чому посаду варто прибрати - це прочитає той, хто вирішує")

    req = PostDeletionRequest(
        spec_code=spec.code,
        spec_label=spec.label_uk,
        requested_by_id=actor.id,
        requested_by_name=actor.full_name,
        reason=text,
    )
    db.add(req)
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type="Посади",
            description=f"Запит на видалення посади «{spec.label_uk}»: {text}",
        )
    )
    # A second open request for the post raises IntegrityError out of this
    # commit, and the global handler answers with the named refusal
    # (`uq_post_deletion_requests_open` in CONSTRAINT_MESSAGES). Rolled back
    # here so the session is usable after it.
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    await db.refresh(req)

    if background_tasks is not None:
        await _tell_the_deciders(db, req, actor, background_tasks)
    return _row(req)


async def list_requests(db: AsyncSession) -> dict[str, Any]:
    """Everything open, oldest ask first, and what was answered lately."""
    open_rows = (
        (
            await db.execute(
                select(PostDeletionRequest)
                .where(PostDeletionRequest.status == "open")
                .order_by(PostDeletionRequest.created_at, PostDeletionRequest.id)
                .limit(LIST_LIMIT)
            )
        )
        .scalars()
        .all()
    )
    since = now_kyiv() - timedelta(days=DECIDED_SHOWN_DAYS)
    decided_rows = (
        (
            await db.execute(
                select(PostDeletionRequest)
                .where(
                    PostDeletionRequest.status != "open",
                    PostDeletionRequest.decided_at >= since,
                )
                .order_by(PostDeletionRequest.decided_at.desc(), PostDeletionRequest.id.desc())
                .limit(LIST_LIMIT)
            )
        )
        .scalars()
        .all()
    )
    return {
        "open": [_row(r) for r in open_rows],
        "decided": [_row(r) for r in decided_rows],
    }


async def decide_request(
    db: AsyncSession,
    request_id: int,
    *,
    accept: bool,
    note: str | None,
    actor: Worker,
    background_tasks: BackgroundTasks | None = None,
) -> dict[str, Any]:
    """Accept (the post is retired) or decline (with a line). Rank 5 and above."""
    if not may_retire_posts(actor):
        raise ForbiddenError(DECIDE_REFUSAL)
    text = (note or "").strip() or None
    if not accept and text is None:
        raise ValidationError("Напишіть, чому запит відхилено - автор запиту прочитає це дослівно")

    req = (
        await db.execute(
            select(PostDeletionRequest)
            .where(PostDeletionRequest.id == request_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if req is None:
        raise NotFoundError("Запит не знайдено - оновіть сторінку")
    if req.status != "open":
        stamped = f"{to_kyiv(req.decided_at):%d.%m %H:%M}" if req.decided_at else "раніше"
        raise ConflictError(f"Запит уже вирішено ({req.decided_by_name}, {stamped})")

    spec = None
    if accept:
        spec = (
            await db.execute(select(Specialization).where(Specialization.code == req.spec_code))
        ).scalar_one_or_none()
        if spec is None:
            raise NotFoundError(
                "Посади з цього запиту вже немає в довіднику - відхиліть запит із поясненням"
            )
        # The ladder before anything is written: a shift lead does not retire
        # «Директор» by accepting somebody else's request for it. Refreshed
        # first, for the reason `update_specialization_flags` gives.
        await refresh_roles(db)
        assert_post_below(actor, spec)

    req.status = "accepted" if accept else "declined"
    req.decided_by_name = actor.full_name
    req.decided_at = now_kyiv()
    req.decision_note = text

    if accept:
        line = f"Запит на видалення посади «{req.spec_label}» прийнято - посаду виведено з ужитку"
    else:
        line = f"Запит на видалення посади «{req.spec_label}» відхилено - {text}"
    if accept and text:
        line += f" ({text})"
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type="Посади",
            description=f"{line}. Подав(ла): {req.requested_by_name}",
        )
    )

    if spec is not None and not spec.is_retired:
        # The one retire path there is, so the journal line, the group-default
        # rule and D-5 are the same as a direct «Вивести». It commits the
        # request's answer together with the retirement.
        await update_specialization_flags(db, spec.id, True, None, actor)
    await db.commit()
    await db.refresh(req)

    if background_tasks is not None:
        await _tell_the_asker(db, req, background_tasks)
    return _row(req)


async def _tell_the_deciders(
    db: AsyncSession,
    req: PostDeletionRequest,
    actor: Worker,
    background_tasks: BackgroundTasks,
) -> None:
    """Everyone at rank 5 and above who keeps the dictionary, except the asker."""
    keepers = await workers_with_permission(db, Permission.MANAGE_POSTS, exclude_id=actor.id)
    deciders = [w for w in keepers if role_rank(w.system_role) >= SUPERVISOR_RANK]
    chat_ids = await filter_chats(db, "post_deletion_requested", deciders)
    if not chat_ids:
        return
    background_tasks.add_task(
        telegram_service.notify_chats,
        chat_ids,
        f"<b>Запит на видалення посади</b> «{html.escape(req.spec_label)}»\n"
        f"Від: {html.escape(req.requested_by_name)}\n"
        f"Причина: {html.escape(req.reason)}\n\n"
        "Прийняти чи відхилити: Панель керування → «Огляд» → «Посади».",
    )


async def _tell_the_asker(
    db: AsyncSession, req: PostDeletionRequest, background_tasks: BackgroundTasks
) -> None:
    """The answer, to the person who asked -- only if the bot knows them.

    Never filtered: the answer to one's own request is never-mutable. A card
    deleted since (`requested_by_id` NULL) or archived leaves the answer on the
    panel and nowhere else, which is not a failure.
    """
    if req.requested_by_id is None:
        return
    asker = (
        await db.execute(select(Worker).where(Worker.id == req.requested_by_id))
    ).scalar_one_or_none()
    if asker is None or asker.archived_at is not None or not asker.tg_chat_id:
        return
    label = html.escape(req.spec_label)
    if req.status == "accepted":
        text = f"<b>Ваш запит щодо посади «{label}»: прийнято</b> - посаду виведено з ужитку."
    else:
        text = f"<b>Ваш запит щодо посади «{label}»: відхилено</b>"
    if req.decision_note:
        text += f"\n«{html.escape(req.decision_note)}»"
    text += f"\nВирішив(ла): {html.escape(req.decided_by_name or '')}"
    background_tasks.add_task(telegram_service.notify_chats, {asker.tg_chat_id}, text)
