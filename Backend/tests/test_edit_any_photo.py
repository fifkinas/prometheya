"""«Ж-16b» (24.12.2026): the HR officer changes anybody's photograph, and nothing else.

The owner: she reaches everybody, the director and the programmer included, to
change the avatar only. Pinned here:

- **the right** `edit_any_photo`: where it sits, what it needs, who holds it in
  code and after b9d5f3a1c7e2;
- **what it opens**: the photo operations behind `photo_service._load_target`,
  on a hidden person, on everybody above her and on a plain worker;
- **what it does not**: every route about a person answers a holder and a
  non-holder with the same words, and no module but the two of the photograph
  reads the right;
- **the list** `GET /admin/people/photo-only`: four keys, the one order of
  people, nobody the reader sees in the roster, nobody archived, never herself;
- **it does not travel**: neither a personal tick, nor a bundle edit, nor a
  post cloned from a richer one gives it without the office key;
- **the migration** on a filled database, twice, and down.
"""

import importlib.util
import io
import re
from pathlib import Path

import pytest
import pytest_asyncio
from PIL import Image
from sqlalchemy import select, text, update

from core.permissions import (
    PERMISSION_CONDITIONS,
    PERMISSION_GROUPS,
    PERMISSION_LABELS,
    PERMISSION_REQUIRES,
    Permission,
)
from core.role_registry import (
    BUILTIN_ROLES,
    OFFICE_KEY_PERMISSIONS,
    SUPERVISOR_RANK,
    refresh_roles,
)
from core.security import permissions_for
from core.spec_registry import refresh_specs
from core.timeutils import now_kyiv, today_kyiv
from database.models import (
    AdminActionLog,
    AttendanceHistory,
    RolePermission,
    Worker,
    WorkerJournalEntry,
    WorkerPhoto,
)
from main import app
from services import photo_service
from services.admin_authority import grantable_rights, is_plain_bundle, is_plain_person
from services.view_as_service import TARGET_HOLDS_MORE
from tests.test_route_gates import _routes

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

BACKEND = Path(__file__).resolve().parent.parent
RIGHT = Permission.EDIT_ANY_PHOTO
PHOTO = "/api/v1/admin/workers/{id}/photo"
LIST = "/api/v1/admin/people/photo-only"
RIGHTS = "/api/v1/admin/worker/{id}/permissions"
ROLES = "/api/v1/admin/roles"
POSTS = "/api/v1/admin/specializations"
KEY_SENTENCE = "Право «Змінювати фото будь-кого» видає директор або програміст"
CLOSED = ("hidden", "hidden_welder", "shift_lead", "director", "programmer", "other_hr")


def load_migration():
    path = BACKEND / "alembic" / "versions" / "b9d5f3a1c7e2_edit_any_photo_right.py"
    spec = importlib.util.spec_from_file_location("b9d5f3a1c7e2_edit_any_photo_right", path)
    assert spec and spec.loader, path
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MIGRATION = load_migration()


def a_photograph() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (640, 640), (90, 120, 150)).save(out, "JPEG")
    return out.getvalue()


FACE = a_photograph()


@pytest.fixture(autouse=True)
def no_real_segmentation(monkeypatch):
    """The model, replaced by a cut-out of an image that is all person."""
    monkeypatch.setattr(photo_service, "_remove_background", lambda image: image.convert("RGBA"))


@pytest.fixture
def auth_cookie(auth_cookie):
    """One cookie per person: a request commits and expires every row the test
    holds, and a second cookie would lazy-load the actor outside the loop."""
    minted: dict[int, dict] = {}

    def _cookie(worker):
        if id(worker) not in minted:
            minted[id(worker)] = auth_cookie(worker)
        return minted[id(worker)]

    return _cookie


