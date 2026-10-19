"""The reconciler that mirrors the staff into the Hik-Connect portal («ХК-1»).

Every test runs the real walk (`services/hik_sync.py`) against `FakeHikGateway`,
an in-memory portal -- the suite never reaches the Hik cloud. The cases are the
design's §9 list and amendments A–F and I: who is added, renamed, given and
denied the door, what is never done (a delete, a personal level), the platform's
own id as the identity, the Excel bridge's people adopted, a full portal's
refusal, the two ways a door is taken and given back and the re-check of every
taken door, the name without the patronymic, the face that follows the ERP
photo, how a refusal, an uncertain write, a partial list, an outage and a
refused key each stop or do not stop the run, the strangers in the portal, and
the dry run that writes nothing.

The portal's access is its own: a person can walk in when their department
carries the level (`FakeHikGateway.can_enter`). The ERP grants the department,
never a level on the person (amendment I, H-1).

A fixture archives every worker the database already holds, inside the test's
own transaction, so «who should be able to walk in» is exactly the people each
test hires.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from hik_fake import FakeHikGateway
from sqlalchemy import delete, select, text

from core import hik_codes
from core.errors import ValidationError
from core.redis_client import redis_client
from core.timeutils import now_kyiv, today_kyiv
from database.models import (
    AdminActionLog,
    HikPerson,
    HikSettings,
    Worker,
    WorkerJournalEntry,
    WorkerPhoto,
)
from services import employment_dates, hik_sync
from services.hik_gateway import HikGateway, HttpHikGateway
from services.hik_types import UNCERTAIN_WRITE

pytestmark = pytest.mark.db

LEVEL = "Prometeya"
ACTOR = SimpleNamespace(full_name="Програміст Тестовий")


@dataclass(frozen=True)
class Hired:
    """A worker as plain values: a rollback inside the run expires the ORM row."""

    id: int
    name: str
    code: str


# ---- fixtures --------------------------------------------------------------


async def _forget_hik_keys() -> None:
    async for key in redis_client.scan_iter("hik:*"):
        await redis_client.delete(key)


@pytest_asyncio.fixture(autouse=True)
async def a_quiet_plant(db):
    """Nobody on the books but whom the test hires; no mirror, no settings, no keys."""
    await db.execute(text("UPDATE workers SET archived_at = now() WHERE archived_at IS NULL"))
    await db.execute(delete(HikPerson))
    await db.execute(delete(HikSettings))
    await db.commit()
    await _forget_hik_keys()
    yield
    await _forget_hik_keys()


@pytest.fixture(autouse=True)
def alerts(monkeypatch):
    """What management would have been told, instead of telling them."""
    sent: list[str] = []

    async def record(message: str) -> None:
        sent.append(message)

    monkeypatch.setattr(hik_sync, "_alert_management", record)
    return sent


@pytest.fixture
def portal():
    return FakeHikGateway()


@pytest.fixture
def hire(db, make_worker):
    async def _hire(name: str, **kwargs) -> Hired:
        role = kwargs.pop("role", "worker")
        worker = await make_worker(role, full_name=name, **kwargs)
        hired = Hired(worker.id, name, hik_codes.code_for(worker.id))
        await db.commit()
        return hired

    return _hire


async def switch_on(db, *, enabled: bool = True, archive: bool = False) -> None:
    """The card's choices. The level is not one of them: the department carries
    it, and each run reads it from the portal (amendment I, H-1)."""
    db.add(
        HikSettings(
            id=1,
            enabled=enabled,
            department_id="dep-1",
            department_name="Prometeya",
            archive_department_id="dep-9" if archive else None,
            archive_department_name="Архів" if archive else None,
        )
    )
    await db.commit()


async def edit_worker(db, worker_id: int, **values) -> None:
    worker = await db.get(Worker, worker_id)
    for name, value in values.items():
        setattr(worker, name, value)
    await db.commit()


async def give_photo(db, worker_id: int, version: int = 1) -> None:
    db.add(WorkerPhoto(worker_id=worker_id, full=b"\xff\xd8jpeg", thumb=b"thumb", version=version))
    await db.commit()


async def new_photo(db, worker_id: int, version: int) -> None:
    photo = await db.get(WorkerPhoto, worker_id)
    photo.version = version
    photo.full = b"\xff\xd8another"
    await db.commit()


async def mirror(db) -> dict[str, HikPerson]:
    rows = (
        (await db.execute(select(HikPerson).execution_options(populate_existing=True)))
        .scalars()
        .all()
    )
    return {row.hik_code: row for row in rows}


async def management_lines(db) -> list[str]:
    return list(
        (
            await db.execute(
                select(AdminActionLog.description)
                .where(AdminActionLog.action_type == "Hik-Connect")
                .order_by(AdminActionLog.id)
            )
        ).scalars()
    )


async def person_lines(db, worker_id: int) -> list[str]:
    return list(
        (
            await db.execute(
                select(WorkerJournalEntry.details)
                .where(
                    WorkerJournalEntry.worker_id == worker_id,
                    WorkerJournalEntry.details.like("Hik-Connect:%"),
                )
                .order_by(WorkerJournalEntry.id)
            )
        ).scalars()
    )


# ---- who is added, renamed, given and denied the door ------------------------


async def test_a_new_hire_is_added_into_the_department_with_both_journal_lines(db, hire, portal):
    await switch_on(db)
    olena = await hire("Коваленко Олена Петрівна")

    report = await hik_sync.reconcile(db, portal)

    assert report.state == hik_sync.OK
    assert (report.added, report.granted, report.failed) == (1, 0, 0)
    assert report.message == "додано 1"
    # One write: the department carries the level, so no personal grant follows.
    assert portal.writes() == [("add_person", olena.code)]
    person = portal.by_code(olena.code)
    # Amendment E: the patronymic stays out of the portal's given name.
    assert (person.last_name, person.first_name) == ("Коваленко", "Олена")
    assert (person.level_id, person.department_id) == (None, "dep-1")
    assert portal.can_enter(olena.code, today_kyiv())
    row = (await mirror(db))[olena.code]
    assert (row.worker_id, row.status) == (olena.id, "active")
    assert row.synced_name == "Коваленко Олена"
    assert row.hik_person_id == person.person_id
    assert row.access_level_id is None, "the level observed on the person: none"
    line = f"Hik-Connect: додано Коваленко Олена Петрівна ({olena.code}), рівень «{LEVEL}»"
    assert await management_lines(db) == [line]
    assert await person_lines(db, olena.id) == [line]


async def test_a_second_run_changes_nothing(db, hire, portal):
    await switch_on(db)
    olena = await hire("Коваленко Олена Петрівна")
    await hik_sync.reconcile(db, portal)
    written = portal.writes()

    again = await hik_sync.reconcile(db, portal)

    assert again.state == hik_sync.OK
    assert again.message == "змін немає"
    assert portal.writes() == written
    assert len(await person_lines(db, olena.id)) == 1


async def test_a_renamed_card_is_renamed_in_the_portal(db, hire, portal):
    await switch_on(db)
    olena = await hire("Коваленко Олена Петрівна")
    await hik_sync.reconcile(db, portal)
    await edit_worker(db, olena.id, full_name="Шевчук Олена Петрівна")

    report = await hik_sync.reconcile(db, portal)

    assert report.renamed == 1
    assert portal.writes()[-1] == ("rename_person", olena.code)
    person = portal.by_code(olena.code)
    assert (person.last_name, person.first_name) == ("Шевчук", "Олена")
    assert (await mirror(db))[olena.code].synced_name == "Шевчук Олена"
    assert (await person_lines(db, olena.id))[-1] == (
        f"Hik-Connect: ім'я оновлено Коваленко Олена → Шевчук Олена ({olena.code})"
    )


async def test_an_archived_card_loses_the_door_and_nobody_is_deleted(db, hire, portal):
    await switch_on(db)
    olena = await hire("Коваленко Олена Петрівна")
    await hik_sync.reconcile(db, portal)
    await edit_worker(db, olena.id, archived_at=now_kyiv())

    report = await hik_sync.reconcile(db, portal)

    assert report.revoked == 1
    assert portal.writes()[-1] == ("set_validity", olena.code)
    assert portal.has(olena.code), "the person and the face stay in the portal"
    assert portal.by_code(olena.code).valid_until == today_kyiv() - timedelta(days=1)
    row = (await mirror(db))[olena.code]
    assert (row.status, row.revoked_via) == ("revoked", "validity")
    assert (await person_lines(db, olena.id))[-1] == (
        f"Hik-Connect: доступ знято — Коваленко Олена Петрівна (термін дії), {olena.code}, архів"
    )


@pytest.mark.parametrize("gateway", [HikGateway, HttpHikGateway, FakeHikGateway])
def test_the_vocabulary_has_no_delete_and_no_apply(gateway):
    """The owner's fork of 17.10.2026: only the access goes. «Apply (Initial)» wipes a terminal."""
    public = {name for name in dir(gateway) if not name.startswith("_")}
    assert not {name for name in public if "delete" in name or "apply" in name or "remove" in name}


