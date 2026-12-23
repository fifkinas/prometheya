"""Badges on an A4 sheet («Т-8», 31.10.2026).

The director refused laminated cards; the badge stays on paper, now also as
small cards on an A4 sheet from the office printer — one person, a picked
list or everybody. `POST /admin/badges/sheet` issues a new badge per person in
one transaction and answers with the plain codes, the only place they ever
exist; the browser draws the sheet and prints it.

What these tests hold it to: the dossier's gates exactly (register_workers with
the panel's door, and the rank ladder for EVERY id), failing closed — one bad id
and nothing is issued — the old badge dead in the same step, the sheet's number from the
journal, and no code in the journal or a log line.
"""

import logging
from collections.abc import Iterator

import pytest
import pytest_asyncio
from fastapi.routing import APIRoute
from sqlalchemy import select

from api.routers import admin
from core import badges
from core.permissions import Permission
from core.ratelimit import RateLimit
from core.redis_client import redis_client
from core.security import RequirePermission
from core.timeutils import now_kyiv
from database.models import AdminActionLog, WorkerBadge, WorkerJournalEntry
from services import printer_service, worker_badges

pytestmark = pytest.mark.db

SHEET = "/api/v1/admin/badges/sheet"
PEOPLE = "/api/v1/admin/badges/sheet/people"
DOSSIER = "/api/v1/admin/worker/{id}/badge"
PIN = "/api/v1/admin/worker/{worker_id}/station-pin"

# «Ж-16c»: `register_workers` alone opens none of these routes; the panel's door
# is the second half. A rank-4 card wears it here as a personal grant, as one
# does on the plant, so the ladder above it still has somebody to refuse.
DOOR = {"granted_permissions": ["access_control_panel"]}

# Codes nothing else in the suite would print, so «not in the journal» means it.
CODES = [
    f"{n:025d}" for n in (7301928465019283746501, 7301928465019283746502, 7301928465019283746503)
]
OLD = "5550001112223334445556667"


@pytest_asyncio.fixture(autouse=True)
async def fresh_budgets():
    for prefix in ("rl:badge_sheet*", "rl:worker_badge*"):
        async for key in redis_client.scan_iter(prefix):
            await redis_client.delete(key)


@pytest.fixture
def codes(monkeypatch) -> Iterator[str]:
    pool = iter(CODES + [f"{n:025d}" for n in range(10**20, 10**20 + 400)])
    monkeypatch.setattr(worker_badges, "new_badge_code", lambda: next(pool))
    return pool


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


async def all_badges(db) -> int:
    return len((await db.execute(select(WorkerBadge.id))).scalars().all())


async def journal(db) -> list[str]:
    lines = (await db.execute(select(AdminActionLog.description))).scalars().all()
    details = (await db.execute(select(WorkerJournalEntry.details))).scalars().all()
    return [*lines, *(d for d in details if d)]


async def test_a_sheet_issues_a_badge_each_and_kills_the_old_ones(
    client, db, make_worker, auth_cookie, codes, caplog
):
    keeper = await make_worker("hr", **DOOR)
    first = await make_worker("worker")
    second = await make_worker("worker")
    db.add(WorkerBadge(worker_id=first.id, token_hash=badges.badge_hash(OLD), issued_at=now_kyiv()))
    await db.flush()

    with caplog.at_level(logging.DEBUG):
        resp = await client.post(
            SHEET,
            json={"worker_ids": [first.id, second.id, first.id]},
            headers=auth_cookie(keeper),
        )

    assert resp.status_code == 200, resp.text
    assert resp.headers["cache-control"] == "no-store"
    data = resp.json()["data"]
    items = {item["worker_id"]: item for item in data["items"]}
    assert set(items) == {first.id, second.id}
    assert items[first.id]["full_name"] == first.full_name
    assert all(badges.badge_code_from_scan(item["code"]) for item in data["items"])

    old, new = await badges_of(db, first)
    assert old.revoked_reason == worker_badges.REASON_REISSUED and old.revoked_at is not None
    assert new.revoked_at is None and new.token_hash == badges.badge_hash(items[first.id]["code"])
    [only] = await badges_of(db, second)
    assert only.token_hash == badges.badge_hash(items[second.id]["code"])

    lines = await journal(db)
    assert f"Видано бейджі на A4: 2 (аркуш №{data['sheet_no']})" in lines
    assert any(
        line.startswith(f"Видав новий бейдж на A4 (аркуш №{data['sheet_no']}): {first.full_name}")
        and "попередній більше не діє" in line
        for line in lines
    )
    assert any(
        line.startswith(f"Видав бейдж на A4 (аркуш №{data['sheet_no']}): {second.full_name}")
        for line in lines
    )
    issued = [item["code"] for item in data["items"]]
    assert all(code not in line for code in issued for line in lines)
    assert all(code not in caplog.text for code in issued)