@pytest_asyncio.fixture
async def cast(db, make_worker, auth_cookie):
    """The officer (bundle `hr`, hidden as the plant has her), the same officer
    without the right, and one person of every kind she may meet."""
    await refresh_roles(db)
    await refresh_specs(db)
    people = {
        "officer": await make_worker("hr", full_name="Кадровик Ольга", is_hidden=True),
        "without": await make_worker(
            "hr", full_name="Кадровик Без Права", revoked_permissions=[RIGHT.value]
        ),
        "worker": await make_worker(
            "worker", full_name="Видимий Петро", specialization="welder", phone="+380501112233"
        ),
        "hidden": await make_worker(
            "programmer",
            full_name="Прихований Тарас",
            specialization="programmer",
            is_hidden=True,
            phone="+380671112233",
        ),
        "hidden_welder": await make_worker(
            "worker", full_name="Прихована Леся", specialization="welder", is_hidden=True
        ),
        "shift_lead": await make_worker("shift_lead", specialization="shift_supervisor"),
        "director": await make_worker("super_admin", specialization="director"),
        "programmer": await make_worker("programmer", specialization="programmer"),
        "other_hr": await make_worker("hr", specialization="hr_manager"),
        "foreman": await make_worker(
            "sub_admin", granted_permissions=[Permission.REGISTER_WORKERS.value]
        ),
    }
    for person in people.values():
        auth_cookie(person)
    return {"people": people, "ids": {name: p.id for name, p in people.items()}}


def upload(client, worker_id: int, headers: dict):
    return client.post(
        PHOTO.format(id=worker_id),
        headers=headers,
        files={"photo": ("face.jpg", FACE, "image/jpeg")},
    )


# ---------------------------------------------------------------------------
# 1. The right
# ---------------------------------------------------------------------------


async def test_the_right_is_written_down_where_the_panel_reads_it():
    assert PERMISSION_LABELS[RIGHT] == "Змінювати фото будь-кого"
    assert PERMISSION_CONDITIONS[RIGHT] == (
        "Фото в картці будь-якої людини, також прихованих і вищих за посадою. "
        "Більше нічого в цих картках не відкриває."
    )
    assert PERMISSION_REQUIRES[RIGHT] == (Permission.REGISTER_WORKERS,)
    assert [group.code for group in PERMISSION_GROUPS if RIGHT in group.members] == ["people"]


async def test_hr_alone_holds_it():
    """Whoever outranks a person changes that photograph already."""
    holders = {code for code, record in BUILTIN_ROLES.items() if RIGHT in record.permissions}
    assert holders == {"hr"}
    assert OFFICE_KEY_PERMISSIONS == (RIGHT,)


async def test_only_the_photograph_reads_the_right():
    """D2: a new reader of the right is a new door on a closed card, so the
    build stops until somebody decides that it is one."""
    # The registry spells it for the bundle and for the grant rule.
    spelled = {
        "core/permissions.py",
        "core/role_registry.py",
        "services/photo_service.py",
        "api/routers/admin.py",
    }
    found = set()
    for path in BACKEND.rglob("*.py"):
        name = path.relative_to(BACKEND).as_posix()
        if name.startswith(("tests/", "alembic/")):
            continue
        if re.search(r"EDIT_ANY_PHOTO|edit_any_photo", _code_of(path)):
            found.add(name)
    assert found == spelled
    router = _code_of(BACKEND / "api" / "routers" / "admin.py")
    assert len(re.findall("EDIT_ANY_PHOTO", router)) == 1, "the photo-only list and nothing else"


def _code_of(path: Path) -> str:
    """The module without its comments and docstrings, which may name the right."""
    source = path.read_text(encoding="utf-8")
    source = re.sub(r'"""[\s\S]*?"""', "", source)
    return re.sub(r"(?m)#.*$", "", source)


# ---------------------------------------------------------------------------
# 2. What it opens
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("who", ["worker", *CLOSED])
async def test_the_officer_changes_the_photograph_of(client, db, cast, auth_cookie, who):
    """Upload, the source frame, a new crop and the removal: the four acts."""
    officer = auth_cookie(cast["people"]["officer"])
    target = cast["ids"][who]

    put = await upload(client, target, officer)
    assert put.status_code == 200, put.text
    assert set(put.json()["data"]) == {"version", "bg_removed", "crop"}

    source = await client.get(PHOTO.format(id=target) + "/source", headers=officer)
    assert source.status_code == 200, source.text
    cut = await client.patch(
        PHOTO.format(id=target) + "/crop", json={"x": 0, "y": 0, "size": 300}, headers=officer
    )
    assert cut.status_code == 200, cut.text
    gone = await client.delete(PHOTO.format(id=target), headers=officer)
    assert gone.status_code == 200, gone.text
    assert (
        await db.execute(select(WorkerPhoto).where(WorkerPhoto.worker_id == target))
    ).scalar_one_or_none() is None