async def test_a_restored_card_gets_the_door_back(db, hire, portal):
    await switch_on(db)
    olena = await hire("Коваленко Олена Петрівна")
    await hik_sync.reconcile(db, portal)
    await edit_worker(db, olena.id, archived_at=now_kyiv())
    await hik_sync.reconcile(db, portal)
    await edit_worker(db, olena.id, archived_at=None)

    report = await hik_sync.reconcile(db, portal)

    assert (report.granted, report.added) == (1, 0)
    # The period reopened -- the way it was taken, undone.
    assert portal.writes()[-1] == ("set_validity", olena.code)
    assert portal.by_code(olena.code).valid_until is None
    row = (await mirror(db))[olena.code]
    assert (row.status, row.revoked_via) == ("active", None)
    assert (await person_lines(db, olena.id))[-1] == (
        f"Hik-Connect: доступ повернуто — Коваленко Олена Петрівна ({olena.code})"
    )


async def test_a_future_start_date_waits_for_its_day(db, hire, portal, monkeypatch):
    await switch_on(db)
    first_day = today_kyiv() + timedelta(days=3)
    darka = await hire("Новенька Дарина", starts_on=first_day)

    early = await hik_sync.reconcile(db, portal)

    assert early.added == 0
    assert portal.writes() == []
    assert darka.code not in await mirror(db)

    monkeypatch.setattr(employment_dates, "today_kyiv", lambda: first_day)
    monkeypatch.setattr(hik_sync, "today_kyiv", lambda: first_day)
    on_the_day = await hik_sync.reconcile(db, portal)

    assert on_the_day.added == 1
    assert portal.has(darka.code)


async def test_an_outside_partner_never_gets_the_door(db, hire, portal):
    await switch_on(db)
    bundle = (
        await db.execute(
            text("SELECT default_role_code FROM specializations WHERE code = 'order_manager'")
        )
    ).scalar_one()
    partner = await hire("Партнер Дніпровський", role=bundle, specialization="order_manager")

    report = await hik_sync.reconcile(db, portal)

    assert report.added == 0
    assert portal.writes() == []
    assert partner.code not in await mirror(db)


async def test_a_card_moved_to_the_partners_bundle_loses_the_door(db, hire, portal):
    await switch_on(db)
    bundle = (
        await db.execute(
            text("SELECT default_role_code FROM specializations WHERE code = 'order_manager'")
        )
    ).scalar_one()
    olena = await hire("Коваленко Олена Петрівна")
    await hik_sync.reconcile(db, portal)
    await edit_worker(db, olena.id, system_role=bundle, specialization="order_manager")

    report = await hik_sync.reconcile(db, portal)

    assert report.revoked == 1
    assert (await person_lines(db, olena.id))[-1].endswith("не в штаті")


async def test_a_hidden_worker_gets_the_door(db, hire, portal):
    """Stealth keeps somebody off the lists other people read; the door is not a list."""
    await switch_on(db)
    hidden = await hire("Прихована Директорка", is_hidden=True)

    report = await hik_sync.reconcile(db, portal)

    assert report.added == 1
    assert portal.has(hidden.code)


# ---- strangers in the portal, and the card's two acts ----------------------


async def test_a_foreign_code_is_recorded_and_left_alone(db, portal):
    await switch_on(db)
    portal.seed("Prs0000002", "Кущ", "Діма", face=True)

    first = await hik_sync.reconcile(db, portal)
    second = await hik_sync.reconcile(db, portal)

    assert (first.foreign, second.foreign) == (1, 0)
    row = (await mirror(db))["Prs0000002"]
    assert (row.status, row.worker_id) == ("foreign", None)
    assert row.synced_name == "Кущ Діма"
    assert row.face_seen is True
    assert portal.writes() == []


async def test_an_erp_shaped_code_with_no_such_worker_stays_foreign(db, portal):
    await switch_on(db)
    portal.seed("E9999998", "Хтось", "Невідомий")

    report = await hik_sync.reconcile(db, portal)

    assert (report.foreign, report.adopted) == (1, 0)
    row = (await mirror(db))["E9999998"]
    assert (row.status, row.worker_id) == ("foreign", None)
    assert portal.writes() == []


async def test_link_gives_the_stranger_to_the_worker_and_keeps_the_face(db, hire, portal):
    await switch_on(db)
    portal.department_level(None)
    dima = await hire("Кущ Дмитро")
    await give_photo(db, dima.id, version=1)
    portal.seed("Prs0000002", "Кущ", "Діма", face=True)
    await hik_sync.reconcile(db, portal)
    foreign = (await mirror(db))["Prs0000002"]

    row = await hik_sync.link(db, foreign.id, dima.id, ACTOR)
    await db.commit()

    # Pending, not active: the run the route wakes settles the door (amendment I).
    assert (row.worker_id, row.status, row.face_version) == (dima.id, "pending", 1)
    sentence = "Hik-Connect: зв'язано Кущ Дмитро ↔ Prs0000002"
    logged = (
        await db.execute(
            select(AdminActionLog.admin_name).where(AdminActionLog.description == sentence)
        )
    ).scalar_one()
    assert logged == ACTOR.full_name
    assert await person_lines(db, dima.id) == [sentence]

    portal.department_level("lvl-1")
    report = await hik_sync.reconcile(db, portal)

    # The ERP's name wins; no level is granted -- the department carries it; the
    # face is not resent.
    assert portal.writes() == [("rename_person", "Prs0000002")]
    assert (report.added, report.faces) == (0, 0)
    assert dima.code not in await mirror(db), "no second portal person for a linked worker"


async def test_a_second_link_for_one_worker_is_refused(db, hire, portal):
    await switch_on(db)
    portal.department_level(None)
    dima = await hire("Кущ Дмитро")
    portal.seed("Prs0000002", "Кущ", "Діма")
    portal.seed("Prs0000003", "Кущ", "Дмитро")
    await hik_sync.reconcile(db, portal)
    rows = await mirror(db)
    await hik_sync.link(db, rows["Prs0000002"].id, dima.id, ACTOR)
    await db.commit()

    with pytest.raises(ValidationError, match="уже є у порталі як Prs0000002"):
        await hik_sync.link(db, rows["Prs0000003"].id, dima.id, ACTOR)
    with pytest.raises(ValidationError, match="лише невідомий у порталі запис"):
        await hik_sync.link(db, rows["Prs0000002"].id, dima.id, ACTOR)


async def test_ignore_sets_a_stranger_aside_for_good(db, hire, portal):
    await switch_on(db)
    olena = await hire("Коваленко Олена Петрівна")
    portal.seed("Prs0000006", "", "Installer")
    await hik_sync.reconcile(db, portal)
    rows = await mirror(db)

    await hik_sync.ignore(db, rows["Prs0000006"].id, ACTOR)
    await db.commit()
    await hik_sync.reconcile(db, portal)

    assert (await mirror(db))["Prs0000006"].status == "ignored"
    assert "Hik-Connect: Prs0000006 (Installer) ігнорується" in await management_lines(db)
    # Twice is the same answer; a row that is somebody's is not a stranger's.
    await hik_sync.ignore(db, rows["Prs0000006"].id, ACTOR)
    with pytest.raises(ValidationError, match="Ігнорувати можна лише"):
        await hik_sync.ignore(db, rows[olena.code].id, ACTOR)


async def test_a_stranger_who_leaves_the_portal_and_comes_back_is_a_stranger_again(db, portal):
    await switch_on(db)
    portal.seed("Prs0000002", "Кущ", "Діма")
    portal.seed("Prs0000007", "Сторож", "Нічний")
    await hik_sync.reconcile(db, portal)
    gone = portal.by_code("Prs0000002")
    del portal.persons[gone.person_id]

    await hik_sync.reconcile(db, portal)
    assert (await mirror(db))["Prs0000002"].status == "absent"

    portal.persons[gone.person_id] = gone
    await hik_sync.reconcile(db, portal)
    assert (await mirror(db))["Prs0000002"].status == "foreign"
    assert portal.writes() == []


# ---- amendment A: the bridge's own codes are adopted -------------------------


async def test_an_erp_code_already_in_the_portal_is_adopted_not_added(db, hire, portal):
    await switch_on(db)
    portal.levels_known = True
    taras = await hire("Шевченко Тарас Григорович")
    portal.seed(taras.code, "Шевченко", "Тарас", level_id="lvl-1")

    report = await hik_sync.reconcile(db, portal)

    assert (report.adopted, report.added, report.foreign) == (1, 0, 0)
    assert portal.writes() == [], "no add_person, no grant: the bridge already did both"
    row = (await mirror(db))[taras.code]
    assert (row.worker_id, row.status, row.access_level_id) == (taras.id, "active", "lvl-1")
    assert await management_lines(db) == [
        "Hik-Connect: прийнято з порталу 1 особу (міст 17.10.2026)"
    ]
    assert await person_lines(db, taras.id) == [
        f"Hik-Connect: обліковий запис у порталі прийнято ({taras.code})"
    ]

    again = await hik_sync.reconcile(db, portal)
    assert again.adopted == 0
    assert again.message == "змін немає"