async def test_a_sheet_that_fails_half_way_leaves_every_old_badge_in_force(
    db, make_worker, monkeypatch
):
    """One transaction: a failure on the second person undoes the first person's badge too."""
    keeper = await make_worker("hr", **DOOR)
    first = await make_worker("worker")
    second = await make_worker("worker")
    db.add(WorkerBadge(worker_id=first.id, token_hash=badges.badge_hash(OLD), issued_at=now_kyiv()))
    # Committed, so the rollback below can only undo what the sheet wrote.
    await db.commit()
    pool = iter([CODES[0]])

    def one_then_fail() -> str:
        try:
            return next(pool)
        except StopIteration:
            raise RuntimeError("the second code") from None

    monkeypatch.setattr(worker_badges, "new_badge_code", one_then_fail)

    first_id, second_id = first.id, second.id

    with pytest.raises(RuntimeError):
        await worker_badges.issue_sheet(db, keeper, [first_id, second_id])
    # The rollback expires every loaded row; the ids were read before it.
    await db.rollback()

    rows = (
        await db.execute(
            select(WorkerBadge.worker_id, WorkerBadge.token_hash, WorkerBadge.revoked_at).where(
                WorkerBadge.worker_id.in_([first_id, second_id])
            )
        )
    ).all()
    assert [tuple(row) for row in rows] == [(first_id, badges.badge_hash(OLD), None)]


async def test_the_sheet_number_counts_the_sheets_before_it(
    client, db, make_worker, auth_cookie, codes
):
    keeper = await make_worker("hr", **DOOR)
    worker = await make_worker("worker")

    one = await client.post(SHEET, json={"worker_ids": [worker.id]}, headers=auth_cookie(keeper))
    two = await client.post(SHEET, json={"worker_ids": [worker.id]}, headers=auth_cookie(keeper))

    assert one.status_code == 200 and two.status_code == 200, (one.text, two.text)
    first_no = one.json()["data"]["sheet_no"]
    assert first_no >= 1
    assert two.json()["data"]["sheet_no"] == first_no + 1
    lines = await journal(db)
    assert f"Видано бейджі на A4: 1 (аркуш №{first_no + 1})" in lines


@pytest.mark.parametrize("case", ["archived", "unmanageable", "unknown"])
async def test_one_bad_id_refuses_the_whole_sheet_and_issues_nothing(
    client, db, make_worker, auth_cookie, codes, case
):
    keeper = await make_worker("hr", **DOOR)
    fine = await make_worker("worker")
    if case == "archived":
        bad_id = (await make_worker("worker", archived_at=now_kyiv())).id
        status, reason = 409, "в архіві"
    elif case == "unmanageable":
        bad_id = (await make_worker("shift_lead")).id
        status, reason = 403, "рангом"
    else:
        bad_id = 987_654_321
        status, reason = 404, "не знайдено"
    before = await all_badges(db)
    journal_before = len(await journal(db))

    resp = await client.post(
        SHEET, json={"worker_ids": [fine.id, bad_id]}, headers=auth_cookie(keeper)
    )

    assert resp.status_code == status, resp.text
    detail = resp.json()["detail"]
    assert detail.startswith("Аркуш не видано, жодного бейджа не створено: 1 - ")
    assert reason in detail
    assert await all_badges(db) == before
    assert await badges_of(db, fine) == []
    assert len(await journal(db)) == journal_before


async def test_the_refusal_counts_every_reason_at_once(client, make_worker, auth_cookie, codes):
    keeper = await make_worker("hr", **DOOR)
    lead = await make_worker("shift_lead")
    gone = await make_worker("worker", archived_at=now_kyiv())

    resp = await client.post(
        SHEET, json={"worker_ids": [lead.id, gone.id, 987_654_321]}, headers=auth_cookie(keeper)
    )

    assert resp.status_code == 403
    detail = resp.json()["detail"]
    assert "1 - рівні або вищі за вас рангом" in detail
    assert "1 - таких співробітників не знайдено" in detail
    assert f"1 - в архіві ({gone.full_name})" in detail


async def test_three_hundred_and_one_ids_is_a_422(client, make_worker, auth_cookie, codes):
    keeper = await make_worker("hr", **DOOR)

    over = await client.post(
        SHEET, json={"worker_ids": list(range(1, 302))}, headers=auth_cookie(keeper)
    )
    empty = await client.post(SHEET, json={"worker_ids": []}, headers=auth_cookie(keeper))

    assert over.status_code == 422
    assert empty.status_code == 422