@pytest.mark.parametrize("who,status", [("director", 403), ("hidden", 404), ("other_hr", 403)])
@pytest.mark.parametrize("reader", ["without", "foreman"])
async def test_without_the_right_the_ladder_answers_as_before(
    client, cast, auth_cookie, who, status, reader
):
    """A hidden person has no card here at all («Ж-15c»): not a refusal, nobody."""
    cookie = auth_cookie(cast["people"][reader])
    target = cast["ids"][who]

    assert (await upload(client, target, cookie)).status_code == status
    path = PHOTO.format(id=target)
    assert (await client.get(path + "/source", headers=cookie)).status_code == status
    box = {"x": 0, "y": 0, "size": 300}
    assert (await client.patch(path + "/crop", json=box, headers=cookie)).status_code == status
    assert (await client.delete(path, headers=cookie)).status_code == status


async def test_the_right_alone_does_not_open_the_photo_routes(client, make_worker, auth_cookie):
    """They stay behind `register_workers`, which `PERMISSION_REQUIRES` says."""
    holder = await make_worker("worker", granted_permissions=[RIGHT.value])
    person = await make_worker("worker")

    assert (await upload(client, person.id, auth_cookie(holder))).status_code == 403


async def test_an_archived_card_stays_behind_the_ladder(client, db, cast, make_worker, auth_cookie):
    """The right is for the people a list shows, and no list shows a leaver: the
    one above her answers as without the right, a hidden one as nobody
    («Ж-15c»), the one below her as before."""
    above = await make_worker("programmer", archived_at=now_kyiv())
    unseen = await make_worker("worker", is_hidden=True, archived_at=now_kyiv())
    below = await make_worker("worker", archived_at=now_kyiv())
    closed, below_id = {above.id: 403, unseen.id: 404}, below.id
    for worker_id in closed:
        db.add(WorkerPhoto(worker_id=worker_id, full=FACE, thumb=FACE, original=FACE, version=1))
    await db.commit()

    for who in ("officer", "without"):
        cookie = auth_cookie(cast["people"][who])
        for worker_id, status in closed.items():
            path = PHOTO.format(id=worker_id)
            assert (await upload(client, worker_id, cookie)).status_code == status
            assert (await client.get(path + "/source", headers=cookie)).status_code == status
            assert (await client.delete(path, headers=cookie)).status_code == status
        assert (await upload(client, below_id, cookie)).status_code == 200


async def test_the_change_is_in_the_general_journal_alone(
    client, db, cast, make_worker, auth_cookie
):
    """D6: the general journal says who changed whose photograph, a hidden
    person's to a reader at the stealth gate alone («Ж-15c»).
    «Люди › Журнал» holds no photograph line at all, for her or for anybody."""
    target = cast["ids"]["hidden"]
    officer = auth_cookie(cast["people"]["officer"])
    assert (await upload(client, target, officer)).status_code == 200
    people_lines = select(WorkerJournalEntry.id).where(WorkerJournalEntry.worker_id == target)
    assert (await db.execute(people_lines)).all() == []

    line = (
        await db.execute(
            select(AdminActionLog.admin_name, AdminActionLog.description).where(
                AdminActionLog.action_type == "Фото",
                AdminActionLog.description.contains("Прихований Тарас"),
            )
        )
    ).one()
    assert line.admin_name == "Кадровик Ольга"

    whole = "/api/v1/director/action-logs"
    assert (await client.get(whole, headers=officer)).status_code == 403
    above = await client.get(whole, headers=auth_cookie(cast["people"]["director"]))
    assert above.status_code == 200, above.text
    assert "Прихований Тарас" in above.text

    journal_right = [Permission.VIEW_ACTION_LOGS.value]
    reader = await make_worker("hr", granted_permissions=journal_right)
    await db.commit()
    below = await client.get(whole, headers=auth_cookie(reader))
    assert below.status_code == 200, below.text
    assert "Прихований Тарас" not in below.text


# ---------------------------------------------------------------------------
# 3. What it does not open
# ---------------------------------------------------------------------------