async def test_an_adopted_person_in_the_department_is_granted_nothing(db, hire, portal):
    """The bridge put them in the department, and the department is the door."""
    await switch_on(db)
    taras = await hire("Шевченко Тарас Григорович")
    portal.seed(taras.code, "Шевченко", "Тарас")

    report = await hik_sync.reconcile(db, portal)
    await hik_sync.reconcile(db, portal)

    assert (report.adopted, report.granted) == (1, 0)
    assert portal.writes() == []
    assert portal.can_enter(taras.code, today_kyiv())


async def test_adoption_with_a_reported_face_takes_the_current_photo(db, hire, portal):
    await switch_on(db)
    taras = await hire("Шевченко Тарас Григорович")
    await give_photo(db, taras.id, version=2)
    portal.seed(taras.code, "Шевченко", "Тарас", face=True)

    await hik_sync.reconcile(db, portal)

    row = (await mirror(db))[taras.code]
    assert (row.face_version, row.face_seen) == (2, True)
    assert ("upload_face", taras.code) not in portal.calls


async def test_adoption_with_no_face_starts_from_none(db, hire):
    await switch_on(db)
    # A portal that takes no face over the API, so the adoption's own value is
    # what the row keeps.
    portal = FakeHikGateway(face_upload=False)
    taras = await hire("Шевченко Тарас Григорович")
    await give_photo(db, taras.id, version=2)
    portal.seed(taras.code, "Шевченко", "Тарас", face=False)

    report = await hik_sync.reconcile(db, portal)

    row = (await mirror(db))[taras.code]
    assert (row.face_version, row.face_seen) == (None, False)
    assert report.faces_pending is True


async def test_adoption_with_no_face_and_a_photo_sends_the_photo(db, hire, portal):
    await switch_on(db)
    taras = await hire("Шевченко Тарас Григорович")
    await give_photo(db, taras.id, version=2)
    portal.seed(taras.code, "Шевченко", "Тарас", face=False)

    report = await hik_sync.reconcile(db, portal)

    assert report.faces == 1
    assert ("upload_face", taras.code) in portal.calls
    assert (await mirror(db))[taras.code].face_version == 2


async def test_adoption_on_a_face_blind_api_takes_the_premise(db, hire):
    await switch_on(db)
    portal = FakeHikGateway(faces_known=False)
    taras = await hire("Шевченко Тарас Григорович")
    await give_photo(db, taras.id, version=3)
    bare = await hire("Бойко Іван")
    portal.seed(taras.code, "Шевченко", "Тарас", face=True)
    portal.seed(bare.code, "Бойко", "Іван")

    await hik_sync.reconcile(db, portal)

    rows = await mirror(db)
    assert (rows[taras.code].face_version, rows[taras.code].face_seen) == (3, None)
    assert rows[bare.code].face_version is None
    assert not [call for call in portal.calls if call[0] == "upload_face"]


async def test_an_adopted_worker_archived_before_the_first_run_is_revoked(db, hire, portal):
    await switch_on(db)
    leaver = await hire("Звільнений Петро")
    await edit_worker(db, leaver.id, archived_at=now_kyiv())
    portal.seed(leaver.code, "Звільнений", "Петро", level_id="lvl-1")

    report = await hik_sync.reconcile(db, portal)

    assert (report.adopted, report.revoked, report.added) == (1, 1, 0)
    assert (await mirror(db))[leaver.code].status == "revoked"
    assert portal.by_code(leaver.code).valid_until is not None
    assert await person_lines(db, leaver.id) == [
        f"Hik-Connect: обліковий запис у порталі прийнято ({leaver.code})",
        f"Hik-Connect: доступ знято — Звільнений Петро (термін дії), {leaver.code}, архів",
    ]


async def test_the_dry_run_over_a_bridge_shaped_portal_renames_nobody(db, hire, portal):
    await switch_on(db, enabled=False)
    # The ERP keeps the patronymic; the owner re-imported the portal without it.
    portal_names = {
        "Бойко Іван Іванович": ("Бойко", "Іван"),
        "Ткаченко Марія": ("Ткаченко", "Марія"),
        "Остап": ("", "Остап"),
    }
    for name, (surname, given) in portal_names.items():
        person = await hire(name)
        portal.seed(person.code, surname, given)

    result = await hik_sync.preview(db, portal)

    ops = [act.op for act in result.acts]
    assert ops.count("adopt") == 3
    assert "rename" not in ops
    assert "add" not in ops
    assert result.report.renamed == 0


# ---- the portal loses somebody ----------------------------------------------


async def test_a_portal_deletion_is_absent_and_only_staff_come_back(db, hire, portal):
    await switch_on(db)
    olena = await hire("Коваленко Олена Петрівна")
    leaver = await hire("Звільнений Петро")
    await hik_sync.reconcile(db, portal)
    await edit_worker(db, leaver.id, archived_at=now_kyiv())
    await hik_sync.reconcile(db, portal)
    portal.seed("Prs0000009", "Монтажник", "Інсталятор")
    old_id = portal.by_code(olena.code).person_id
    leaver_id = portal.by_code(leaver.code).person_id
    portal.lose_by_hand(olena.code)
    portal.lose_by_hand(leaver.code)

    report = await hik_sync.reconcile(db, portal)

    assert (report.absent, report.added) == (2, 1)
    assert portal.has(olena.code), "staff is added again"
    assert not portal.has(leaver.code), "an archived card is not brought back"
    rows = await mirror(db)
    assert (rows[olena.code].status, rows[leaver.code].status) == ("active", "absent")
    # Amendment C: the re-add's new id replaces the one the portal deleted.
    new_id = portal.by_code(olena.code).person_id
    assert new_id != old_id
    assert rows[olena.code].hik_person_id == new_id
    # The leaver's row keeps the platform's id, should the person come back.
    assert rows[leaver.code].hik_person_id == leaver_id

    await hik_sync.reconcile(db, portal)
    gone = f"Hik-Connect: Звільнений Петро ({leaver.code}) відсутній у порталі"
    assert (await person_lines(db, leaver.id)).count(gone) == 1
    olena_gone = f"Hik-Connect: Коваленко Олена Петрівна ({olena.code}) відсутній у порталі"
    assert (await person_lines(db, olena.id)).count(olena_gone) == 1


async def test_a_leaver_one_list_missed_loses_the_door_when_back_not_a_stranger(db, hire):
    """A platform that keeps no code: only the kept id tells the returning person apart."""
    await switch_on(db)
    portal = FakeHikGateway(returns_code=False)
    portal.seed("Prs0000009", "Монтажник", "Інсталятор")
    olena = await hire("Коваленко Олена Петрівна")
    await hik_sync.reconcile(db, portal)
    her = portal.by_code(olena.code)
    her.code = None
    await edit_worker(db, olena.id, archived_at=now_kyiv())
    del portal.persons[her.person_id]

    await hik_sync.reconcile(db, portal)
    row = await row_of(db, olena.id)
    assert (row.status, row.hik_code, row.hik_person_id) == ("absent", None, her.person_id)

    portal.persons[her.person_id] = her
    report = await hik_sync.reconcile(db, portal)

    assert (report.revoked, report.foreign) == (1, 0)
    assert her.valid_until == today_kyiv() - timedelta(days=1)
    assert (await row_of(db, olena.id)).status == "revoked"


async def test_an_empty_portal_list_is_an_outage_not_a_mass_deletion(db, hire, portal):
    await switch_on(db)
    olena = await hire("Коваленко Олена Петрівна")
    await hik_sync.reconcile(db, portal)
    written = portal.writes()
    portal.persons.clear()

    report = await hik_sync.reconcile(db, portal)

    assert report.state == hik_sync.OUTAGE
    assert "порожній список осіб" in report.message
    assert portal.writes() == written
    assert (await mirror(db))[olena.code].status == "active"


# ---- failures -------------------------------------------------------------------


async def test_a_refusal_fails_the_person_and_waits_on_the_ladder(db, hire, portal, alerts):
    await switch_on(db)
    olena = await hire("Коваленко Олена Петрівна")
    portal.refuse_next(olena.code, "Name is too long")

    report = await hik_sync.reconcile(db, portal)

    assert (report.state, report.failed, report.added) == (hik_sync.OK, 1, 0)
    row = (await mirror(db))[olena.code]
    assert (row.status, row.attempts, row.last_error) == ("failed", 1, "Name is too long")
    assert row.next_attempt_at - report_start(report) == timedelta(minutes=10)

    # Still waiting: not asked again.
    await hik_sync.reconcile(db, portal)
    assert not [call for call in portal.calls if call == ("add_person", olena.code)]

    # Its time came, and the portal refused again: the next rung.
    row = await db.get(HikPerson, row.id)
    row.next_attempt_at = now_kyiv() - timedelta(minutes=1)
    await db.commit()
    portal.refuse_next(olena.code, "Name is too long")
    second = await hik_sync.reconcile(db, portal)
    row = (await mirror(db))[olena.code]
    assert row.attempts == 2
    assert row.next_attempt_at - report_start(second) == timedelta(minutes=30)

    # The daily line: once, however often the job looks.
    await hik_sync._alert_failed_rows(db)
    await hik_sync._alert_failed_rows(db)
    assert alerts == ["<b>Hik-Connect</b>: 1 особу не синхронізовано — «Name is too long» ×1"]


