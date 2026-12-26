"""The «Hik-Connect» card's routes and the roster's `door` field («ХК-3»).

Every route sits behind MANAGE_SYSTEM; each is driven through the HTTP client
against `FakeHikGateway`, the in-memory portal -- the suite never reaches the
Hik cloud, and the keys in the environment are blanked unless a test sets its
own made-up pair. The runs a route queues after its answer are recorded, not
run: what a run does is `test_hik_sync.py`'s subject.

A fixture archives every worker the database already holds, inside the test's
own transaction, so the counts and the link candidates are exactly the people
each test hires.
"""

from datetime import datetime, timedelta

import pytest
import pytest_asyncio
from hik_fake import FakeHikGateway
from sqlalchemy import delete, select, text

from api.routers.hik import HIK_REFUSAL
from core import hik_codes
from core.redis_client import redis_client
from core.role_registry import refresh_roles
from core.security import Permission
from core.timeutils import now_kyiv
from database.models import (
    AdminActionLog,
    HikPerson,
    HikSettings,
    Role,
    RolePermission,
    WorkerJournalEntry,
)
from services import hik_card, hik_sync
from services.admin_leaderboard import get_leaderboard_data
from services.hik_types import PortalDepartment

pytestmark = pytest.mark.db

BASE = "/api/v1/director/hik"
CAP_SENTENCE = "Достигнуто максимальное количество людей"

ROUTES = [
    ("get", f"{BASE}/state", None),
    ("put", f"{BASE}/settings", {"enabled": False}),
    ("get", f"{BASE}/catalog", None),
    ("get", f"{BASE}/preview", None),
    ("post", f"{BASE}/sync", None),
    ("post", f"{BASE}/persons/1/link", {"worker_id": 1}),
    ("post", f"{BASE}/persons/1/ignore", None),
    ("post", f"{BASE}/persons/1/retry", None),
    ("post", f"{BASE}/retry-all", {"ids": [1]}),
]


# ---- fixtures --------------------------------------------------------------


async def _forget_keys() -> None:
    for pattern in ("hik:*", "rl:hik_*"):
        async for key in redis_client.scan_iter(pattern):
            await redis_client.delete(key)


@pytest_asyncio.fixture(autouse=True)
async def fresh_redis_connections():
    """The pool is bound to the loop that used it first; every test has its own.

    The same medicine as test_archived_access.py: the routes here are
    rate-limited, so this file dirties the pool for the next one otherwise.
    """
    await redis_client.connection_pool.disconnect()
    yield
    await redis_client.connection_pool.disconnect()


@pytest_asyncio.fixture(autouse=True)
async def a_quiet_plant(db, fresh_redis_connections):
    """Nobody on the books but whom the test hires; no mirror, no settings, no limits."""
    await db.execute(text("UPDATE workers SET archived_at = now() WHERE archived_at IS NULL"))
    await db.execute(delete(HikPerson))
    await db.execute(delete(HikSettings))
    await db.commit()
    await _forget_keys()
    yield
    await _forget_keys()


@pytest.fixture(autouse=True)
def no_keys(monkeypatch):
    """The container's `.env` holds the plant's live keys; no test may see them."""
    monkeypatch.delenv("HIK_APP_KEY", raising=False)
    monkeypatch.delenv("HIK_SECRET_KEY", raising=False)


@pytest.fixture
def with_keys(monkeypatch):
    monkeypatch.setenv("HIK_APP_KEY", "made-up-app-key")
    monkeypatch.setenv("HIK_SECRET_KEY", "made-up-secret")


@pytest.fixture
def portal(monkeypatch):
    """One in-memory portal shared by every route the test calls."""
    fake = FakeHikGateway()
    monkeypatch.setattr(hik_sync, "gateway_factory", lambda: fake)
    return fake


@pytest.fixture(autouse=True)
def runs(monkeypatch):
    """The runs the routes queued after their answer, counted instead of run."""
    queued: list[str] = []

    async def record() -> None:
        queued.append("run")

    monkeypatch.setattr(hik_sync, "wake_now", record)
    return queued


@pytest_asyncio.fixture
async def director(make_worker, db):
    person = await make_worker("super_admin", full_name="Директор Тестовий")
    await db.commit()
    return person


async def switch_on(db, *, enabled: bool = True) -> None:
    db.add(
        HikSettings(
            id=1,
            enabled=enabled,
            department_id="dep-1",
            department_name="Prometeya",
            access_level_id="lvl-1",
            access_level_name="Prometeya",
        )
    )
    await db.commit()