PERSON = re.compile(r"\{(worker_id|person_id)(?::int)?\}")
# The two doors of the photograph: they are the difference.
PHOTO_DOORS = {f"{PHOTO.format(id='{worker_id}')}/source"}
QUERY = {
    "month": today_kyiv().strftime("%Y-%m"),
    "day": today_kyiv().isoformat(),
    "date": today_kyiv().isoformat(),
    "date_from": today_kyiv().replace(day=1).isoformat(),
    "date_to": today_kyiv().isoformat(),
}


# A route whose own fields are not in QUERY: without them it answers 422 to both
# readers, and two refusals of a form compare equal whatever is behind it.
OWN_QUERY = {
    "/api/v1/admin/workers/{worker_id}/merge-preview": lambda ids: {"into": ids["worker"]},
    "/api/v1/director/export/salary/worker/{worker_id}": lambda ids: {
        "start_date": today_kyiv().replace(day=1).isoformat(),
        "end_date": today_kyiv().isoformat(),
    },
    "/api/v1/director/payments/worker/{worker_id}": lambda ids: {"month": today_kyiv().isoformat()},
}


def person_reads() -> list[str]:
    """Every GET with a person's id in the path, from the application itself, so
    a route added tomorrow is in the comparison without being listed here."""
    return sorted(
        path
        for method, path, _ in _routes(app.routes)
        if method == "GET" and PERSON.search(path) and path not in PHOTO_DOORS
    )


async def test_the_comparison_covers_the_doors_of_the_journal_rule():
    reads = person_reads()
    for door in (
        "/api/v1/admin/worker/{worker_id}/journal",
        "/api/v1/admin/worker/{worker_id}/contacts",
        "/api/v1/director/worker/{worker_id}/attendance-history",
        "/api/v1/people/{worker_id}/profile",
    ):
        assert door in reads, reads


async def with_and_without(
    client, db, cast, auth_cookie, url: str, query: dict | None = None
) -> list[tuple[int, str]]:
    """The officer's own answer with the right, and with it taken away."""
    officer = cast["ids"]["officer"]
    cookie = auth_cookie(cast["people"]["officer"])
    answers = []
    for revoked in ([], [RIGHT.value]):
        await db.execute(
            update(Worker).where(Worker.id == officer).values(revoked_permissions=revoked)
        )
        await db.commit()
        res = await client.get(url, params=query or QUERY, headers=cookie)
        # The clock of the answer is not part of what it says about a person.
        answers.append((res.status_code, re.sub(r"T\d\d:\d\d:\d\d[^\"]*", "", res.text)))
    return answers


@pytest.mark.parametrize("path", person_reads())
async def test_a_read_about_a_closed_person_answers_as_it_did(client, db, cast, auth_cookie, path):
    """D5: with the right and without it the officer reads the same words."""
    for who in ("hidden", "director"):
        db.add(
            WorkerJournalEntry(
                worker_id=cast["ids"][who],
                actor_name="Директор Іванов",
                action_type="post",
                details="Змінено посаду",
                created_at=now_kyiv(),
            )
        )
        db.add(
            AttendanceHistory(
                worker_id=cast["ids"][who],
                work_date=today_kyiv(),
                actor_name="Директор Іванов",
                action="reset",
                details="скинув явку",
                created_at=now_kyiv(),
            )
        )
    await db.commit()
    own = OWN_QUERY.get(path)
    query = own(cast["ids"]) if own else None
    for who in ("hidden", "hidden_welder", "director"):
        url = PERSON.sub(str(cast["ids"][who]), path)
        holding, not_holding = await with_and_without(client, db, cast, auth_cookie, url, query)
        assert holding[0] != 422, (path, who, holding)
        assert holding == not_holding, (path, who)


ROSTERS = (
    "/api/v1/admin/leaderboard",
    "/api/v1/admin/people-journal",
    "/api/v1/admin/workers/incomplete",
    "/api/v1/admin/workers/duplicates",
    "/api/v1/admin/workers/archived",
    "/api/v1/admin/specializations",
    "/api/v1/director/shifts/live-attendance",
)


@pytest.mark.parametrize("path", ROSTERS)
async def test_no_other_list_of_people_changes(client, db, cast, auth_cookie, path):
    holding, not_holding = await with_and_without(client, db, cast, auth_cookie, path)
    assert holding[0] not in (404, 422), (path, holding)
    assert holding == not_holding