def report_start(report):
    return datetime.fromisoformat(report.started_at)


def test_the_backoff_ladder_climbs_and_stays_on_its_top_rung():
    row = HikPerson(hik_code="E0000001", status="pending", attempts=0)
    now = now_kyiv()
    steps = []
    for _ in range(6):
        hik_sync._mark_failed(row, "x" * 400, now)
        steps.append(row.next_attempt_at - now)
    assert steps == [
        timedelta(minutes=10),
        timedelta(minutes=30),
        timedelta(hours=2),
        timedelta(hours=6),
        timedelta(hours=24),
        timedelta(hours=24),
    ]
    assert len(row.last_error) == 300


async def test_retry_sends_a_refused_person_into_the_next_run(db, hire, portal):
    await switch_on(db)
    olena = await hire("Коваленко Олена Петрівна")
    portal.refuse_next(olena.code, "Name is too long")
    await hik_sync.reconcile(db, portal)
    row = (await mirror(db))[olena.code]

    await hik_sync.retry(db, row.id)
    await db.commit()
    report = await hik_sync.reconcile(db, portal)

    assert report.added == 1
    row = (await mirror(db))[olena.code]
    assert (row.status, row.attempts, row.last_error) == ("active", 0, None)
    with pytest.raises(ValidationError, match="лише запис з помилкою"):
        await hik_sync.retry(db, row.id)


async def test_a_face_refused_after_the_add_keeps_the_add_and_never_adds_twice(db, hire, portal):
    """Amendment I, M-1: the add is committed with its journal line before the
    face goes, so the face's refusal undoes nothing the portal already did."""
    await switch_on(db)
    olena = await hire("Коваленко Олена Петрівна")
    await give_photo(db, olena.id, version=1)
    portal.refuse_next(olena.code, "Face is blurred", op="upload_face")

    first = await hik_sync.reconcile(db, portal)
    row = await db.get(HikPerson, (await mirror(db))[olena.code].id)
    assert (first.failed, row.status, row.last_error) == (1, "failed", "Face is blurred")
    assert row.hik_person_id == portal.by_code(olena.code).person_id
    assert row.synced_name == "Коваленко Олена"
    added = f"Hik-Connect: додано Коваленко Олена Петрівна ({olena.code}), рівень «{LEVEL}»"
    assert await person_lines(db, olena.id) == [added]
    row.next_attempt_at = None
    await db.commit()
    second = await hik_sync.reconcile(db, portal)

    assert (second.added, second.faces) == (0, 1)
    assert [call for call in portal.calls if call[0] == "add_person"] == [
        ("add_person", olena.code)
    ]
    assert (await mirror(db))[olena.code].status == "active"


async def test_a_refusal_after_the_rename_keeps_the_rename_and_its_line(db, hire, portal):
    """M-1 again, one act further: the rename reached the portal, the face did not."""
    await switch_on(db)
    olena = await hire("Коваленко Олена Петрівна")
    await hik_sync.reconcile(db, portal)
    await edit_worker(db, olena.id, full_name="Шевчук Олена Петрівна")
    await give_photo(db, olena.id, version=1)
    portal.refuse_next(olena.code, "Face is blurred", op="upload_face")

    report = await hik_sync.reconcile(db, portal)

    assert (report.failed, report.renamed) == (1, 0)
    row = (await mirror(db))[olena.code]
    assert (row.status, row.synced_name) == ("failed", "Шевчук Олена")
    assert portal.by_code(olena.code).last_name == "Шевчук"
    assert (await person_lines(db, olena.id))[-1] == (
        f"Hik-Connect: ім'я оновлено Коваленко Олена → Шевчук Олена ({olena.code})"
    )


async def test_an_outage_mid_run_keeps_the_done_and_leaves_the_rest_pending(db, hire, portal):
    await switch_on(db)
    people = [
        await hire("Коваленко Олена Петрівна"),
        await hire("Бойко Іван Іванович"),
        await hire("Ткаченко Марія"),
    ]
    portal.outage_after(1)

    report = await hik_sync.reconcile(db, portal)

    assert report.state == hik_sync.OUTAGE
    assert "зроблене збережено" in report.message
    rows = await mirror(db)
    states = sorted(rows[p.code].status for p in people)
    assert states == ["active", "pending", "pending"]
    assert len(portal.persons) == 1

    portal.outage_after(None)
    after = await hik_sync.reconcile(db, portal)

    assert (after.state, after.added) == (hik_sync.OK, 2)
    adds = [call for call in portal.calls if call[0] == "add_person"]
    assert sorted(adds) == sorted(("add_person", p.code) for p in people)


async def test_a_refused_key_stops_the_run_and_says_so_once_a_day(db, hire, portal, alerts):
    await switch_on(db)
    await hire("Коваленко Олена Петрівна")
    portal.auth_refused = True

    first = await hik_sync.reconcile(db, portal)
    second = await hik_sync.reconcile(db, portal)

    assert first.state == second.state == hik_sync.AUTH_ERROR
    assert first.message.startswith("Ключ недійсний або відкликаний")
    assert portal.persons == {}
    assert await mirror(db) == {}
    assert len(alerts) == 1
    assert "ключ API недійсний або відкликаний" in alerts[0]


async def test_a_switched_off_sync_touches_nothing(db, hire, portal):
    await hire("Коваленко Олена Петрівна")

    without_a_row = await hik_sync.reconcile(db, portal)
    await switch_on(db, enabled=False)
    switched_off = await hik_sync.reconcile(db, portal)

    assert without_a_row.state == switched_off.state == hik_sync.DISABLED
    assert switched_off.message == "Синхронізацію вимкнено"
    assert portal.calls == []
    assert await mirror(db) == {}


async def test_no_keys_is_said_before_anything_is_tried(db):
    await switch_on(db)

    report = await hik_sync.reconcile(db, None)

    assert (report.state, report.message) == (hik_sync.NO_KEYS, "Ключ API не задано")


async def test_the_standby_sends_nothing(db, hire, portal, monkeypatch):
    await switch_on(db)
    await hire("Коваленко Олена Петрівна")
    monkeypatch.setenv("QUARANTINE", "1")

    report = await hik_sync.reconcile(db, portal)

    assert report.state == hik_sync.QUARANTINE
    assert "QUARANTINE=1" in report.message
    assert portal.calls == []


async def test_a_run_holding_the_lock_turns_the_next_one_away(db, hire, portal):
    await switch_on(db)
    await hire("Коваленко Олена Петрівна")
    await redis_client.set(hik_sync.LOCK_KEY, "another-run", ex=60)

    busy = await hik_sync.reconcile(db, portal)

    assert (busy.state, busy.message) == (hik_sync.BUSY, "Звірка вже виконується")
    assert portal.calls == []
    assert await redis_client.get(hik_sync.LOCK_KEY) == "another-run"

    await redis_client.delete(hik_sync.LOCK_KEY)
    done = await hik_sync.reconcile(db, portal)

    assert done.state == hik_sync.OK
    assert await redis_client.get(hik_sync.LOCK_KEY) is None, "released after the run"
    stored = await hik_sync.last_report()
    assert (stored["state"], stored["added"]) == ("ok", 1)


async def test_a_department_without_a_level_adds_nobody_and_says_why(db, hire, portal):
    await switch_on(db)
    portal.department_level(None)
    olena = await hire("Коваленко Олена Петрівна")

    report = await hik_sync.reconcile(db, portal)

    assert report.state == hik_sync.NO_LEVEL
    assert report.message == (
        "підрозділ «Prometeya» не має рівня доступу — призначте його в порталі; змін немає"
    )
    assert portal.writes() == []
    assert olena.code not in await mirror(db)
    stored = await db.get(HikSettings, 1, populate_existing=True)
    assert (stored.access_level_id, stored.access_level_name) == (None, None)


async def test_the_departments_level_is_what_the_card_keeps(db, hire, portal):
    """Observed, not chosen: each run writes what the portal shows into the settings."""
    await switch_on(db)

    await hik_sync.reconcile(db, portal)

    stored = await db.get(HikSettings, 1, populate_existing=True)
    assert (stored.access_level_id, stored.access_level_name) == ("lvl-1", LEVEL)
    assert await management_lines(db) == [], "nobody chose it here: no journal line"


async def test_no_level_still_takes_the_door_from_an_archived_card(db, hire, portal):
    await switch_on(db)
    olena = await hire("Коваленко Олена Петрівна")
    await hik_sync.reconcile(db, portal)
    await edit_worker(db, olena.id, archived_at=now_kyiv())
    portal.department_level(None)

    report = await hik_sync.reconcile(db, portal)

    assert (report.state, report.revoked) == (hik_sync.NO_LEVEL, 1)
    assert portal.by_code(olena.code).valid_until is not None


