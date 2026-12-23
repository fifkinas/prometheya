"""The badge («Т-1», 03.10.2026): issued on paper, read at a table.

A badge is a 30 x 20 sticker with the QR of a random 25-digit code. The
dossier (`register_workers` and the panel's door, within the rank ladder) and
the phone (oneself, or one's own people through the print-for-others gate)
print it; scanned at a
station, POST /auth/station-badge seats the person exactly as the table PIN
does and opens the same twelve-hour «Стіл {code}» session.

What these tests hold the code to, beyond the happy path: a badge exists only
once the printer took it, a new one kills the old, every miss at the table is
the one sentence, the code appears nowhere but the hash, and a table session
reads no money and no contacts.
"""

import contextlib
import re
import uuid

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select

import services.production_service as production
from core import badges
from core.printer_registry import BADGE_KIND, BUILTIN_LABEL_KINDS, BUILTIN_PRINTERS
from core.redis_client import redis_client
from core.security import TABLE_SESSION_NO_PAY, TABLE_SESSION_NO_PROFILE, create_kiosk_token
from core.timeutils import now_kyiv
from database.models import (
    AdminActionLog,
    WorkerBadge,
    WorkerJournalEntry,
    WorkerSession,
    Workplace,
    WorkplaceBinding,
)
from main import CONSTRAINT_MESSAGES
from services import admin_archive, norms_service, printer_service, worker_badges
from services.label_render import (
    CELL_H,
    CELL_W,
    DOTS_PER_MM,
    QR_MIN_MUL,
    QR_QUIET_MODULES,
    QrItem,
    TextItem,
    badge_items,
    badge_name,
    qr_matrix,
)
from services.ws_manager import manager

pytestmark = pytest.mark.db

STATION_BADGE = "/api/v1/auth/station-badge"
DOSSIER = "/api/v1/admin/worker/{id}/badge"
PHONE = "/api/v1/print/badge/{id}"
PAY = "/api/v1/auth/profile/pay"
OWN_PIN = "/api/v1/auth/station-pin"

# «Ж-16c»: `register_workers` alone opens none of these routes; the panel's door
# is the second half. A rank-4 card wears it here as a personal grant, as one
# does on the plant, so the ladder above it still has somebody to refuse.
DOOR = {"granted_permissions": ["access_control_panel"]}
PROFILE = "/api/v1/auth/profile"
PRODUCTION = "/api/v1/auth/profile/production"
REQUESTS = "/api/v1/auth/profile/requests"
KIOSK_PASSWORD = "бейдж-тест"

# A code nothing else in the suite would print, so «not in the answer» means it.
CODE = "4172093856102938475610293"
SECOND = "9081726354019283746501928"


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


@pytest.fixture(autouse=True)
def kiosk_password(monkeypatch):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)


@pytest_asyncio.fixture(autouse=True)
async def fresh_budgets():
    for prefix in ("rl:station_badge*", "rl:worker_badge*", "rl:label_print*", "rl:my_*"):
        async for key in redis_client.scan_iter(prefix):
            await redis_client.delete(key)


class Printed:
    """What reached the printer: the run's title and kind, or the failure to raise."""

    def __init__(self) -> None:
        self.runs: list[tuple[str, str, bytes]] = []
        self.fail: HTTPException | None = None


@pytest.fixture
def printed(monkeypatch) -> Printed:
    seen = Printed()
    codes = iter([CODE, SECOND])

    async def ready(db, printer):
        return {"state": "serial", "device": "/dev/usb/lp0"}

    async def wait(printer, ezpl_bytes, title, label_kind, probe):
        if seen.fail is not None:
            raise seen.fail
        seen.runs.append((title, label_kind, ezpl_bytes))

    monkeypatch.setattr(printer_service, "refuse_unless_ready", ready)
    monkeypatch.setattr(printer_service, "print_and_wait", wait)
    monkeypatch.setattr(worker_badges, "new_badge_code", lambda: next(codes))
    return seen


def station() -> dict:
    return {"Cookie": f"kiosk_token={create_kiosk_token()}"}


def table_cookie(token: str) -> dict:
    return {"Cookie": f"worker_code={token}"}