async def test_no_write_on_a_closed_card_opens(client, cast, auth_cookie):
    officer = auth_cookie(cast["people"]["officer"])
    # The role and the rights are not hers to give at all, so the route's own
    # gate answers first there, before anybody is looked for.
    gated = ("/role", "/permissions")
    for who, status in (("hidden", 404), ("director", 403)):
        base = f"/api/v1/admin/worker/{cast['ids'][who]}"
        for method, url, body in (
            ("PUT", f"{base}/specialization", {"specialization": "welder"}),
            ("DELETE", f"{base}?reason=dismissed", None),
            ("PUT", f"{base}/role", {"role": "worker"}),
            ("PUT", f"{base}/permissions", {"permission": "view_own_logs", "enabled": False}),
        ):
            res = await client.request(method, url, json=body, headers=officer)
            expected = 403 if url.endswith(gated) else status
            assert res.status_code == expected, (method, url, res.status_code, res.text)


# ---------------------------------------------------------------------------
# 4. The list
# ---------------------------------------------------------------------------


async def test_the_list_is_the_hidden_people_by_four_keys(client, cast, make_worker, auth_cookie):
    gone = await make_worker(
        "worker", full_name="Прихований Архів", is_hidden=True, archived_at=now_kyiv()
    )
    gone_id = gone.id
    officer = auth_cookie(cast["people"]["officer"])
    assert (await upload(client, cast["ids"]["hidden"], officer)).status_code == 200

    res = await client.get(LIST, headers=officer)

    assert res.status_code == 200, res.text
    rows = {row["id"]: row for row in res.json()["data"]}
    assert all(
        set(row) == {"id", "full_name", "post_label", "photo_version"} for row in rows.values()
    )
    assert rows[cast["ids"]["hidden"]] == {
        "id": cast["ids"]["hidden"],
        "full_name": "Прихований Тарас",
        "post_label": "Програміст",
        "photo_version": 1,
    }
    assert rows[cast["ids"]["hidden_welder"]]["photo_version"] is None
    # Nobody the roster shows, nobody archived, never the reader.
    for who in ("worker", "director", "programmer", "officer"):
        assert cast["ids"][who] not in rows
    assert gone_id not in rows


async def test_the_list_keeps_the_one_order_of_people(client, cast, make_worker, auth_cookie):
    """Post, then surname, then id: the programmer first, the welders by name."""
    await make_worker("worker", full_name="Їжак Іван", specialization="welder", is_hidden=True)
    await make_worker("worker", full_name="Іваненко Ян", specialization="welder", is_hidden=True)

    res = await client.get(LIST, headers=auth_cookie(cast["people"]["officer"]))

    names = [row["full_name"] for row in res.json()["data"]]
    mine = [
        name
        for name in names
        if name in {"Прихований Тарас", "Прихована Леся", "Їжак Іван", "Іваненко Ян"}
    ]
    assert mine == ["Прихований Тарас", "Іваненко Ян", "Їжак Іван", "Прихована Леся"]


async def test_the_list_is_shut_without_the_right_and_empty_above_the_gate(
    client, cast, make_worker, auth_cookie
):
    for reader in ("without", "foreman", "director", "programmer"):
        res = await client.get(LIST, headers=auth_cookie(cast["people"][reader]))
        assert res.status_code == 403, (reader, res.text)
    # The right by itself, without the one the photo routes stand behind.
    alone = await make_worker("worker", granted_permissions=[RIGHT.value])
    assert (await client.get(LIST, headers=auth_cookie(alone))).status_code == 403
    above = await make_worker("shift_lead", granted_permissions=[RIGHT.value])
    res = await client.get(LIST, headers=auth_cookie(above))
    assert res.status_code == 200, res.text
    assert res.json()["data"] == []


# ---------------------------------------------------------------------------
# 5. It does not travel
# ---------------------------------------------------------------------------


