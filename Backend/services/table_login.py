"""The table's one code: it signs a phone in AND seats it there («СК-23», P-10, D1).

A station draws one rotating code bound to its table (`get_table_qr` on
`/ws`, `ws_manager.TABLE_QR_TTL`). Three doors spend it, and this module is
the part they share:

  * `GET /auth/check?session_id=` with a live cookie -- the phone that is
    already signed in;
  * `POST /auth/login` with the code -- the phone that is not, which gets its
    cookie and its seat in one transaction;
  * `POST /production/bind` with `session_id` -- «Пересісти сюди» after an
    `occupied` answer, within the claim window, by the same device only.

**The order** is the same in all three:

  1. `take_table_code` -- the device takes the code (`SET NX`: the first
     device wins, every other one hears `CODE_USED`), and the screen that
     drew it has to be on its socket now (`SCREEN_GONE` otherwise). That is
     the presence proof of «СК-24»: the kiosk side is LAN-only and
     kiosk-cookie-only, so a code from it means a screen in the hall.
  2. The device is stamped proved at that table, with the position it sent
     («СК-25», `note_place` writes a journal line only when the position says
     something worth reading).
  3. `seat_at_code` -- the second key, «present today» (D3,
     `presence.present_today`), then `production_service.bind_worker`, the
     phone's own path word for word. Only a seat that landed spends the code
     (`send_auth_success`, which also tells the station who sat down); an
     `occupied` answer leaves it owned by this device so the displace can
     come back with it.

A refused seat never undoes the login or the proof: the person is signed in
and proved at the plant, they just do not hold the table.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from core.geo_signal import Geo, place_line
from core.security import floor_proof_required, payroll_number, promotion_step
from database.models import Worker
from services import production_service, worker_journal
from services.auth_service import get_today_prints
from services.post_roles import print_role_of
from services.presence import NOT_PRESENT_REFUSAL, present_today
from services.ws_manager import QrSession, manager

CODE_USED = "Код уже використано — відскануйте новий код з екрана"
SCREEN_GONE = "Екран стола не відповідає або код застарів — відскануйте новий код з екрана"
WRONG_TABLE = "Код з екрана належить іншому столу — відскануйте код цього стола"

BOUND = "bound"
OCCUPIED = "occupied"
REFUSED = "refused"


async def take_table_code(session_id: str, owner: str) -> QrSession:
    """The table code, now this device's -- or the refusal that says why not.

    409 `CODE_USED` when another device took it first; 409 `SCREEN_GONE` when
    it is dead or the screen that drew it is not on its socket right now.
    """
    session, state = await manager.take_session(session_id, owner)
    if state == "used":
        raise HTTPException(status_code=409, detail=CODE_USED)
    if session is None or not session.is_table_code or not manager.screen_is_live(session):
        raise HTTPException(status_code=409, detail=SCREEN_GONE)
    return session


async def refuse_a_taken_code(session: QrSession) -> None:
    """Before a login writes anything: a table code some device already took is
    not a fresh login's, and a dead screen is nobody's («СК-23»).

    A login always mints a NEW device, so an owner of any kind means
    `CODE_USED`. `take_table_code` after the device row still settles the race
    of two logins in the same instant -- the loser's uncommitted row dies with
    its request, because `get_db` never commits on the way out.
    """
    if await manager.sessions.owner_of(session.session_id) is not None:
        raise HTTPException(status_code=409, detail=CODE_USED)
    if not manager.screen_is_live(session):
        raise HTTPException(status_code=409, detail=SCREEN_GONE)


def note_place(db: AsyncSession, worker: Worker, workplace_code: str, geo: Geo | None) -> None:
    """A journal line when the position says something («СК-25»): far, or refused.

    Never a gate and never a line for an ordinary scan in the hall: the line
    exists for the chief reading a disputed seat, and a journal that says
    «на заводі» forty times a day hides the one line that matters.
    """
    if geo is None:
        return
    line = place_line(geo.state, geo.lat, geo.lon, geo.accuracy_m)
    if not line:
        return
    worker_journal.record(
        db,
        worker_id=worker.id,
        actor_name=worker.full_name,
        action_type="other",
        details=f"Відсканував код стола «{workplace_code}»: {line}",
    )


def _answer(
    result: str,
    *,
    detail: str | None = None,
    presence: str | None = None,
    seat: dict[str, Any] | None = None,
) -> dict[str, Any]:
    seat = seat or {}
    return {
        "result": result,
        "detail": detail,
        "presence": presence,
        "workplace": seat.get("workplace"),
        "binding": seat.get("binding"),
        "occupant": seat.get("occupant"),
        "moved_from": seat.get("moved_from"),
    }


def refused_answer(result: str, detail: str) -> dict[str, Any]:
    """A seat answer for a code this device could not take: "used" or "gone"."""
    return _answer(result, detail=detail)


async def seat_at_code(
    db: AsyncSession,
    worker: Worker,
    session: QrSession,
    *,
    displace: bool = False,
    expected_occupant_id: int | None = None,
    raise_refusal: bool = False,
) -> dict[str, Any] | None:
    """Seat `worker` at the table whose code this device holds; commits.

    None for a promoted person with no password yet: the code is spent and
    the station stays locked, exactly as the wall kiosk's code does for them
    («Х-4b») -- the phone is about to ask for a password, not take a table.
    Otherwise the seat answer: `bound`, `occupied` (with the occupant shown,
    the code still this device's), or `refused` with the sentence -- «present
    today» failed, or a rule of the table's own (`bind_worker`'s refusals).
    `raise_refusal`: the refusal leaves as the HTTP error instead, after the
    proof has landed -- `POST /production/bind` answers refusals that way.
    """
    code = session.workplace_code
    if code is None:  # `take_table_code` admits table codes only
        raise HTTPException(status_code=409, detail=SCREEN_GONE)
    if promotion_step(worker) is not None:
        await manager.spend_without_unlock(session.session_id)
        await db.commit()
        return None

    presence: str | None = None
    if floor_proof_required(worker):
        found = await present_today(db, worker)
        if not found.ok:
            await db.commit()
            if raise_refusal:
                raise HTTPException(status_code=403, detail=NOT_PRESENT_REFUSAL)
            return _answer(REFUSED, detail=NOT_PRESENT_REFUSAL)
        presence = found.by

    try:
        seat = await production_service.bind_worker(
            db, worker, code, displace, expected_occupant_id
        )
    except HTTPException as refusal:
        # `bind_worker` refuses before it writes anything, so the login and
        # the proof above are still whole and land on their own.
        if refusal.status_code >= 500:
            raise
        await db.commit()
        if raise_refusal:
            raise
        return _answer(REFUSED, detail=str(refusal.detail), presence=presence)

    if seat["result"] != BOUND:
        await db.commit()
        return _answer(OCCUPIED, presence=presence, seat=seat)

    # `bind_worker` has committed. Now the code is spent, and the station
    # hears who sat down («Вхід виконано — {ім'я} за столом»).
    await manager.send_auth_success(
        session.session_id,
        payroll_number(worker),
        worker.full_name,
        await get_today_prints(db, worker.id),
        await print_role_of(db, worker.specialization),
        is_hidden=worker.is_hidden,
        seated_at=code,
    )
    return _answer(BOUND, presence=presence, seat=seat)