async def test_the_sheet_needs_register_workers(client, db, make_worker, auth_cookie, codes):
    plain = await make_worker("worker")
    colleague = await make_worker("worker")

    resp = await client.post(SHEET, json={"worker_ids": [colleague.id]}, headers=auth_cookie(plain))
    people = await client.get(PEOPLE, headers=auth_cookie(plain))

    assert resp.status_code == 403
    assert people.status_code == 403
    assert await badges_of(db, colleague) == []


async def test_hr_without_the_panels_door_gets_no_sheet_and_no_list(
    client, db, make_worker, auth_cookie, codes
):
    """«Ж-16c»: the one answer that carries plain codes is not HR's to ask for."""
    hr = await make_worker("hr")
    worker = await make_worker("worker")

    sheet = await client.post(SHEET, json={"worker_ids": [worker.id]}, headers=auth_cookie(hr))
    people = await client.get(PEOPLE, headers=auth_cookie(hr))

    for answer in (sheet, people):
        assert answer.status_code == 403, answer.text
        assert "access_control_panel" in answer.json()["detail"]
    assert await badges_of(db, worker) == []


async def test_the_picker_offers_only_people_within_the_ladder_and_no_code(
    client, db, make_worker, auth_cookie
):
    keeper = await make_worker("hr", **DOOR)
    worker = await make_worker("worker")
    lead = await make_worker("shift_lead")
    gone = await make_worker("worker", archived_at=now_kyiv())
    db.add(
        WorkerBadge(worker_id=worker.id, token_hash=badges.badge_hash(OLD), issued_at=now_kyiv())
    )
    await db.flush()

    resp = await client.get(PEOPLE, headers=auth_cookie(keeper))

    assert resp.status_code == 200, resp.text
    offered = {row["id"]: row for row in resp.json()["data"]}
    assert worker.id in offered and offered[worker.id]["has_badge"] is True
    assert lead.id not in offered and gone.id not in offered
    assert OLD not in resp.text
    assert set(offered[worker.id]) == {"id", "full_name", "post", "post_label", "has_badge"}


def _route(path: str, method: str) -> APIRoute:
    for route in admin.router.routes:
        if isinstance(route, APIRoute) and route.path == path and method in route.methods:
            return route
    raise AssertionError(f"{method} {path} is gone")


def _calls(dependant) -> Iterator:
    for sub in dependant.dependencies:
        yield sub.call
        yield from _calls(sub)


# Every route that hands somebody a way into a table («Ж-16c»).
TABLE_SIGN_IN_ROUTES = [
    ("POST", "/api/v1/admin/badges/sheet"),
    ("GET", "/api/v1/admin/badges/sheet/people"),
    ("GET", "/api/v1/admin/worker/{worker_id}/badge"),
    ("POST", "/api/v1/admin/worker/{worker_id}/badge"),
    ("DELETE", "/api/v1/admin/worker/{worker_id}/badge"),
    ("GET", PIN),
    ("PUT", PIN),
]


@pytest.mark.parametrize(("method", "path"), TABLE_SIGN_IN_ROUTES)
def test_every_table_sign_in_route_asks_for_both_rights(method, path):
    """The pair, structurally: dropping either half on one route must fail a test."""
    rights = {
        call.required_permission
        for call in _calls(_route(path, method).dependant)
        if isinstance(call, RequirePermission)
    }

    assert rights == {Permission.REGISTER_WORKERS, Permission.ACCESS_CONTROL_PANEL}


def test_the_sheet_route_has_its_own_limit():
    sheet = list(_calls(_route("/api/v1/admin/badges/sheet", "POST").dependant))

    [limit] = [call for call in sheet if isinstance(call, RateLimit)]
    assert (limit.bucket, limit.limit, limit.window) == ("badge_sheet", 10, 600)


async def test_the_sticker_path_is_unchanged_after_a_sheet(
    client, db, make_worker, auth_cookie, codes, monkeypatch
):
    """A sheet's badge is an ordinary badge: the 30 x 20 print replaces it as before."""
    keeper = await make_worker("hr", **DOOR)
    worker = await make_worker("worker")
    runs: list[str] = []

    async def ready(db, printer):
        return {"state": "serial", "device": "/dev/usb/lp0"}

    async def wait(printer, ezpl_bytes, title, label_kind, probe):
        runs.append(label_kind)

    monkeypatch.setattr(printer_service, "refuse_unless_ready", ready)
    monkeypatch.setattr(printer_service, "print_and_wait", wait)

    sheet = await client.post(SHEET, json={"worker_ids": [worker.id]}, headers=auth_cookie(keeper))
    sticker = await client.post(DOSSIER.format(id=worker.id), headers=auth_cookie(keeper))

    assert sheet.status_code == 200 and sticker.status_code == 200, (sheet.text, sticker.text)
    assert runs == ["badge"]
    from_sheet, from_roll = await badges_of(db, worker)
    assert from_sheet.revoked_reason == worker_badges.REASON_REISSUED
    assert from_roll.revoked_at is None