async def mirror_row(db, **values) -> HikPerson:
    row = HikPerson(**values)
    db.add(row)
    await db.commit()
    return row


async def journal(db) -> list[tuple[str, str]]:
    return list(
        (
            await db.execute(
                select(AdminActionLog.admin_name, AdminActionLog.description)
                .where(AdminActionLog.action_type == "Hik-Connect")
                .order_by(AdminActionLog.id)
            )
        ).all()
    )


# ---- the door: MANAGE_SYSTEM and the shift lead's rank ----------------------------


@pytest.mark.parametrize("role", ["hr", "sub_admin", "worker"])
async def test_every_route_is_refused_below_manage_system(client, make_worker, auth_cookie, role):
    person = await make_worker(role)
    for method, url, body in ROUTES:
        kwargs = {"json": body} if body is not None else {}
        response = await getattr(client, method)(url, headers=auth_cookie(person), **kwargs)
        assert response.status_code == 403, (method, url, response.text)


async def test_a_rank_five_post_without_manage_system_is_refused_everywhere(
    db, client, make_worker, auth_cookie
):
    """The door is the right, not the rung: a post at the shift lead's rank
    whose bundle lacks MANAGE_SYSTEM opens none of the card's routes."""
    code = "post_hk_rank5"
    db.add(
        Role(
            code=code,
            label_uk="Посада без системи",
            rank=5,
            display_order=913,
            is_builtin=False,
            is_management=True,
            long_session=True,
            is_post_base=True,
        )
    )
    for right in (Permission.VIEW_ALL_LOGS, Permission.REGISTER_WORKERS):
        db.add(RolePermission(role_code=code, permission_code=right.value))
    await db.flush()
    await refresh_roles(db)
    person = await make_worker(code)

    for method, url, body in ROUTES:
        kwargs = {"json": body} if body is not None else {}
        response = await getattr(client, method)(url, headers=auth_cookie(person), **kwargs)
        assert response.status_code == 403, (method, url, response.text)


async def test_the_right_alone_does_not_open_it_below_the_shift_lead(
    client, make_worker, auth_cookie
):
    """«Ж-15c»: the answers name people hidden from every rank below 5, and a
    personal grant of MANAGE_SYSTEM reaches a rank 4 person."""
    granted = await make_worker("hr", granted_permissions=[Permission.MANAGE_SYSTEM.value])
    for method, url, body in ROUTES:
        kwargs = {"json": body} if body is not None else {}
        response = await getattr(client, method)(url, headers=auth_cookie(granted), **kwargs)
        assert response.status_code == 403, (method, url, response.text)
        assert response.json()["detail"] == HIK_REFUSAL, (method, url)


async def test_the_shift_lead_holds_the_card(client, make_worker, auth_cookie):
    """Rank 5 holds every right but the programmer's, MANAGE_SYSTEM among them."""
    lead = await make_worker("shift_lead")
    response = await client.get(f"{BASE}/state", headers=auth_cookie(lead))
    assert response.status_code == 200


async def test_nobody_anonymous_reads_the_state(client):
    response = await client.get(f"{BASE}/state")
    assert response.status_code == 401


# ---- GET /state ----------------------------------------------------------------


async def test_the_state_without_keys_says_so_and_never_names_a_value(
    client, auth_cookie, director
):
    response = await client.get(f"{BASE}/state", headers=auth_cookie(director))

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["keys_configured"] is False
    assert data["settings"]["enabled"] is False
    assert data["last_report"] is None
    assert data["foreign"] == [] and data["failed"] == [] and data["cap"] is None
    # The run's own sentence for a department without a level (amendment I).
    assert data["no_level_line"] == hik_sync.NO_LEVEL_LINE
    assert "revoke_way_known" not in data, "the way is per person since «ХК-1b»"


async def test_the_state_with_keys_reads_present_and_carries_no_value(
    client, auth_cookie, director, with_keys
):
    response = await client.get(f"{BASE}/state", headers=auth_cookie(director))

    assert response.json()["data"]["keys_configured"] is True
    assert "made-up-app-key" not in response.text
    assert "made-up-secret" not in response.text