async def test_the_officer_cannot_give_it_to_a_person(client, db, make_worker, auth_cookie):
    """Not even with the right to give rights: the photo right asks for the key."""
    await refresh_roles(db)
    officer = await make_worker(
        "hr",
        granted_permissions=[Permission.ASSIGN_ROLES.value, Permission.ACCESS_CONTROL_PANEL.value],
    )
    person = await make_worker("worker")
    assert RIGHT in permissions_for(officer)
    assert RIGHT not in grantable_rights(officer)
    person_id = person.id

    res = await client.put(
        RIGHTS.format(id=person_id),
        json={"permission": RIGHT.value, "enabled": True},
        headers=auth_cookie(officer),
    )

    assert res.status_code == 403, res.text
    assert res.json()["detail"] == KEY_SENTENCE
    db.expire_all()
    stored = await db.execute(select(Worker.granted_permissions).where(Worker.id == person_id))
    assert stored.scalar_one() == []


async def test_a_bundle_edit_asks_for_the_key_too(client, db, make_worker, auth_cookie):
    """MANAGE_SYSTEM and the right in hand, no key: refused by the same sentence."""
    await refresh_roles(db)
    lead = await make_worker(
        "shift_lead",
        granted_permissions=[RIGHT.value],
        revoked_permissions=[Permission.ASSIGN_OFFICE_POSTS.value],
    )

    made = await client.post(
        ROLES,
        json={
            "code": "photo_desk",
            "label": "Стіл фото",
            "rank": 1,
            "permissions": [RIGHT.value],
        },
        headers=auth_cookie(lead),
    )

    assert made.status_code == 403, made.text
    assert made.json()["detail"] == KEY_SENTENCE


async def test_a_cloned_post_does_not_carry_it_out(client, db, make_worker, auth_cookie):
    """«Права як у»: a copied bundle gives its rights as surely as a tick does."""
    await refresh_roles(db)
    await refresh_specs(db)
    bundle = (
        await db.execute(
            text("SELECT default_role_code FROM specializations WHERE code = 'senior_welder'")
        )
    ).scalar_one()
    db.add(RolePermission(role_code=bundle, permission_code=RIGHT.value))
    await db.commit()
    await refresh_roles(db)
    officer = await make_worker("hr")
    director = await make_worker("super_admin")
    body = {"name": "Фотограф цеху", "group_code": "welder", "rights_from_post": "senior_welder"}
    auth_cookie(director)

    refused = await client.post(POSTS, json=body, headers=auth_cookie(officer))
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == KEY_SENTENCE

    made = await client.post(POSTS, json=body, headers=auth_cookie(director))
    assert made.status_code == 201, made.text


async def test_the_key_gives_it_and_saves_hrs_bundle(client, db, cast, auth_cookie):
    """The director does not hold it and gives it: else nobody could, and every
    save of «HR-Менеджер» on «Права посади» would be refused."""
    director = auth_cookie(cast["people"]["director"])
    given = await client.put(
        RIGHTS.format(id=cast["ids"]["foreman"]),
        json={"permission": RIGHT.value, "enabled": True},
        headers=director,
    )
    assert given.status_code == 200, given.text

    listed = await client.get(ROLES, headers=director)
    assert RIGHT.value in listed.json()["viewer_permissions"]
    hr = next(role for role in listed.json()["data"] if role["role"] == "hr")
    assert RIGHT.value in {row["code"] for row in hr["permissions"]}
    codes = [row["code"] for row in hr["permissions"]]
    saved = await client.put(f"{ROLES}/hr", json={"permissions": codes}, headers=director)
    assert saved.status_code == 200, saved.text


async def test_the_key_wears_hrs_screen_and_nobody_without_it(
    client, db, make_worker, device_cookie
):
    """«режим перегляду»: HR alone holds the right, and a director who is said
    to lack it could no longer look at the site through HR's eyes."""
    await refresh_roles(db)
    hr = await make_worker("hr")
    hr_id = hr.id
    with_key = await device_cookie(await make_worker("programmer"))
    without_key = await device_cookie(
        await make_worker("programmer", revoked_permissions=[Permission.ASSIGN_OFFICE_POSTS.value])
    )
    # The key in hand and the ladder above him: through a foreman he ticked the
    # right for, a shift lead would read the director's source photograph.
    lead = await device_cookie(
        await make_worker("shift_lead", granted_permissions=[Permission.VIEW_AS_OTHER.value])
    )
    ticked = await make_worker("sub_admin", granted_permissions=[RIGHT.value])
    ticked_id = ticked.id

    refused = await client.post(f"/api/v1/admin/view-as/{hr_id}", headers=without_key)
    assert refused.status_code == 403, refused.text
    assert "Змінювати фото будь-кого" in refused.json()["detail"]
    through = await client.post(f"/api/v1/admin/view-as/{ticked_id}", headers=lead)
    assert through.status_code == 403, through.text
    assert through.json()["detail"] == TARGET_HOLDS_MORE.format(names="Змінювати фото будь-кого")
    entered = await client.post(f"/api/v1/admin/view-as/{hr_id}", headers=with_key)
    assert entered.status_code == 200, entered.text