# ---- the face rule ------------------------------------------------------------


async def test_a_new_hire_with_a_photo_gets_a_face_once(db, hire, portal):
    await switch_on(db)
    olena = await hire("Коваленко Олена Петрівна")
    await give_photo(db, olena.id, version=1)

    first = await hik_sync.reconcile(db, portal)
    second = await hik_sync.reconcile(db, portal)

    assert (first.faces, second.faces) == (1, 0)
    assert [call for call in portal.calls if call[0] == "upload_face"] == [
        ("upload_face", olena.code)
    ]
    assert portal.by_code(olena.code).face_bytes == b"\xff\xd8jpeg"
    row = (await mirror(db))[olena.code]
    assert (row.face_version, row.face_seen) == (1, True)
    assert (
        "Hik-Connect: обличчя надіслано — Коваленко Олена Петрівна (фото v1)"
        in await person_lines(db, olena.id)
    )


async def test_a_newer_erp_photo_is_sent_again(db, hire, portal):
    await switch_on(db)
    olena = await hire("Коваленко Олена Петрівна")
    await give_photo(db, olena.id, version=1)
    await hik_sync.reconcile(db, portal)
    await new_photo(db, olena.id, version=2)

    report = await hik_sync.reconcile(db, portal)

    assert report.faces == 1
    assert portal.by_code(olena.code).face_bytes == b"\xff\xd8another"
    assert (await mirror(db))[olena.code].face_version == 2


async def test_a_face_the_portal_already_has_is_not_overwritten(db, hire, portal):
    """Enrolled at the terminal, linked by hand: an unchanged ERP photo stays home."""
    await switch_on(db)
    portal.department_level(None)
    dima = await hire("Кущ Дмитро")
    await give_photo(db, dima.id, version=4)
    portal.seed("Prs0000002", "Кущ", "Дмитро", face=True)
    await hik_sync.reconcile(db, portal)
    foreign = (await mirror(db))["Prs0000002"]
    await hik_sync.link(db, foreign.id, dima.id, ACTOR)
    await db.commit()
    portal.department_level("lvl-1")

    report = await hik_sync.reconcile(db, portal)

    assert report.faces == 0

    assert ("upload_face", "Prs0000002") not in portal.calls


async def test_an_api_without_faces_leaves_them_to_the_terminal(db, hire):
    await switch_on(db)
    portal = FakeHikGateway(face_upload=False)
    olena = await hire("Коваленко Олена Петрівна")
    await give_photo(db, olena.id, version=1)

    report = await hik_sync.reconcile(db, portal)

    assert (report.state, report.added, report.faces) == (hik_sync.OK, 1, 0)
    assert report.faces_pending is True
    assert report.message == "додано 1; обличчя: завантажено мостом / реєструється на терміналі"
    row = (await mirror(db))[olena.code]
    assert (row.status, row.face_version, row.face_seen) == ("active", None, False)


# ---- the dry run -----------------------------------------------------------------


async def test_the_dry_run_lists_the_acts_and_writes_nothing(db, hire, portal):
    await switch_on(db, enabled=False)
    olena = await hire("Коваленко Олена Петрівна")
    portal.seed("Prs0000002", "Кущ", "Діма")

    result = await hik_sync.preview(db, portal)

    lines = [act.line for act in result.acts]
    assert "? Кущ Діма (Prs0000002) → невідомий у порталі" in lines
    assert (
        f"+ Коваленко Олена Петрівна ({olena.code}) → додати, рівень «{LEVEL}»; "
        "обличчя: немає фото на сайті"
    ) in lines
    assert portal.writes() == [], "the portal was read, never written"
    assert await mirror(db) == {}
    assert await management_lines(db) == []
    assert await person_lines(db, olena.id) == []
    assert await hik_sync.last_report() is None
    assert result.as_dict()["report"]["added"] == 1


async def test_the_dry_run_without_keys_says_so(db):
    result = await hik_sync.preview(db, None)

    assert result.report.state == hik_sync.NO_KEYS
    assert result.acts == []


# ---- amendment B: the platform's own id is the identity --------------------------


async def rows_by_person(db) -> dict[str, HikPerson]:
    rows = (
        (await db.execute(select(HikPerson).execution_options(populate_existing=True)))
        .scalars()
        .all()
    )
    return {row.hik_person_id: row for row in rows if row.hik_person_id is not None}