async def test_the_counts_the_strangers_the_refused_and_the_cap(
    db, client, auth_cookie, director, make_worker
):
    """The first-run picture in small: adopted, a stranger, a person the cap refused."""
    await switch_on(db)
    adopted = await make_worker("worker", full_name="Бойко Іван Петрович")
    capped = await make_worker("worker", full_name="Андрієнко Марія Олегівна")
    free = await make_worker("worker", full_name="Вакуленко Ольга Іванівна")
    await mirror_row(
        db,
        worker_id=adopted.id,
        hik_code=hik_codes.code_for(adopted.id),
        hik_person_id="p-1",
        status="active",
        synced_name="Бойко Іван",
        face_seen=True,
    )
    await mirror_row(
        db, hik_code="Prs0000002", hik_person_id="p-2", status="foreign", synced_name="Кущ Діма"
    )
    await mirror_row(db, hik_person_id="p-3", status="foreign", synced_name="Ігнатищ Олег")
    await mirror_row(
        db,
        worker_id=capped.id,
        hik_code=hik_codes.code_for(capped.id),
        status="failed",
        attempts=2,
        last_error=CAP_SENTENCE,
    )

    data = (await client.get(f"{BASE}/state", headers=auth_cookie(director))).json()["data"]

    counts = data["counts"]
    # «помилки» leaves the cap's refusal out: it has its own block and number.
    assert (counts["staff"], counts["active"], counts["foreign"], counts["failed"]) == (
        4,
        1,
        2,
        0,
    )
    assert counts["in_portal"] == 3, "the adopted one and the two strangers"
    # «І» before «К»: the Ukrainian alphabet; no code, so the platform's id.
    assert [(s["code"], s["person_id"], s["name"]) for s in data["foreign"]] == [
        (None, "p-3", "Ігнатищ Олег"),
        ("Prs0000002", "p-2", "Кущ Діма"),
    ]
    assert [(f["full_name"], f["error"], f["attempts"]) for f in data["failed"]] == [
        ("Андрієнко Марія Олегівна", CAP_SENTENCE, 2)
    ]
    assert data["cap"] == {
        "count": 1,
        "sentence": CAP_SENTENCE,
        "pointer": hik_card.CAP_POINTER,
    }
    candidates = [c["full_name"] for c in data["candidates"]]
    assert "Бойко Іван Петрович" not in candidates, "already somebody in the portal"
    assert {"Андрієнко Марія Олегівна", "Вакуленко Ольга Іванівна"} <= set(candidates)
    assert free.id in {c["id"] for c in data["candidates"]}


# ---- PUT /settings -------------------------------------------------------------


async def test_saving_the_settings_journals_them_under_the_actor_and_starts_a_run(
    db, client, auth_cookie, director, runs
):
    body = {
        "enabled": True,
        "department_id": "dep-1",
        "department_name": "Prometeya",
        "archive_department_id": " ",
        "archive_department_name": "ignored without an id",
    }

    response = await client.put(f"{BASE}/settings", headers=auth_cookie(director), json=body)

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["changed"] is True
    assert data["settings"]["enabled"] is True
    assert data["settings"]["archive_department_id"] is None
    assert data["settings"]["archive_department_name"] is None
    assert await journal(db) == [
        (
            "Директор Тестовий",
            "Hik-Connect: налаштування - департамент «Prometeya», "
            "архів «-», синхронізація увімкнена",
        )
    ]
    assert runs == ["run"]


async def test_a_level_sent_with_the_settings_is_never_stored(
    db, client, auth_cookie, director, runs
):
    """Amendment I: the level is the department's, read by every run. A client
    that still sends one changes nothing about it."""
    body = {
        "enabled": False,
        "department_id": "dep-1",
        "department_name": "Prometeya",
        "access_level_id": "lvl-forged",
        "access_level_name": "Підроблений",
    }

    response = await client.put(f"{BASE}/settings", headers=auth_cookie(director), json=body)

    assert response.status_code == 200, response.text
    settings = response.json()["data"]["settings"]
    assert (settings["access_level_id"], settings["access_level_name"]) == (None, None)


async def test_an_unchanged_save_writes_no_line_and_starts_no_run(
    db, client, auth_cookie, director, runs
):
    await switch_on(db)
    body = {
        "enabled": True,
        "department_id": "dep-1",
        "department_name": "Prometeya",
    }

    response = await client.put(f"{BASE}/settings", headers=auth_cookie(director), json=body)

    assert response.json()["data"]["changed"] is False
    assert await journal(db) == []
    assert runs == []


async def test_switching_off_starts_no_run(db, client, auth_cookie, director, runs):
    await switch_on(db)

    response = await client.put(
        f"{BASE}/settings", headers=auth_cookie(director), json={"enabled": False}
    )

    assert response.json()["data"]["changed"] is True
    assert runs == []