async def test_whoever_holds_it_is_not_plain(db, make_worker):
    """«Ж-13»: neither a person granted it nor a bundle with it is HR's to give."""
    await refresh_roles(db)
    await refresh_specs(db)
    plain = await make_worker("worker", specialization="welder")
    holder = await make_worker("worker", specialization="welder", granted_permissions=[RIGHT.value])
    bundle = (
        await db.execute(
            text("SELECT default_role_code FROM specializations WHERE code = 'welder'")
        )
    ).scalar_one()
    plain.system_role = holder.system_role = bundle
    assert is_plain_person(plain)
    assert not is_plain_person(holder)

    db.add(RolePermission(role_code=bundle, permission_code=RIGHT.value))
    await db.flush()
    await refresh_roles(db)
    assert not is_plain_bundle(bundle)


# ---------------------------------------------------------------------------
# 6. The migration on a filled database
# ---------------------------------------------------------------------------


async def upgrade(db) -> None:
    await db.run_sync(lambda session: MIGRATION.run_upgrade(session.connection()))


async def downgrade(db) -> None:
    await db.run_sync(lambda session: MIGRATION.run_downgrade(session.connection()))


async def one(db, sql: str, **params):
    return (await db.execute(text(sql), params)).scalar()


async def holders(db) -> set[str]:
    rows = await db.execute(
        text("SELECT role_code FROM role_permissions WHERE permission_code = :r"),
        {"r": RIGHT.value},
    )
    return set(rows.scalars())


async def test_the_seed_reaches_hr_and_her_post_and_nobody_else(db):
    post_bundle = await one(
        db, "SELECT default_role_code FROM specializations WHERE code = 'hr_manager'"
    )
    assert post_bundle and post_bundle != "hr"
    assert await holders(db) == {"hr", post_bundle}
    rank = await one(
        db,
        "SELECT max(r.rank) FROM roles r JOIN role_permissions p ON p.role_code = r.code "
        "WHERE p.permission_code = :r",
        r=RIGHT.value,
    )
    assert rank < SUPERVISOR_RANK


@pytest.mark.parametrize("shared", ["worker", "a post's own bundle"])
async def test_a_bundle_hr_shares_is_left_alone(db, shared):
    """The office can point the HR post at a builtin bundle people wear with no
    post, or at another post's; the seed must not hand them all the right."""
    await downgrade(db)
    bundle = "worker"
    if shared != "worker":
        bundle = await one(
            db, "SELECT default_role_code FROM specializations WHERE code = 'handyman'"
        )
        assert bundle.startswith("post_")
    await db.execute(
        text("UPDATE specializations SET default_role_code = :b WHERE code = 'hr_manager'"),
        {"b": bundle},
    )

    await upgrade(db)

    assert await holders(db) == {"hr"}


async def test_up_twice_adds_nothing_and_down_strips_both_arrays(db, make_worker):
    before = await holders(db)
    holder = await make_worker("worker", granted_permissions=[RIGHT.value])
    refuser = await make_worker("hr", revoked_permissions=[RIGHT.value])
    seed = {"right": RIGHT.value, "hr": MIGRATION.HR_BUNDLE, "post": MIGRATION.HR_POST}

    assert await one(db, MIGRATION.GIVE_TO_BUNDLES, **seed) == 0
    await upgrade(db)
    assert await holders(db) == before

    await downgrade(db)
    assert await holders(db) == set()
    granted = "SELECT granted_permissions FROM workers WHERE id = :i"
    revoked = "SELECT revoked_permissions FROM workers WHERE id = :i"
    assert await one(db, granted, i=holder.id) == []
    assert await one(db, revoked, i=refuser.id) == []

    await upgrade(db)
    assert await holders(db) == before