async def make_workplace(db, kind: str = "welding") -> Workplace:
    workplace = Workplace(
        code=f"b_{uuid.uuid4().hex[:10]}",
        station_kind=kind,
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
    )
    db.add(workplace)
    await db.flush()
    return workplace


async def badges_of(db, worker) -> list[WorkerBadge]:
    return list(
        (
            await db.execute(
                select(WorkerBadge)
                .where(WorkerBadge.worker_id == worker.id)
                .order_by(WorkerBadge.id)
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )


async def give_badge(db, worker, code: str = CODE) -> WorkerBadge:
    badge = WorkerBadge(
        worker_id=worker.id, token_hash=badges.badge_hash(code), issued_at=now_kyiv()
    )
    db.add(badge)
    await db.flush()
    return badge


async def sessions_of(db, worker) -> list[WorkerSession]:
    return list(
        (
            await db.execute(
                select(WorkerSession)
                .where(WorkerSession.worker_id == worker.id)
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )


# --------------------------------------------------------------------------
# The code and the sticker
# --------------------------------------------------------------------------


def test_a_code_is_twenty_five_random_digits():
    codes = {badges.new_badge_code() for _ in range(50)}

    assert len(codes) == 50
    assert all(len(code) == badges.BADGE_DIGITS and code.isdigit() for code in codes)


def test_a_scan_is_a_badge_only_when_it_is_twenty_five_ascii_digits():
    assert badges.badge_code_from_scan(f"  {CODE}\n") == CODE
    for not_a_badge in (None, "", "1234567890", CODE + "1", CODE[:-1] + "a", "٤" * 25):
        assert badges.badge_code_from_scan(not_a_badge) is None, not_a_badge


def test_the_hash_is_sha256_of_the_code():
    digest = badges.badge_hash(CODE)

    assert re.fullmatch(r"[0-9a-f]{64}", digest)
    assert digest == badges.badge_hash(CODE)
    assert digest != badges.badge_hash(SECOND)


def test_the_badge_fits_the_people_roll_with_the_name_under_the_symbol():
    printer = BUILTIN_PRINTERS["people"]
    items = badge_items(CODE, "Шевченко Тарас Петрович", printer, mode="native")

    qr, name = items
    assert isinstance(qr, QrItem) and isinstance(name, TextItem)
    assert qr.data == CODE
    assert name.text == "Шевченко Т.П."
    width, height = printer.width_mm * DOTS_PER_MM, printer.height_mm * DOTS_PER_MM
    side = len(qr_matrix(CODE)) * qr.mul
    quiet = QR_QUIET_MODULES * qr.mul
    # Never below the 0.5 mm module a wedge scanner reads, the quiet zone clear
    # on every side of the symbol, the name inside the label.
    assert qr.mul >= QR_MIN_MUL
    assert qr.x >= quiet and qr.x + side + quiet <= width
    assert qr.y >= quiet and name.y >= qr.y + side + quiet
    assert name.y + CELL_H <= height
    assert name.x >= 0 and name.x + len(name.text) * CELL_W <= width


def test_a_long_name_is_shortened_to_the_line():
    assert badge_name("Шевченко Тарас Петрович", 13) == "Шевченко Т.П."
    assert badge_name("Шевченко Тарас Петрович", 11) == "Шевченко Т."
    assert badge_name("Шевченко Тарас Петрович", 8) == "Шевченко"
    assert badge_name("Шевченко Тарас Петрович", 5) == "Шевче"


def test_the_badge_kind_prints_where_the_people_sticker_prints():
    kind = BUILTIN_LABEL_KINDS[BADGE_KIND]

    assert kind.printer_code == "people"
    assert kind.printer_code in BUILTIN_PRINTERS


def test_every_badge_constraint_has_its_sentence():
    for name in (
        "uq_worker_badges_open",
        "uq_worker_badges_token_hash",
        "ck_worker_badges_revoked_reason",
        "ck_worker_badges_revoked_pair",
    ):
        assert name in CONSTRAINT_MESSAGES, name


# --------------------------------------------------------------------------
# Issuing: the dossier
# --------------------------------------------------------------------------


async def test_the_dossier_issues_a_badge_and_nothing_names_the_code(
    client, db, make_worker, auth_cookie, printed
):
    keeper = await make_worker("hr", **DOOR)
    worker = await make_worker("worker")

    resp = await client.post(DOSSIER.format(id=worker.id), headers=auth_cookie(keeper))

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["issued"] is True and data["issued_by_name"] == keeper.full_name
    assert data["editable"] is True
    assert CODE not in resp.text
    [(title, kind, _job)] = printed.runs
    assert kind == BADGE_KIND and worker.full_name in title
    [badge] = await badges_of(db, worker)
    assert badge.token_hash == badges.badge_hash(CODE) and badge.revoked_at is None

    journal = (await db.execute(select(AdminActionLog.description))).scalars().all()
    details = (await db.execute(select(WorkerJournalEntry.details))).scalars().all()
    assert any(line.startswith("Видав бейдж:") for line in journal)
    assert all(CODE not in line for line in [*journal, *details])

    state = await client.get(DOSSIER.format(id=worker.id), headers=auth_cookie(keeper))
    assert state.json()["data"]["issued"] is True
    assert CODE not in state.text


async def test_a_new_badge_kills_the_old_one(client, db, make_worker, auth_cookie, printed):
    keeper = await make_worker("hr", **DOOR)
    worker = await make_worker("worker")

    await client.post(DOSSIER.format(id=worker.id), headers=auth_cookie(keeper))
    resp = await client.post(DOSSIER.format(id=worker.id), headers=auth_cookie(keeper))

    assert resp.status_code == 200, resp.text
    old, new = await badges_of(db, worker)
    assert old.revoked_reason == worker_badges.REASON_REISSUED and old.revoked_at is not None
    assert new.revoked_at is None and new.token_hash == badges.badge_hash(SECOND)
    journal = (await db.execute(select(AdminActionLog.description))).scalars().all()
    assert any("попередній більше не діє" in line for line in journal)


async def test_a_printer_that_fails_writes_nothing_and_the_old_badge_stays(
    client, db, make_worker, auth_cookie, printed
):
    keeper = await make_worker("hr", **DOOR)
    worker = await make_worker("worker")
    old = await give_badge(db, worker, SECOND)
    printed.fail = HTTPException(status_code=503, detail="Принтер не відповідає")

    resp = await client.post(DOSSIER.format(id=worker.id), headers=auth_cookie(keeper))

    assert resp.status_code == 503
    [still] = await badges_of(db, worker)
    assert still.id == old.id and still.revoked_at is None


async def test_nobody_in_the_archive_gets_a_badge(client, make_worker, auth_cookie, printed):
    keeper = await make_worker("hr", **DOOR)
    gone = await make_worker("worker", archived_at=now_kyiv())

    resp = await client.post(DOSSIER.format(id=gone.id), headers=auth_cookie(keeper))

    assert resp.status_code == 409
    assert resp.json()["detail"] == worker_badges.ARCHIVED_NO_BADGE
    assert printed.runs == []


async def test_the_rank_ladder_keeps_the_dossier_off_a_superiors_badge(
    client, make_worker, auth_cookie, printed
):
    keeper = await make_worker("hr", **DOOR)
    lead = await make_worker("shift_lead")

    resp = await client.post(DOSSIER.format(id=lead.id), headers=auth_cookie(keeper))

    assert resp.status_code == 403
    assert printed.runs == []


async def test_the_dossier_route_needs_register_workers(client, make_worker, auth_cookie, printed):
    plain = await make_worker("worker")
    colleague = await make_worker("worker")

    resp = await client.post(DOSSIER.format(id=colleague.id), headers=auth_cookie(plain))

    assert resp.status_code == 403


async def test_hr_without_the_panels_door_reaches_no_badge(
    client, db, make_worker, auth_cookie, printed
):
    """«Ж-16c»: HR registers people; a way into a table is not hers to hand out."""
    hr = await make_worker("hr")
    worker = await make_worker("worker")
    badge = await give_badge(db, worker)
    url = DOSSIER.format(id=worker.id)

    for answer in (
        await client.get(url, headers=auth_cookie(hr)),
        await client.post(url, headers=auth_cookie(hr)),
        await client.delete(url, headers=auth_cookie(hr)),
    ):
        assert answer.status_code == 403, answer.text
        assert "access_control_panel" in answer.json()["detail"]

    [still] = await badges_of(db, worker)
    assert still.id == badge.id and still.revoked_at is None
    assert printed.runs == []


async def test_a_lost_badge_is_switched_off_without_a_new_one(
    client, db, make_worker, auth_cookie, printed
):
    keeper = await make_worker("hr", **DOOR)
    worker = await make_worker("worker")
    await give_badge(db, worker)

    resp = await client.delete(DOSSIER.format(id=worker.id), headers=auth_cookie(keeper))

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["issued"] is False
    [badge] = await badges_of(db, worker)
    assert badge.revoked_reason == worker_badges.REASON_LOST
    journal = (await db.execute(select(AdminActionLog.description))).scalars().all()
    assert any(line.startswith("Вимкнув бейдж:") for line in journal)
    assert printed.runs == []


async def test_archiving_switches_the_badge_off(db, make_worker):
    director = await make_worker("super_admin")
    worker = await make_worker("worker")
    await give_badge(db, worker)

    await admin_archive.archive(db, worker, actor=director)
    await db.commit()

    [badge] = await badges_of(db, worker)
    assert badge.revoked_reason == worker_badges.REASON_ARCHIVED


# --------------------------------------------------------------------------
# Issuing: the phone
# --------------------------------------------------------------------------


async def test_a_worker_prints_their_own_badge_and_nobody_elses(
    client, db, make_worker, device_cookie, printed
):
    worker = await make_worker("worker")
    colleague = await make_worker("worker")

    own = await client.post(PHONE.format(id=worker.id), headers=await device_cookie(worker))
    other = await client.post(PHONE.format(id=colleague.id), headers=await device_cookie(worker))

    assert own.status_code == 200, own.text
    assert own.json()["data"]["issued"] is True
    assert other.status_code == 403
    assert other.json()["detail"] == printer_service.NO_PRINT_FOR_OTHERS
    assert len(printed.runs) == 1
    assert await badges_of(db, colleague) == []


async def test_a_foreman_prints_for_a_worker_and_never_for_the_director(
    client, db, make_worker, auth_cookie, printed
):
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker")
    director = await make_worker("super_admin")

    ok = await client.post(PHONE.format(id=worker.id), headers=auth_cookie(foreman))
    refused = await client.post(PHONE.format(id=director.id), headers=auth_cookie(foreman))

    assert ok.status_code == 200, ok.text
    assert refused.status_code == 403
    assert await badges_of(db, director) == []


async def test_the_phone_finds_nobody_off_the_floor(client, make_worker, auth_cookie, printed):
    foreman = await make_worker("sub_admin")
    hidden = await make_worker("worker", is_hidden=True)

    resp = await client.post(PHONE.format(id=hidden.id), headers=auth_cookie(foreman))

    assert resp.status_code == 404
    assert resp.json()["detail"] == worker_badges.NOT_FOUND


# --------------------------------------------------------------------------
# Reading it at the table
# --------------------------------------------------------------------------


async def test_a_badge_seats_the_person_and_opens_a_table_session(client, db, make_worker):
    worker = await make_worker("worker")
    await give_badge(db, worker)
    table = await make_workplace(db)

    resp = await client.post(
        STATION_BADGE, json={"code": f"{CODE}\n", "workplace_code": table.code}, headers=station()
    )

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["result"] == "bound" and data["binding"]["worker_id"] == worker.id
    [session] = await sessions_of(db, worker)
    assert session.station_code == table.code
    assert session.device_label == f"Стіл {table.code}"
    assert "Max-Age=43200" in resp.headers["set-cookie"]
    details = (await db.execute(select(WorkerJournalEntry.details))).scalars().all()
    assert any(line.startswith("Увійшов бейджем на столі") for line in details)
    assert all(CODE not in line for line in details)


async def test_every_miss_at_the_table_is_the_same_sentence(client, db, make_worker):
    revoked = await make_worker("worker")
    badge = await give_badge(db, revoked, SECOND)
    badge.revoked_at, badge.revoked_reason = now_kyiv(), "lost"
    gone = await make_worker("worker", archived_at=now_kyiv())
    await give_badge(db, gone, CODE)
    await db.commit()
    table = await make_workplace(db)

    for scanned in (SECOND, CODE, "1234567890123456789012345", "1234567890", ""):
        resp = await client.post(
            STATION_BADGE, json={"code": scanned, "workplace_code": table.code}, headers=station()
        )
        assert resp.status_code == 401, (scanned, resp.text)
        assert resp.json()["detail"] == worker_badges.BADGE_REFUSED, scanned


async def test_a_badge_needs_the_station(client, db, make_worker):
    worker = await make_worker("worker")
    await give_badge(db, worker)
    table = await make_workplace(db)

    resp = await client.post(STATION_BADGE, json={"code": CODE, "workplace_code": table.code})

    assert resp.status_code == 401
    assert resp.json()["detail"] == "Стіл заблоковано. Введіть пароль планшета."
    assert await sessions_of(db, worker) == []


async def test_a_password_post_is_seated_but_not_signed_in_by_a_badge(client, db, make_worker):
    senior = await make_worker("senior")
    await give_badge(db, senior)
    table = await make_workplace(db)

    resp = await client.post(
        STATION_BADGE, json={"code": CODE, "workplace_code": table.code}, headers=station()
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["result"] == "bound"
    assert "set-cookie" not in resp.headers
    assert await sessions_of(db, senior) == []


async def test_an_occupied_table_names_the_occupant_first(client, db, make_worker):
    holder = await make_worker("worker")
    newcomer = await make_worker("worker")
    await give_badge(db, newcomer)
    table = await make_workplace(db)
    await production.bind_worker(db, holder, table.code)

    resp = await client.post(
        STATION_BADGE, json={"code": CODE, "workplace_code": table.code}, headers=station()
    )

    data = resp.json()["data"]
    assert data["result"] == "occupied" and data["occupant"]["worker_id"] == holder.id
    assert "set-cookie" not in resp.headers

    resp = await client.post(
        STATION_BADGE,
        json={
            "code": CODE,
            "workplace_code": table.code,
            "displace": True,
            "expected_occupant_id": holder.id,
        },
        headers=station(),
    )
    assert resp.json()["data"]["result"] == "bound"


async def test_the_table_session_ends_with_the_seat_by_its_code(client, db, make_worker):
    """The code is data now: a session whose label was edited still ends with the seat."""
    worker = await make_worker("worker")
    await give_badge(db, worker)
    table = await make_workplace(db)
    resp = await client.post(
        STATION_BADGE, json={"code": CODE, "workplace_code": table.code}, headers=station()
    )
    [session] = await sessions_of(db, worker)
    session.device_label = "Планшет збирання"
    await db.commit()

    await production.release_binding(db, worker)

    [session] = await sessions_of(db, worker)
    assert session.revoked_at is not None
    mine = await client.get(PRODUCTION, headers=table_cookie(resp.cookies.get("worker_code")))
    assert mine.status_code == 401


# --------------------------------------------------------------------------
# Freeing the table by one's own badge, twice («КЯ-7»)
# --------------------------------------------------------------------------

BADGE_HELD = "Ви вже за цим столом. Щоб звільнити стіл - скануйте бейдж ще раз протягом 15 с."


async def bindings_at(db, table: Workplace) -> list[WorkplaceBinding]:
    return list(
        (
            await db.execute(
                select(WorkplaceBinding)
                .where(WorkplaceBinding.workplace_id == table.id)
                .order_by(WorkplaceBinding.id)
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )


async def test_the_holders_own_badge_says_held_and_frees_nothing(client, db, make_worker):
    worker = await make_worker("worker")
    await give_badge(db, worker)
    table = await make_workplace(db)
    await production.bind_worker(db, worker, table.code)

    resp = await client.post(
        STATION_BADGE, json={"code": CODE, "workplace_code": table.code}, headers=station()
    )

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["result"] == "held" and data["release_hint"] is True
    assert data["message"] == BADGE_HELD
    assert data["binding"]["worker_id"] == worker.id
    [binding] = await bindings_at(db, table)
    assert binding.released_at is None


async def test_the_second_scan_with_release_frees_the_table_and_ends_the_session(
    client, db, make_worker
):
    worker = await make_worker("worker")
    await give_badge(db, worker)
    table = await make_workplace(db)
    seated = await client.post(
        STATION_BADGE, json={"code": CODE, "workplace_code": table.code}, headers=station()
    )
    assert seated.json()["data"]["result"] == "bound"

    resp = await client.post(
        STATION_BADGE,
        json={"code": CODE, "workplace_code": table.code, "release": True},
        headers=station(),
    )

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["result"] == "released" and data["binding"] is None
    assert data["message"] == f"Стіл «{table.label_uk}» звільнено."
    [binding] = await bindings_at(db, table)
    assert binding.released_at is not None and binding.release_reason == "badge"
    sessions = await sessions_of(db, worker)
    assert sessions and all(session.revoked_at is not None for session in sessions)
    details = (
        (
            await db.execute(
                select(WorkerJournalEntry.details).where(WorkerJournalEntry.worker_id == worker.id)
            )
        )
        .scalars()
        .all()
    )
    assert f"Звільнив(ла) стіл «{table.label_uk}» бейджем" in details
    assert all(CODE not in line for line in details)


async def test_release_from_somebody_else_frees_nothing_and_asks_as_before(client, db, make_worker):
    holder = await make_worker("worker")
    stranger = await make_worker("worker")
    await give_badge(db, stranger)
    table = await make_workplace(db)
    await production.bind_worker(db, holder, table.code)

    resp = await client.post(
        STATION_BADGE,
        json={"code": CODE, "workplace_code": table.code, "release": True},
        headers=station(),
    )

    data = resp.json()["data"]
    assert data["result"] == "occupied" and data["occupant"]["worker_id"] == holder.id
    [binding] = await bindings_at(db, table)
    assert binding.released_at is None and binding.worker_id == holder.id


async def test_release_by_somebody_free_seats_them_as_an_ordinary_scan(client, db, make_worker):
    worker = await make_worker("worker")
    await give_badge(db, worker)
    table = await make_workplace(db)

    resp = await client.post(
        STATION_BADGE,
        json={"code": CODE, "workplace_code": table.code, "release": True},
        headers=station(),
    )

    assert resp.json()["data"]["result"] == "bound"
    [binding] = await bindings_at(db, table)
    assert binding.worker_id == worker.id and binding.released_at is None


# --------------------------------------------------------------------------
# A shared screen: no money, no contacts
# --------------------------------------------------------------------------


async def test_a_table_session_reads_no_money_and_no_contacts(client, db, make_worker, auth_cookie):
    worker = await make_worker("worker")
    await give_badge(db, worker)
    table = await make_workplace(db)
    resp = await client.post(
        STATION_BADGE, json={"code": CODE, "workplace_code": table.code}, headers=station()
    )
    at_table = table_cookie(resp.cookies.get("worker_code"))

    pay = await client.get(PAY, headers=at_table)
    asks = await client.get(REQUESTS, headers=at_table)
    ask = await client.post(REQUESTS, json={"kind": "payout"}, headers=at_table)
    profile = await client.get(PROFILE, headers=at_table)
    numbers = await client.get(PRODUCTION, headers=at_table)
    own_pin = await client.put(OWN_PIN, json={"pin": "4821"}, headers=at_table)

    assert pay.status_code == 403 and pay.json()["detail"] == TABLE_SESSION_NO_PAY
    assert asks.status_code == 403 and ask.status_code == 403
    assert profile.status_code == 403 and profile.json()["detail"] == TABLE_SESSION_NO_PROFILE
    assert numbers.status_code == 200, numbers.text
    # A found badge must not buy its finder a PIN that outlives the badge.
    assert own_pin.status_code == 403 and own_pin.json()["detail"] == TABLE_SESSION_NO_PROFILE
    await db.refresh(worker)
    assert worker.station_pin_hash is None

    # The same person's own phone reads all of it.
    assert (await client.get(PAY, headers=auth_cookie(worker))).status_code == 200
    assert (await client.get(PROFILE, headers=auth_cookie(worker))).status_code == 200


def test_the_clock_on_a_shared_screen_carries_no_hryvnia():
    clock = {"packs_left": 3, "bonus_kopecks": 4500, "rate_missing": False, "finish_at": None}

    shared = norms_service.clock_without_money(clock)

    assert shared == {"packs_left": 3, "finish_at": None}


@pytest_asyncio.fixture(autouse=True)
async def leave_redis_disconnected():
    """Hand the next file a pool with nothing live in it (the test_station_pin.py remedy)."""
    yield
    with contextlib.suppress(RuntimeError):
        await redis_client.connection_pool.disconnect()