async def test_an_over_long_id_is_a_sentence_not_a_500(client, auth_cookie, director):
    response = await client.put(
        f"{BASE}/settings",
        headers=auth_cookie(director),
        json={"enabled": True, "department_id": "x" * 65},
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "Ідентифікатор департаменту: не довше 64 символів"


# ---- GET /catalog --------------------------------------------------------------


async def test_the_catalog_reads_the_portal(client, auth_cookie, director, portal):
    portal.departments.append(PortalDepartment("dep-2", "відділ1"))

    response = await client.get(f"{BASE}/catalog", headers=auth_cookie(director))

    assert response.status_code == 200
    data = response.json()["data"]
    # Each department with the level the portal shows on it (amendment I);
    # a department the list says nothing about reads `level_known` false.
    assert data == {
        "departments": [
            {
                "id": "dep-1",
                "name": "Prometeya",
                "level_known": True,
                "level_id": "lvl-1",
                "level_name": "Prometeya",
            },
            {
                "id": "dep-9",
                "name": "Архів",
                "level_known": True,
                "level_id": None,
                "level_name": None,
            },
            {
                "id": "dep-2",
                "name": "відділ1",
                "level_known": False,
                "level_id": None,
                "level_name": None,
            },
        ]
    }


async def test_a_level_given_only_by_id_is_named_from_the_level_list(
    client, auth_cookie, director, portal
):
    portal.departments = [PortalDepartment("dep-1", "Prometeya", "lvl-1", level_known=True)]

    response = await client.get(f"{BASE}/catalog", headers=auth_cookie(director))

    assert response.json()["data"]["departments"][0]["level_name"] == "Prometeya"


async def test_the_catalog_without_keys_is_a_503_naming_the_repair(
    client, auth_cookie, director, monkeypatch
):
    monkeypatch.setattr(hik_sync, "gateway_factory", lambda: None)

    response = await client.get(f"{BASE}/catalog", headers=auth_cookie(director))

    assert response.status_code == 503
    assert response.json()["detail"] == hik_card.NO_KEYS_SENTENCE
    assert response.json()["code"] == "hik_no_keys"


async def test_a_contract_still_pending_is_a_503_naming_the_operation(
    client, auth_cookie, director, portal
):
    portal.pending.add("list_departments")

    response = await client.get(f"{BASE}/catalog", headers=auth_cookie(director))

    assert response.status_code == 503
    assert "list_departments" in response.json()["detail"]
    assert response.json()["code"] == "hik_contract_pending"


async def test_a_refused_key_is_a_503_in_the_cards_words(client, auth_cookie, director, portal):
    portal.auth_refused = True

    response = await client.get(f"{BASE}/catalog", headers=auth_cookie(director))

    assert response.status_code == 503
    assert response.json()["detail"] == hik_card.AUTH_SENTENCE


# ---- GET /preview --------------------------------------------------------------


async def test_the_preview_lists_the_acts_and_writes_nothing(
    db, client, auth_cookie, director, portal, make_worker
):
    await switch_on(db)
    olena = await make_worker("worker", full_name="Коваленко Олена Петрівна")
    await db.commit()
    portal.seed("Prs0000002", "Кущ", "Діма")

    response = await client.get(f"{BASE}/preview", headers=auth_cookie(director))

    assert response.status_code == 200
    data = response.json()["data"]
    lines = [act["line"] for act in data["acts"]]
    assert "? Кущ Діма (Prs0000002) → невідомий у порталі" in lines
    code = hik_codes.code_for(olena.id)
    assert any(line.startswith(f"+ Коваленко Олена Петрівна ({code}) → додати") for line in lines)
    assert {"op", "code", "worker_id", "line"} <= set(data["acts"][0])
    assert portal.writes() == []
    assert (await db.execute(select(HikPerson))).scalars().all() == []


# ---- POST /sync ----------------------------------------------------------------


async def test_a_sync_while_switched_off_says_how_to_switch_it_on(
    client, auth_cookie, director, with_keys, runs
):
    response = await client.post(f"{BASE}/sync", headers=auth_cookie(director))

    assert response.status_code == 422
    assert response.json()["detail"].startswith("Синхронізацію вимкнено")
    assert runs == []


async def test_a_sync_without_keys_names_the_repair(db, client, auth_cookie, director, runs):
    await switch_on(db)

    response = await client.post(f"{BASE}/sync", headers=auth_cookie(director))

    assert response.status_code == 422
    assert response.json()["detail"] == hik_card.NO_KEYS_SENTENCE
    assert runs == []


async def test_a_sync_starts_one_run(db, client, auth_cookie, director, with_keys, runs):
    await switch_on(db)

    response = await client.post(f"{BASE}/sync", headers=auth_cookie(director))

    assert response.status_code == 200
    assert response.json()["data"]["started"] is True
    assert runs == ["run"]


async def test_a_sync_while_a_run_holds_the_lock_is_said_not_queued(
    db, client, auth_cookie, director, with_keys, runs
):
    await switch_on(db)
    await redis_client.set(hik_sync.LOCK_KEY, "1", ex=60)

    response = await client.post(f"{BASE}/sync", headers=auth_cookie(director))

    assert response.json()["data"] == {
        "started": False,
        "message": hik_sync.MESSAGES[hik_sync.BUSY],
    }
    assert runs == []


# ---- the acts on one row -------------------------------------------------------


async def test_linking_a_stranger_journals_it_under_the_actor(
    db, client, auth_cookie, director, make_worker, runs
):
    await switch_on(db)
    dima = await make_worker("worker", full_name="Кущ Дмитро Олегович")
    stranger = await mirror_row(
        db, hik_code="Prs0000002", hik_person_id="p-2", status="foreign", synced_name="Кущ Діма"
    )

    response = await client.post(
        f"{BASE}/persons/{stranger.id}/link",
        headers=auth_cookie(director),
        json={"worker_id": dima.id},
    )

    assert response.status_code == 200, response.text
    assert response.json()["data"] == {
        "id": stranger.id,
        "worker_id": dima.id,
        # Not «active»: the woken run settles the door (amendment I).
        "status": "pending",
        "code": "Prs0000002",
        "person_id": "p-2",
    }
    sentence = "Hik-Connect: зв'язано Кущ Дмитро Олегович ↔ Prs0000002"
    assert await journal(db) == [("Директор Тестовий", sentence)]
    personal = (
        (
            await db.execute(
                select(WorkerJournalEntry.details).where(WorkerJournalEntry.worker_id == dima.id)
            )
        )
        .scalars()
        .all()
    )
    assert sentence in personal
    assert runs == ["run"]


async def test_a_link_is_refused_for_a_worker_the_portal_already_holds(
    db, client, auth_cookie, director, make_worker
):
    olena = await make_worker("worker", full_name="Коваленко Олена Петрівна")
    code = hik_codes.code_for(olena.id)
    await mirror_row(
        db,
        worker_id=olena.id,
        hik_code=code,
        hik_person_id="p-1",
        status="active",
        synced_name="Коваленко Олена",
    )
    stranger = await mirror_row(
        db, hik_code="Prs0000003", hik_person_id="p-3", status="foreign", synced_name="Олена К."
    )

    response = await client.post(
        f"{BASE}/persons/{stranger.id}/link",
        headers=auth_cookie(director),
        json={"worker_id": olena.id},
    )

    assert response.status_code == 422
    assert response.json()["detail"] == f"Коваленко Олена Петрівна уже є у порталі як {code}"
    assert await journal(db) == []


async def test_ignoring_a_stranger_journals_it(db, client, auth_cookie, director):
    stranger = await mirror_row(
        db, hik_person_id="p-4", status="foreign", synced_name="Ігнатищ Олег"
    )

    response = await client.post(
        f"{BASE}/persons/{stranger.id}/ignore", headers=auth_cookie(director)
    )

    assert response.status_code == 200
    assert response.json()["data"]["status"] == "ignored"
    [(actor, line)] = await journal(db)
    assert actor == "Директор Тестовий"
    assert "Ігнатищ Олег" in line and line.endswith("ігнорується")


async def test_retrying_a_refused_person_clears_the_wait_and_starts_a_run(
    db, client, auth_cookie, director, make_worker, runs
):
    maria = await make_worker("worker", full_name="Андрієнко Марія Олегівна")
    row = await mirror_row(
        db,
        worker_id=maria.id,
        hik_code=hik_codes.code_for(maria.id),
        status="failed",
        attempts=3,
        last_error=CAP_SENTENCE,
        next_attempt_at=now_kyiv() + timedelta(hours=1),
    )

    response = await client.post(f"{BASE}/persons/{row.id}/retry", headers=auth_cookie(director))

    assert response.status_code == 200
    stored = (
        await db.execute(
            select(HikPerson)
            .where(HikPerson.id == row.id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    assert stored.next_attempt_at is None
    assert stored.attempts == 3, "the ladder climbs on from where it was"
    assert runs == ["run"]


async def test_retrying_a_row_that_did_not_fail_is_refused(db, client, auth_cookie, director):
    stranger = await mirror_row(db, hik_person_id="p-5", status="foreign", synced_name="Хтось")

    response = await client.post(
        f"{BASE}/persons/{stranger.id}/retry", headers=auth_cookie(director)
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "Повторити можна лише запис з помилкою"


async def test_an_unknown_row_is_a_404(client, auth_cookie, director):
    response = await client.post(f"{BASE}/persons/999999/ignore", headers=auth_cookie(director))

    assert response.status_code == 404


# ---- the roster's `door` field -------------------------------------------------


@pytest_asyncio.fixture
async def partner(db, make_worker):
    code = (
        await db.execute(
            text("SELECT default_role_code FROM specializations WHERE code = 'order_manager'")
        )
    ).scalar_one()
    await refresh_roles(db)
    return await make_worker(
        code,
        full_name="Партнер Із Дніпра",
        specialization="order_manager",
        tg_chat_id="1000000",
        first_password_open_until=now_kyiv() + timedelta(hours=1),
    )


async def _doors(db) -> dict[str, dict | None]:
    return {row["full_name"]: row["door"] for row in await get_leaderboard_data(db)}


async def test_the_roster_carries_the_door_of_each_person(db, make_worker, partner):
    await switch_on(db)
    active = await make_worker("worker", full_name="Бойко Іван Петрович")
    refused = await make_worker("worker", full_name="Андрієнко Марія Олегівна")
    await make_worker("worker", full_name="Вакуленко Ольга Іванівна")
    synced = now_kyiv()
    for person, status, error in (
        (active, "active", None),
        (refused, "failed", CAP_SENTENCE),
    ):
        await mirror_row(
            db,
            worker_id=person.id,
            hik_code=hik_codes.code_for(person.id),
            status=status,
            face_seen=True if status == "active" else None,
            last_error=error,
            last_synced_at=synced if status == "active" else None,
        )
    await mirror_row(db, worker_id=partner.id, hik_code="E-partner", status="active")

    doors = await _doors(db)

    ivan = doors["Бойко Іван Петрович"]
    assert (ivan["status"], ivan["face"], ivan["error"]) == ("active", True, None)
    assert datetime.fromisoformat(ivan["since"]) == synced
    assert doors["Андрієнко Марія Олегівна"]["status"] == "failed"
    # The cap in the card's own words; the portal's sentence stays on «Система».
    assert doors["Андрієнко Марія Олегівна"]["error"] == hik_card.CAP_DOOR_ERROR
    assert doors["Вакуленко Ольга Іванівна"] is None, "no row, no line"
    assert doors.get("Партнер Із Дніпра") is None, "a partner never walks through the door"


async def test_with_the_switch_off_every_door_reads_off(db, make_worker):
    await switch_on(db, enabled=False)
    ivan = await make_worker("worker", full_name="Бойко Іван Петрович")
    await mirror_row(db, worker_id=ivan.id, hik_code=hik_codes.code_for(ivan.id), status="active")

    doors = await _doors(db)

    assert doors["Бойко Іван Петрович"]["status"] == "off"


# ---- the review's fixes («ХК-3» review, amendment I) ---------------------------


async def test_the_preview_says_why_a_leaver_cannot_be_shut_out(
    db, client, auth_cookie, director, make_worker, monkeypatch
):
    """No effective period and no «Архів»: the dry run names the missing way,
    not silence (the refusal branch of the revoke walk notes it too)."""
    await switch_on(db)
    portal = FakeHikGateway(validity=False)
    monkeypatch.setattr(hik_sync, "gateway_factory", lambda: portal)
    olena = await make_worker("worker", full_name="Коваленко Олена Петрівна")
    await db.commit()
    await hik_sync.reconcile(db, portal)
    await db.execute(
        text("UPDATE workers SET archived_at = now() WHERE id = :id"), {"id": olena.id}
    )
    await db.commit()

    response = await client.get(f"{BASE}/preview", headers=auth_cookie(director))

    assert response.status_code == 200, response.text
    acts = response.json()["data"]["acts"]
    # Its own group in the dry run: not a door this run would shut («ХК-3b»).
    assert not [act for act in acts if act["op"] == "revoke"]
    revokes = [act["line"] for act in acts if act["op"] == hik_sync.OP_REVOKE_NO_WAY]
    assert len(revokes) == 1
    assert revokes[0].startswith("− Коваленко Олена Петрівна")
    assert hik_sync.NO_WAY in revokes[0]


async def test_a_leaver_waiting_for_the_way_reads_so_and_is_counted_waiting(
    db, client, auth_cookie, director, make_worker
):
    await switch_on(db)
    leaver = await make_worker("worker", full_name="Гнатюк Олег Іванович")
    gone = await make_worker("worker", full_name="Мазур Інна Петрівна")
    await mirror_row(
        db,
        worker_id=leaver.id,
        hik_code=hik_codes.code_for(leaver.id),
        status="pending",
        last_error=hik_sync.WAY_UNKNOWN,
    )
    await mirror_row(db, worker_id=gone.id, hik_code=hik_codes.code_for(gone.id), status="absent")

    doors = await hik_card.doors(db, [leaver.id])
    data = (await client.get(f"{BASE}/state", headers=auth_cookie(director))).json()["data"]

    assert doors[leaver.id]["status"] == hik_card.DOOR_REVOKE_WAITING
    # «очікують»: the pending row and the one the portal no longer holds.
    assert data["counts"]["pending"] == 2


async def test_a_refusal_by_the_cap_is_marked_so_the_card_folds_it(
    db, client, auth_cookie, director, make_worker
):
    await switch_on(db)
    capped = await make_worker("worker", full_name="Андрієнко Марія Олегівна")
    other = await make_worker("worker", full_name="Бойко Іван Петрович")
    for person, error in ((capped, CAP_SENTENCE), (other, "у картці порожнє ім'я")):
        await mirror_row(
            db,
            worker_id=person.id,
            hik_code=hik_codes.code_for(person.id),
            status="failed",
            last_error=error,
        )

    data = (await client.get(f"{BASE}/state", headers=auth_cookie(director))).json()["data"]

    assert {f["full_name"]: f["cap"] for f in data["failed"]} == {
        "Андрієнко Марія Олегівна": True,
        "Бойко Іван Петрович": False,
    }
    assert data["cap"]["count"] == 1
    assert data["counts"]["failed"] == 1, "the cap's refusal is counted in its own block"


# ---- the second review's fixes («ХК-3b») -------------------------------------


async def test_a_leaver_the_portal_deleted_owes_nothing_and_reads_gone(
    db, client, auth_cookie, director, make_worker
):
    await switch_on(db)
    staff = await make_worker("worker", full_name="Мазур Інна Петрівна")
    leaver = await make_worker("worker", full_name="Гнатюк Олег Іванович")
    for person in (staff, leaver):
        await mirror_row(
            db, worker_id=person.id, hik_code=hik_codes.code_for(person.id), status="absent"
        )
    await db.execute(
        text("UPDATE workers SET archived_at = now() WHERE id = :id"), {"id": leaver.id}
    )
    await db.commit()

    doors = await hik_card.doors(db, [staff.id, leaver.id])
    data = (await client.get(f"{BASE}/state", headers=auth_cookie(director))).json()["data"]

    assert doors[staff.id]["status"] == hik_card.DOOR_PENDING, "owed an add back"
    assert doors[leaver.id]["status"] == hik_card.DOOR_GONE
    assert data["counts"]["pending"] == 1, "only the one still on the staff waits"


async def test_the_archive_list_carries_each_leavers_door(
    db, client, auth_cookie, director, make_worker
):
    await switch_on(db)
    waiting = await make_worker("worker", full_name="Гнатюк Олег Іванович")
    taken = await make_worker("worker", full_name="Мазур Інна Петрівна")
    unknown = await make_worker("worker", full_name="Бойко Іван Петрович")
    await mirror_row(
        db,
        worker_id=waiting.id,
        hik_code=hik_codes.code_for(waiting.id),
        status="pending",
        last_error=hik_sync.WAY_UNKNOWN,
    )
    await mirror_row(
        db,
        worker_id=taken.id,
        hik_code=hik_codes.code_for(taken.id),
        status="revoked",
        last_synced_at=now_kyiv(),
    )
    await db.execute(
        text("UPDATE workers SET archived_at = now() WHERE id = ANY(:ids)"),
        {"ids": [waiting.id, taken.id, unknown.id]},
    )
    await db.commit()

    response = await client.get("/api/v1/admin/workers/archived", headers=auth_cookie(director))

    assert response.status_code == 200, response.text
    doors = {row["full_name"]: row["door"] for row in response.json()["data"]}
    assert doors["Гнатюк Олег Іванович"]["status"] == hik_card.DOOR_REVOKE_WAITING
    assert doors["Мазур Інна Петрівна"]["status"] == hik_card.DOOR_REVOKED
    assert doors["Бойко Іван Петрович"] is None, "no mirror row, no line"


async def test_a_new_department_forgets_the_old_ones_level(db, client, auth_cookie, director):
    await switch_on(db)
    body = {"enabled": True, "department_id": "dep-2", "department_name": "Склад"}

    response = await client.put(f"{BASE}/settings", headers=auth_cookie(director), json=body)

    assert response.status_code == 200, response.text
    stored = (
        await db.execute(select(HikSettings).execution_options(populate_existing=True))
    ).scalar_one()
    assert (stored.department_id, stored.access_level_id, stored.access_level_name) == (
        "dep-2",
        None,
        None,
    )


async def test_the_same_department_keeps_its_level(db, client, auth_cookie, director):
    await switch_on(db)
    body = {"enabled": False, "department_id": "dep-1", "department_name": "Prometeya"}

    response = await client.put(f"{BASE}/settings", headers=auth_cookie(director), json=body)

    assert response.status_code == 200, response.text
    stored = (
        await db.execute(select(HikSettings).execution_options(populate_existing=True))
    ).scalar_one()
    assert (stored.access_level_id, stored.access_level_name) == ("lvl-1", "Prometeya")


def test_a_door_given_back_is_said_returned():
    report = hik_sync.SyncReport(state="done", granted=1)

    assert hik_sync.summary(report) == "доступ повернуто 1"


async def _capped(db, make_worker, name: str) -> HikPerson:
    person = await make_worker("worker", full_name=name)
    return await mirror_row(
        db,
        worker_id=person.id,
        hik_code=hik_codes.code_for(person.id),
        status="failed",
        attempts=2,
        last_error=CAP_SENTENCE,
        next_attempt_at=now_kyiv() + timedelta(hours=1),
    )


async def test_retry_all_retries_every_listed_row_and_wakes_one_run(
    db, client, auth_cookie, director, make_worker, runs
):
    first = await _capped(db, make_worker, "Андрієнко Марія Олегівна")
    second = await _capped(db, make_worker, "Вакуленко Ігор Петрович")

    response = await client.post(
        f"{BASE}/retry-all",
        headers=auth_cookie(director),
        json={"ids": [first.id, second.id, first.id]},
    )

    assert response.status_code == 200, response.text
    assert response.json()["data"] == {"retried": 2, "refused": []}
    waits = (
        await db.execute(
            select(HikPerson.next_attempt_at)
            .where(HikPerson.id.in_([first.id, second.id]))
            .execution_options(populate_existing=True)
        )
    ).scalars()
    assert list(waits) == [None, None]
    assert runs == ["run"], "one run for the whole list"


async def test_retry_all_names_the_rows_it_refused_and_retries_the_rest(
    db, client, auth_cookie, director, make_worker, runs
):
    capped = await _capped(db, make_worker, "Андрієнко Марія Олегівна")
    stranger = await mirror_row(db, hik_person_id="p-5", status="foreign", synced_name="Хтось")

    response = await client.post(
        f"{BASE}/retry-all",
        headers=auth_cookie(director),
        json={"ids": [capped.id, stranger.id, 999999]},
    )

    assert response.status_code == 200, response.text
    assert response.json()["data"] == {
        "retried": 1,
        "refused": [
            {
                "id": stranger.id,
                "name": "Хтось",
                "reason": "Повторити можна лише запис з помилкою",
            },
            {"id": 999999, "name": "-", "reason": "Запис Hik-Connect не знайдено"},
        ],
    }
    assert runs == ["run"]


async def test_retry_all_with_nothing_retried_starts_no_run(
    db, client, auth_cookie, director, runs
):
    response = await client.post(
        f"{BASE}/retry-all", headers=auth_cookie(director), json={"ids": [999999]}
    )

    assert response.status_code == 200, response.text
    assert response.json()["data"]["retried"] == 0
    assert runs == []


async def test_retry_all_costs_one_hit_of_the_shared_bucket(
    db, client, auth_cookie, director, make_worker
):
    rows = [await _capped(db, make_worker, f"Особа {n} Тестова") for n in range(3)]

    async def hits() -> int:
        total = 0
        async for key in redis_client.scan_iter("rl:hik_person_act:*"):
            total += int(await redis_client.get(key) or 0)
        return total

    response = await client.post(
        f"{BASE}/retry-all", headers=auth_cookie(director), json={"ids": [r.id for r in rows]}
    )
    assert response.status_code == 200, response.text
    assert await hits() == 1, "three ids, one request, one hit"

    # The bucket is the one the single-row acts spend from.
    await client.post(f"{BASE}/persons/{rows[0].id}/retry", headers=auth_cookie(director))
    assert await hits() == 2


async def test_retry_all_refuses_an_empty_list(client, auth_cookie, director):
    response = await client.post(
        f"{BASE}/retry-all", headers=auth_cookie(director), json={"ids": []}
    )

    assert response.status_code == 422