async def row_of(db, worker_id: int) -> HikPerson:
    return (
        await db.execute(
            select(HikPerson)
            .where(HikPerson.worker_id == worker_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()


async def test_the_platform_id_wins_over_a_code_match(db, hire, portal):
    await switch_on(db)
    olena = await hire("Коваленко Олена Петрівна")
    await hik_sync.reconcile(db, portal)
    her_id = portal.by_code(olena.code).person_id
    # Her code was retyped in the portal, and somebody else was given the old one.
    portal.persons[her_id].code = "Prs0000050"
    other = portal.seed(olena.code, "Хтось", "Інший")

    report = await hik_sync.reconcile(db, portal)

    assert report.added == 0
    rows = await rows_by_person(db)
    assert (rows[her_id].worker_id, rows[her_id].hik_code) == (olena.id, "Prs0000050")
    stranger = rows[other.person_id]
    assert (stranger.status, stranger.worker_id, stranger.hik_code) == ("foreign", None, olena.code)
    assert [call for call in portal.writes() if call[0] == "add_person"] == [
        ("add_person", olena.code)
    ]


async def test_two_portal_persons_without_a_code_are_two_strangers(db, portal):
    await switch_on(db)
    first = portal.seed(None, "Гість", "Перший")
    second = portal.seed(None, "Гість", "Другий")

    report = await hik_sync.reconcile(db, portal)
    again = await hik_sync.reconcile(db, portal)

    assert (report.foreign, again.foreign) == (2, 0)
    rows = await rows_by_person(db)
    assert (rows[first.person_id].hik_code, rows[second.person_id].hik_code) == (None, None)
    assert rows[first.person_id].synced_name == "Гість Перший"
    assert portal.writes() == []


async def test_a_code_the_platform_generates_is_the_one_kept(db, hire):
    await switch_on(db)
    portal = FakeHikGateway(own_codes=True)
    olena = await hire("Коваленко Олена Петрівна")

    first = await hik_sync.reconcile(db, portal)
    second = await hik_sync.reconcile(db, portal)

    assert (first.added, second.message) == (1, "змін немає")
    assert (await row_of(db, olena.id)).hik_code == "Prs0000101"
    assert portal.writes() == [("add_person", olena.code)]
    assert await person_lines(db, olena.id) == [
        f"Hik-Connect: додано Коваленко Олена Петрівна (Prs0000101), рівень «{LEVEL}»"
    ]


async def test_an_add_that_answers_no_code_is_filled_by_the_next_list(db, hire):
    await switch_on(db)
    portal = FakeHikGateway(returns_code=False)
    olena = await hire("Коваленко Олена Петрівна")

    await hik_sync.reconcile(db, portal)
    row = await row_of(db, olena.id)
    assert (row.hik_code, row.status) == (None, "active")
    assert row.hik_person_id == portal.by_code(olena.code).person_id

    again = await hik_sync.reconcile(db, portal)

    assert again.added == 0
    assert (await row_of(db, olena.id)).hik_code == olena.code
    assert [call for call in portal.writes() if call[0] == "add_person"] == [
        ("add_person", olena.code)
    ]


# ---- amendment C: a full portal --------------------------------------------------

FULL = "Достигнуто максимальное количество людей"


async def test_a_full_portal_refuses_one_and_the_next_still_goes_in(db, hire, portal):
    await switch_on(db)
    olena = await hire("Коваленко Олена Петрівна")
    ivan = await hire("Бойко Іван")
    portal.refuse_next(olena.code, FULL, op="add_person")

    report = await hik_sync.reconcile(db, portal)

    assert (report.state, report.added, report.failed) == (hik_sync.OK, 1, 1)
    rows = await mirror(db)
    assert (rows[olena.code].status, rows[olena.code].last_error) == ("failed", FULL)
    assert rows[ivan.code].status == "active"
    assert not portal.has(olena.code)
    assert portal.has(ivan.code)


async def test_the_daily_line_groups_the_refusals_by_cause(db, alerts):
    causes = [FULL] * 3 + ["Name is too long"] * 2 + ["Person ID already exists", "Face is blurred"]
    for number, cause in enumerate(causes, start=1):
        db.add(
            HikPerson(
                hik_code=f"Prs{number:07d}",
                status="failed",
                attempts=1,
                last_error=cause,
            )
        )
    await db.commit()

    await hik_sync._alert_failed_rows(db)

    assert alerts == [
        f"<b>Hik-Connect</b>: 7 осіб не синхронізовано — «{FULL}» ×3; "
        "«Name is too long» ×2; «Face is blurred» ×1; та ще 1"
    ]


# ---- amendment D: the three ways a door is taken, and given back -----------------


async def test_without_a_period_the_archive_moves_to_the_archive_department(db, hire):
    await switch_on(db, archive=True)
    portal = FakeHikGateway(validity=False)
    olena = await hire("Коваленко Олена Петрівна")
    await hik_sync.reconcile(db, portal)
    await edit_worker(db, olena.id, archived_at=now_kyiv())

    report = await hik_sync.reconcile(db, portal)

    assert report.revoked == 1
    assert portal.writes()[-1] == ("move_person", olena.code)
    assert portal.by_code(olena.code).department_id == "dep-9"
    row = (await mirror(db))[olena.code]
    assert (row.status, row.revoked_via) == ("revoked", "department")
    assert (await person_lines(db, olena.id))[-1] == (
        "Hik-Connect: доступ знято — Коваленко Олена Петрівна (переміщено в «Архів»), "
        f"{olena.code}, архів"
    )

    await edit_worker(db, olena.id, archived_at=None)
    back = await hik_sync.reconcile(db, portal)

    assert back.granted == 1
    assert portal.writes()[-1] == ("move_person", olena.code)
    assert portal.by_code(olena.code).department_id == "dep-1"
    assert (await mirror(db))[olena.code].revoked_via is None


async def test_a_refusal_on_the_ladder_never_delays_taking_the_door(db, hire, portal):
    await switch_on(db)
    olena = await hire("Коваленко Олена Петрівна")
    await hik_sync.reconcile(db, portal)
    await edit_worker(db, olena.id, full_name="Шевчук Олена Петрівна")
    portal.refuse_next(olena.code, "Name is too long", op="rename_person")
    await hik_sync.reconcile(db, portal)
    row = (await mirror(db))[olena.code]
    assert row.status == "failed" and row.next_attempt_at > now_kyiv()
    await edit_worker(db, olena.id, archived_at=now_kyiv())

    report = await hik_sync.reconcile(db, portal)

    assert report.revoked == 1
    assert portal.by_code(olena.code).valid_until == today_kyiv() - timedelta(days=1)
    assert (await mirror(db))[olena.code].status == "revoked"


async def test_a_refused_restore_reopens_the_period_on_the_next_try(db, hire, portal):
    await switch_on(db)
    olena = await hire("Коваленко Олена Петрівна")
    await hik_sync.reconcile(db, portal)
    await edit_worker(db, olena.id, archived_at=now_kyiv())
    await hik_sync.reconcile(db, portal)
    await edit_worker(db, olena.id, archived_at=None)
    portal.refuse_next(olena.code, "Validity busy", op="set_validity")

    first = await hik_sync.reconcile(db, portal)
    row = await db.get(HikPerson, (await mirror(db))[olena.code].id)
    assert (first.failed, row.status, row.revoked_via) == (1, "failed", "validity")
    row.next_attempt_at = None
    await db.commit()
    await hik_sync.reconcile(db, portal)

    assert portal.by_code(olena.code).valid_until is None
    row = (await mirror(db))[olena.code]
    assert (row.status, row.revoked_via) == ("active", None)


async def test_a_personal_level_is_never_a_way_to_take_the_door(db, hire):
    """Amendment I, H-1: under a department's level, unassigning the person's own
    takes nothing away. Without a period or an «Архів» the person fails and says
    why -- and is never recorded as revoked."""
    await switch_on(db)
    portal = FakeHikGateway(validity=False, levels_known=True)
    olena = await hire("Коваленко Олена Петрівна")
    portal.seed(olena.code, "Коваленко", "Олена", level_id="lvl-1")
    await hik_sync.reconcile(db, portal)
    await edit_worker(db, olena.id, archived_at=now_kyiv())
    written = portal.writes()

    report = await hik_sync.reconcile(db, portal)

    assert (report.revoked, report.failed) == (0, 1)
    assert portal.writes() == written, "no revoke_access, no grant_access -- ever"
    assert portal.can_enter(olena.code, today_kyiv()), "and the card says so"
    row = (await mirror(db))[olena.code]
    assert (row.status, row.revoked_via, row.last_error) == ("failed", None, hik_sync.NO_WAY)
    assert row.access_level_id == "lvl-1", "the level the list shows on her"


async def test_with_no_way_to_take_the_door_the_person_fails_and_says_why(db, hire):
    await switch_on(db)
    portal = FakeHikGateway(validity=False)
    olena = await hire("Коваленко Олена Петрівна")
    ivan = await hire("Бойко Іван")
    await hik_sync.reconcile(db, portal)
    await edit_worker(db, olena.id, archived_at=now_kyiv())
    written = portal.writes()

    report = await hik_sync.reconcile(db, portal)

    assert (report.state, report.revoked, report.failed) == (hik_sync.OK, 0, 1)
    assert portal.writes() == written
    rows = await mirror(db)
    assert (rows[olena.code].status, rows[olena.code].last_error) == (
        "failed",
        "немає способу зняти доступ: потрібен підрозділ «Архів» або термін дії особи",
    )
    assert rows[ivan.code].status == "active"


async def test_a_period_still_pending_stops_the_run_and_fails_nobody(db, hire, portal):
    await switch_on(db)
    olena = await hire("Коваленко Олена Петрівна")
    await hik_sync.reconcile(db, portal)
    await edit_worker(db, olena.id, archived_at=now_kyiv())
    portal.pending = {"set_validity"}

    report = await hik_sync.reconcile(db, portal)

    assert (report.state, report.pending_operation) == (hik_sync.CONTRACT_PENDING, "set_validity")
    row = (await mirror(db))[olena.code]
    assert (row.status, row.attempts, row.revoked_via) == ("active", 0, None)


async def test_an_add_still_pending_never_keeps_a_leavers_door_open(db, hire, portal):
    await switch_on(db)
    olena = await hire("Коваленко Олена Петрівна")
    await hik_sync.reconcile(db, portal)
    await edit_worker(db, olena.id, archived_at=now_kyiv())
    ivan = await hire("Бойко Іван")
    portal.pending = {"add_person"}

    report = await hik_sync.reconcile(db, portal)

    assert (report.state, report.pending_operation) == (hik_sync.CONTRACT_PENDING, "add_person")
    assert report.revoked == 1
    assert portal.by_code(olena.code).valid_until == today_kyiv() - timedelta(days=1)
    assert (await mirror(db))[olena.code].status == "revoked"
    assert not portal.has(ivan.code)


async def test_a_revoke_still_pending_still_lets_the_hires_in(db, hire, portal):
    await switch_on(db)
    olena = await hire("Коваленко Олена Петрівна")
    await hik_sync.reconcile(db, portal)
    await edit_worker(db, olena.id, archived_at=now_kyiv())
    ivan = await hire("Бойко Іван")
    portal.pending = {"set_validity"}

    report = await hik_sync.reconcile(db, portal)

    assert (report.state, report.pending_operation) == (hik_sync.CONTRACT_PENDING, "set_validity")
    assert portal.has(ivan.code)
    rows = await mirror(db)
    assert (rows[ivan.code].status, rows[olena.code].status) == ("active", "active")


async def test_until_the_way_is_known_a_leaver_waits_pending_never_revoked(db, hire):
    """Amendment I, H-2: a list that cannot say whether a person carries a period
    leaves nobody able to say which way takes the door -- `pending` with
    «спосіб визначить проба», never a guessed `revoked`, never `failed`."""
    await switch_on(db, archive=True)
    portal = FakeHikGateway(validity_reported=False)
    olena = await hire("Коваленко Олена Петрівна")
    await hik_sync.reconcile(db, portal)
    await edit_worker(db, olena.id, archived_at=now_kyiv())
    written = portal.writes()

    result = await hik_sync.preview(db, portal)
    report = await hik_sync.reconcile(db, portal)
    again = await hik_sync.reconcile(db, portal)

    assert (
        f"− Коваленко Олена Петрівна ({olena.code}) → зняти доступ (архів; спосіб визначить проба)"
        in [act.line for act in result.acts]
    )
    # Its own group on the card, never under «Зняти доступ» («ХК-3b»).
    assert [act.op for act in result.acts if act.worker_id == olena.id] == [
        hik_sync.OP_REVOKE_WAITING
    ]
    assert (report.state, report.revoked, report.failed) == (hik_sync.OK, 0, 0)
    assert report.message == "змін немає; доступ не знято — 1 особа: спосіб визначить проба"
    assert again.message == report.message
    assert portal.writes() == written
    row = (await mirror(db))[olena.code]
    assert (row.status, row.last_error, row.revoked_via) == (
        "pending",
        hik_sync.WAY_UNKNOWN,
        None,
    )
    assert not [line for line in await person_lines(db, olena.id) if "знято" in line]


# ---- amendment I, H-2: every taken door is checked again ------------------------


async def test_a_period_reopened_in_the_portal_is_closed_again_with_one_line(db, hire, portal):
    await switch_on(db)
    olena = await hire("Коваленко Олена Петрівна")
    await hik_sync.reconcile(db, portal)
    await edit_worker(db, olena.id, archived_at=now_kyiv())
    await hik_sync.reconcile(db, portal)
    # Somebody gives the period back by hand in the portal.
    portal.by_code(olena.code).valid_until = None
    assert portal.can_enter(olena.code, today_kyiv())

    report = await hik_sync.reconcile(db, portal)

    assert report.revoked == 1
    assert not portal.can_enter(olena.code, today_kyiv())
    row = (await mirror(db))[olena.code]
    assert (row.status, row.revoked_via) == ("revoked", "validity")
    lines = await person_lines(db, olena.id)
    assert (
        lines[-2]
        == "Hik-Connect: доступ знову відкрито порталом — знімаю (Коваленко Олена Петрівна)"
    )
    assert lines[-1].startswith("Hik-Connect: доступ знято — Коваленко Олена Петрівна (термін дії)")
    assert lines[-2] in await management_lines(db)

    # The door shut: the next run finds nothing to re-open.
    again = await hik_sync.reconcile(db, portal)
    assert (again.revoked, again.message) == (0, "змін немає")


async def test_a_period_ended_yesterday_in_utc_is_not_reopened(db, hire, portal):
    """The ERP ends the period yesterday; a portal that keeps «yesterday
    23:59:59Z» shows today's Kyiv date. That is the door the ERP shut, not one
    reopened -- else every run would log REOPENED and revoke again."""
    await switch_on(db)
    olena = await hire("Коваленко Олена Петрівна")
    await hik_sync.reconcile(db, portal)
    await edit_worker(db, olena.id, archived_at=now_kyiv())
    await hik_sync.reconcile(db, portal)
    lines_before = await person_lines(db, olena.id)
    writes_before = len(portal.writes())
    portal.by_code(olena.code).valid_until = today_kyiv()

    report = await hik_sync.reconcile(db, portal)

    assert (report.revoked, report.message) == (0, "змін немає")
    row = (await mirror(db))[olena.code]
    assert (row.status, row.revoked_via) == ("revoked", "validity")
    assert await person_lines(db, olena.id) == lines_before
    assert len(portal.writes()) == writes_before, "nothing revoked again"


async def test_an_unreadable_period_end_is_skipped_with_one_log_line(db, hire, portal, monkeypatch):
    await switch_on(db)
    olena = await hire("Коваленко Олена Петрівна")
    await hik_sync.reconcile(db, portal)
    await edit_worker(db, olena.id, archived_at=now_kyiv())
    await hik_sync.reconcile(db, portal)
    person = portal.by_code(olena.code)
    person.valid_until = None
    person.validity_unreadable = True
    warned: list[str] = []
    monkeypatch.setattr(
        hik_sync,
        "logger",
        SimpleNamespace(
            warning=lambda message, *args: warned.append(message % args),
            error=lambda *a: None,
            info=lambda *a: None,
            debug=lambda *a: None,
        ),
    )

    report = await hik_sync.reconcile(db, portal)

    assert (report.revoked, report.message) == (0, "змін немає")
    assert (await mirror(db))[olena.code].status == "revoked"
    assert warned == [f"[HIK] {olena.code}: the period end is unreadable; the re-check skips it"]


async def test_a_person_moved_back_into_the_department_by_hand_is_moved_out_again(db, hire):
    await switch_on(db, archive=True)
    portal = FakeHikGateway(validity=False)
    olena = await hire("Коваленко Олена Петрівна")
    await hik_sync.reconcile(db, portal)
    await edit_worker(db, olena.id, archived_at=now_kyiv())
    await hik_sync.reconcile(db, portal)
    portal.by_code(olena.code).department_id = "dep-1"

    report = await hik_sync.reconcile(db, portal)

    assert report.revoked == 1
    assert portal.by_code(olena.code).department_id == "dep-9"
    assert (await person_lines(db, olena.id))[-2] == (
        "Hik-Connect: доступ знову відкрито порталом — знімаю (Коваленко Олена Петрівна)"
    )


async def test_an_outage_inside_the_desired_walk_leaves_every_revoke_of_the_run_done(
    db, hire, portal
):
    """Doors are taken before anybody is added: the outage that stops the adds
    comes after every leaver of the run has lost the door."""
    await switch_on(db)
    olena = await hire("Коваленко Олена Петрівна")
    petro = await hire("Звільнений Петро")
    await hik_sync.reconcile(db, portal)
    await edit_worker(db, olena.id, archived_at=now_kyiv())
    await edit_worker(db, petro.id, archived_at=now_kyiv())
    ivan = await hire("Бойко Іван")
    maria = await hire("Ткаченко Марія")
    # Two adds were written; two revokes and the first new add go through.
    portal.outage_after(5)

    report = await hik_sync.reconcile(db, portal)

    assert (report.state, report.revoked, report.added) == (hik_sync.OUTAGE, 2, 1)
    rows = await mirror(db)
    assert (rows[olena.code].status, rows[petro.code].status) == ("revoked", "revoked")
    for leaver in (olena, petro):
        assert not portal.can_enter(leaver.code, today_kyiv())
    assert sorted(portal.has(p.code) for p in (ivan, maria)) == [False, True]


# ---- amendment I, M-2: a write whose answer never came --------------------------


async def test_an_add_that_timed_out_and_happened_is_adopted_by_its_code(db, hire, portal):
    await switch_on(db)
    olena = await hire("Коваленко Олена Петрівна")
    portal.lose_answer(olena.code, op="add_person")

    first = await hik_sync.reconcile(db, portal)

    assert (first.added, first.failed) == (0, 1)
    row = (await mirror(db))[olena.code]
    assert (row.status, row.last_error, row.hik_person_id) == ("failed", UNCERTAIN_WRITE, None)
    assert row.synced_name == "Коваленко Олена", "the name it sent, for the next list"
    assert [c for c in portal.calls if c[0] == "add_person"] == [("add_person", olena.code)]

    # Not on the ladder: the next list decides at once, and nothing is resent.
    second = await hik_sync.reconcile(db, portal)

    assert (second.added, second.failed, second.foreign) == (0, 0, 0)
    assert [c for c in portal.calls if c[0] == "add_person"] == [("add_person", olena.code)]
    row = (await mirror(db))[olena.code]
    assert (row.status, row.last_error) == ("active", None)
    assert row.hik_person_id == portal.by_code(olena.code).person_id
    assert (await person_lines(db, olena.id))[-1] == (
        f"Hik-Connect: додавання підтверджено списком порталу ({olena.code})"
    )


async def test_an_add_that_timed_out_on_a_platform_with_its_own_codes_is_found_by_name(db, hire):
    await switch_on(db)
    portal = FakeHikGateway(own_codes=True)
    olena = await hire("Коваленко Олена Петрівна")
    portal.lose_answer(olena.code, op="add_person")
    await hik_sync.reconcile(db, portal)

    second = await hik_sync.reconcile(db, portal)

    assert (second.added, second.foreign) == (0, 0), "her, not a stranger"
    row = await row_of(db, olena.id)
    assert (row.status, row.hik_code) == ("active", "Prs0000101")
    assert len(portal.persons) == 1


async def test_an_add_that_timed_out_and_never_happened_goes_again(db, hire, portal):
    await switch_on(db)
    olena = await hire("Коваленко Олена Петрівна")
    portal.lose_answer(olena.code, op="add_person", applied=False)
    await hik_sync.reconcile(db, portal)
    assert not portal.has(olena.code)

    second = await hik_sync.reconcile(db, portal)

    assert second.added == 1
    assert portal.has(olena.code)
    assert (await row_of(db, olena.id)).status == "active"


async def test_a_rename_that_timed_out_is_not_sent_again_in_the_same_run(db, hire, portal):
    await switch_on(db)
    olena = await hire("Коваленко Олена Петрівна")
    await hik_sync.reconcile(db, portal)
    await edit_worker(db, olena.id, full_name="Шевчук Олена Петрівна")
    portal.lose_answer(olena.code, op="rename_person")

    report = await hik_sync.reconcile(db, portal)

    assert report.failed == 1
    assert [c for c in portal.calls if c[0] == "rename_person"] == [("rename_person", olena.code)]
    row = (await mirror(db))[olena.code]
    assert (row.status, row.last_error) == ("failed", UNCERTAIN_WRITE)


# ---- amendment I, M-3: a list that lost too many is not believed ----------------


@pytest.mark.parametrize(
    ("known", "missing", "believed"),
    [(100, 10, True), (100, 11, False), (20, 5, True), (20, 6, False)],
)
async def test_a_list_missing_too_many_known_people_is_a_fault(
    db, hire, portal, known, missing, believed
):
    await switch_on(db)
    codes = [f"Prs{number:07d}" for number in range(1, known + 1)]
    for code in codes:
        portal.seed(code, "Гість", code)
    await hik_sync.reconcile(db, portal)
    olena = await hire("Коваленко Олена Петрівна")
    portal.hidden = set(codes[:missing])

    report = await hik_sync.reconcile(db, portal)

    rows = await mirror(db)
    if believed:
        assert (report.state, report.absent, report.added) == (hik_sync.OK, missing, 1)
        assert rows[codes[0]].status == "absent"
    else:
        assert report.state == hik_sync.OUTAGE
        assert report.message.startswith(
            f"портал повернув неповний список: {missing} з {known} відомих відсутні — пропускаю"
        )
        assert (report.absent, report.added) == (0, 0)
        assert {rows[code].status for code in codes} == {"foreign"}
        assert not portal.has(olena.code)


# ---- the lock --------------------------------------------------------------------


async def test_the_lock_is_extended_and_freed_only_by_its_owner():
    await redis_client.set(hik_sync.LOCK_KEY, "another-run", ex=60)

    assert await hik_sync._refresh_lock("mine") is False
    await hik_sync._release_lock("mine")
    assert await redis_client.get(hik_sync.LOCK_KEY) == "another-run"
    assert await redis_client.ttl(hik_sync.LOCK_KEY) <= 60

    await redis_client.set(hik_sync.LOCK_KEY, "mine", ex=10)
    assert await hik_sync._refresh_lock("mine") is True
    assert await redis_client.ttl(hik_sync.LOCK_KEY) > 10
    await hik_sync._release_lock("mine")
    assert await redis_client.get(hik_sync.LOCK_KEY) is None


async def test_a_run_that_lost_its_lock_stops_walking(db, hire, portal, monkeypatch):
    await switch_on(db)
    await hire("Коваленко Олена Петрівна")
    await hire("Бойко Іван")

    async def lost(token: str) -> bool:
        return False

    monkeypatch.setattr(hik_sync, "_refresh_lock", lost)

    report = await hik_sync.reconcile(db, portal)

    assert (report.state, report.message) == (hik_sync.BUSY, hik_sync.LOCK_LOST)
    assert portal.writes() == [], "it stopped at its first commit, before any write"


async def test_the_dry_run_waits_for_a_run_holding_the_lock(db, hire, portal):
    await switch_on(db)
    await hire("Коваленко Олена Петрівна")
    await redis_client.set(hik_sync.LOCK_KEY, "another-run", ex=60)

    result = await hik_sync.preview(db, portal)

    assert result.report.state == hik_sync.BUSY
    assert (result.acts, portal.calls) == ([], [])


# ---- the log says what the card cannot -------------------------------------------


async def test_a_code_held_by_somebody_elses_row_is_logged(db, hire, portal, monkeypatch):
    warned: list[str] = []
    monkeypatch.setattr(
        hik_sync,
        "logger",
        SimpleNamespace(
            warning=lambda message, *args: warned.append(message % args),
            error=lambda *a: None,
            info=lambda *a: None,
            debug=lambda *a: None,
        ),
    )
    await switch_on(db)
    olena = await hire("Коваленко Олена Петрівна")
    ivan = await hire("Бойко Іван")
    db.add(
        HikPerson(
            worker_id=olena.id,
            hik_code=ivan.code,
            status="pending",
            attempts=0,
            created_at=now_kyiv(),
            updated_at=now_kyiv(),
        )
    )
    await db.commit()

    await hik_sync.reconcile(db, portal)

    assert (
        f"[HIK] Worker {ivan.id} gets no mirror row: code {ivan.code} is held by worker {olena.id}"
        in warned
    )


# ---- amendment F: the face follows the ERP photo ---------------------------------


async def test_the_face_follows_the_erp_photo_from_none_to_each_new_version(db, hire, portal):
    await switch_on(db)
    olena = await hire("Коваленко Олена Петрівна")
    await hik_sync.reconcile(db, portal)
    row = (await mirror(db))[olena.code]
    assert (row.face_version, row.face_seen) == (None, False)
    assert not [call for call in portal.calls if call[0] == "upload_face"]
    assert hik_sync.face_line(row.face_version, None) == hik_sync.FACE_NO_PHOTO

    await give_photo(db, olena.id, version=1)
    first = await hik_sync.reconcile(db, portal)
    await new_photo(db, olena.id, version=2)
    second = await hik_sync.reconcile(db, portal)

    assert (first.faces, second.faces) == (1, 1)
    assert [call for call in portal.calls if call[0] == "upload_face"] == [
        ("upload_face", olena.code),
        ("upload_face", olena.code),
    ]
    assert (await mirror(db))[olena.code].face_version == 2
    assert (
        "Hik-Connect: обличчя надіслано — Коваленко Олена Петрівна (фото v2)"
        in await person_lines(db, olena.id)
    )


async def test_a_removed_photo_keeps_the_portal_face_and_the_next_one_goes_out(db, hire, portal):
    await switch_on(db)
    olena = await hire("Коваленко Олена Петрівна")
    await give_photo(db, olena.id, version=1)
    await hik_sync.reconcile(db, portal)
    await db.execute(delete(WorkerPhoto).where(WorkerPhoto.worker_id == olena.id))
    await db.commit()

    report = await hik_sync.reconcile(db, portal)

    assert (report.faces, report.failed) == (0, 0)
    assert portal.by_code(olena.code).face_bytes == b"\xff\xd8jpeg", "never taken from the door"
    row = (await mirror(db))[olena.code]
    assert row.face_version == 1
    assert hik_sync.face_line(row.face_version, None) == hik_sync.FACE_KEPT

    await give_photo(db, olena.id, version=2)
    again = await hik_sync.reconcile(db, portal)

    assert again.faces == 1
    assert (await mirror(db))[olena.code].face_version == 2


# ---- the doors: the hook, the job ----------------------------------------------


def test_wake_queues_one_run_after_the_response():
    queued = []
    hik_sync.wake(SimpleNamespace(add_task=lambda func, *a, **k: queued.append(func)))
    assert queued == [hik_sync.wake_now]


async def test_wake_now_never_raises_into_a_save(monkeypatch):
    reported = []

    async def broken():
        raise RuntimeError("the database went away")

    monkeypatch.setattr(hik_sync, "_run_until_settled", broken)
    monkeypatch.setattr(hik_sync, "report_exception", lambda e, **kw: reported.append(e))

    await hik_sync.wake_now()

    assert len(reported) == 1


async def test_a_wake_that_finds_the_lock_asks_the_running_one_to_go_again(monkeypatch):
    calls = []

    async def busy(db, gateway):
        calls.append(gateway)
        return hik_sync.SyncReport(state=hik_sync.BUSY)

    monkeypatch.setattr(hik_sync, "reconcile", busy)

    report = await hik_sync._run_until_settled()

    assert report.state == hik_sync.BUSY
    assert len(calls) == 1
    assert await redis_client.get(hik_sync.AGAIN_KEY) == "1"


async def test_the_running_one_goes_round_once_more_for_the_wake(monkeypatch):
    calls = []

    async def done(db, gateway):
        calls.append(gateway)
        return hik_sync.SyncReport(state=hik_sync.OK)

    monkeypatch.setattr(hik_sync, "reconcile", done)
    await redis_client.set(hik_sync.AGAIN_KEY, "1", ex=60)

    await hik_sync._run_until_settled()

    assert len(calls) == 2
    assert await redis_client.get(hik_sync.AGAIN_KEY) is None


async def test_archiving_a_card_wakes_the_sync(client, db, make_worker, auth_cookie, monkeypatch):
    woken = []

    async def record():
        woken.append(True)

    monkeypatch.setattr(hik_sync, "wake_now", record)
    director = await make_worker(role="super_admin", tg_chat_id="2000011")
    person = await make_worker(role="worker")
    plain = await make_worker(role="worker")

    refused = await client.delete(f"/api/v1/admin/worker/{person.id}", headers=auth_cookie(plain))
    assert refused.status_code == 403
    assert woken == []

    done = await client.delete(f"/api/v1/admin/worker/{person.id}", headers=auth_cookie(director))
    assert done.status_code == 200, done.text
    assert woken == [True]


@pytest.mark.parametrize("route", ["role", "apply-post-base"])
async def test_a_bundle_change_wakes_the_sync(
    client, db, make_worker, auth_cookie, monkeypatch, route
):
    """A card moved onto (or off) the outside-partner bundle changes who keeps
    the door; the change wakes the run rather than waiting for the job."""
    woken = []

    async def record():
        woken.append(True)

    monkeypatch.setattr(hik_sync, "wake_now", record)
    director = await make_worker(role="super_admin", tg_chat_id="2000012")
    person = await make_worker(role="senior")

    if route == "role":
        done = await client.put(
            f"/api/v1/admin/worker/{person.id}/role",
            json={"system_role": "worker"},
            headers=auth_cookie(director),
        )
    else:
        done = await client.post(
            f"/api/v1/admin/worker/{person.id}/rights/apply-post-base",
            headers=auth_cookie(director),
        )

    assert done.status_code == 200, done.text
    assert woken == [True]


# ---- the card's words -------------------------------------------------------------


def test_the_summary_names_only_what_happened():
    report = hik_sync.SyncReport(state=hik_sync.OK, added=2, revoked=1)
    assert hik_sync.summary(report) == "додано 2, доступ знято 1"
    assert hik_sync.summary(hik_sync.SyncReport(state=hik_sync.OK)) == "змін немає"
    pending = hik_sync.SyncReport(state=hik_sync.OK, faces_pending=True)
    assert hik_sync.summary(pending) == (
        "змін немає; обличчя: завантажено мостом / реєструється на терміналі"
    )
