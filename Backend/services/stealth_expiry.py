"""The nightly pass that lets a stealth expire.

A director can now hide someone «до дати». Nothing else in the application
reads `stealth_until`: every visibility check stayed the plain `.isnot(True)`
flag read it always was, and this job is the single writer that turns a passed
deadline into cleared flags. That is the whole reason the deadline is a column
and not a condition sprinkled through the six places that filter on is_hidden.

Registered in scheduler_service under job_guard, and it re-raises (invariant
22) -- a stealth that quietly failed to expire is a person who stays invisible
without anyone deciding so.
"""

from sqlalchemy import update
from sqlalchemy.future import select

from core.logger import logger
from core.permissions import Permission
from core.stealth_floor import forget_hidden
from core.timeutils import today_kyiv
from database.config import AsyncSessionLocal
from database.models import AdminActionLog, Worker
from services.notification_prefs import filter_chats
from services.role_service import workers_with_permission
from services.telegram_service import escape_html, notify_chats


async def expire_stealth() -> None:
    """Clears every stealth whose deadline is behind us.

    `< today`, not `<= today`: «до 20 серпня» means the twentieth is still a
    hidden day, and the person comes back on the twenty-first. today_kyiv()
    because the plant lives in Kyiv and this runs at 03:00, where a UTC "today"
    is still yesterday (invariant 2).

    The reason, the author and the deadline are cleared along with the flags:
    they describe a stealth that is in force, and this one no longer is. What
    happened stays in AdminActionLog, which is where the director looks for
    history anyway.
    """
    async with AsyncSessionLocal() as db:
        try:
            today = today_kyiv()
            res = await db.execute(
                select(Worker.id, Worker.full_name, Worker.stealth_until).where(
                    Worker.stealth_until.isnot(None), Worker.stealth_until < today
                )
            )
            expired = res.all()
            if not expired:
                return

            names = [full_name for _, full_name, _ in expired]
            for worker_id, full_name, until in expired:
                db.add(
                    AdminActionLog(
                        admin_name="Система",
                        action_type="Стелс",
                        description=(
                            f"Автоматично знято стелс-режим з '{full_name}': "
                            f"термін дії закінчився {until.isoformat()}"
                        ),
                        subject_worker_id=worker_id,
                    )
                )
            # One UPDATE for the whole set rather than a write per instance: the
            # rows were selected as columns (nothing is loaded into the identity
            # map), so there is nothing to synchronise back.
            await db.execute(
                update(Worker)
                .where(Worker.id.in_([worker_id for worker_id, _, _ in expired]))
                .values(
                    is_hidden=False,
                    is_hidden_from_status=False,
                    show_in_status_when_hidden=False,
                    stealth_until=None,
                    stealth_reason=None,
                    stealth_set_by_id=None,
                    stealth_set_at=None,
                )
                .execution_options(synchronize_session=False)
            )
            await db.commit()
            forget_hidden()
            logger.info("[СТЕЛС] Lifted expired stealth from %d worker(s)", len(expired))

            # Told to the same people who could have set it: a person becoming
            # visible again is a change to who the whole plant can see, and
            # nobody asked for it this morning.
            #
            # Chosen by the right rather than by the role code (audit
            # 26.08.2026, M-7). It used to read `system_role == "super_admin"`,
            # which is a hand-kept list in a system where a director can build
            # a bundle at runtime. MANAGE_SYSTEM is the right the stealth
            # switch itself sits behind, so this really is «the same people».
            #
            # `skip_hidden=False` on purpose, and this call site is the sharp
            # case: the notice is ABOUT stealth, and a hidden director who
            # ordered one is exactly who must hear that it has lapsed.
            recipients = await workers_with_permission(
                db, Permission.MANAGE_SYSTEM, skip_hidden=False
            )
            chat_ids = await filter_chats(db, "stealth_expiry", recipients)
            if not chat_ids:
                return
            # Names are typed by whoever entered the person, and the message
            # around them is HTML — see `escape_html`. The count below is ours.
            listed = "\n".join(f"• {escape_html(name)}" for name in sorted(names)[:20])
            more = "" if len(names) <= 20 else f"\n<i>…та інші, всього {len(names)}</i>"
            await notify_chats(
                chat_ids,
                f"👁 <b>ЗАКІНЧИВСЯ ТЕРМІН СТЕЛСУ</b>\n\n"
                f"Ці працівники знову видимі в усіх списках:\n{listed}{more}",
            )
        except Exception:
            await db.rollback()
            logger.error("[СТЕЛС] Expiry pass failed", exc_info=True)
            raise
