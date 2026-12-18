"""«Доступи та офбординг» («И-5b»): the registry, the checklist, the reminder.

Decisions 5–8 and 10 of the «И-5» design (23.10.2026). What these tests hold:

  * the schema refuses what the design says it refuses, each refusal with its
    Ukrainian sentence (invariant 9), and no column could hold a secret;
  * archiving opens the checklist for a leaver and a failed trainee, never for
    a duplicate card, never for the owner's card, never twice;
  * the in-app steps are written done with the archive's own time; one step per
    held access, «Забрати» in 7 days for a retrieved one; the management pair;
  * a restore cancels; done / skip by the assignee or MANAGE_ACCESSES, a
    stranger refused, a skip without a reason refused; the holder row closes;
  * the 09:00 job groups the overdue steps, writes nothing to the network,
    closes the settled doors and re-raises;
  * the right is the two owners' (the shift lead is refused), holders are masked
    below the stealth gate, and the «Доступи» lines of a person's journal never
    reach a reader without the right; nor do the plant journal's (screen,
    period, count, workbook), and an access line never names a hidden person.
"""

import io
from datetime import date, datetime, timedelta

import openpyxl
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from core import badges
from core.timeutils import KYIV_TZ, now_kyiv
from core.worker_status import DISMISSED, DUPLICATE, INTERNSHIP_FAILED
from database.models import (
    AdminActionLog,
    HikPerson,
    HikSettings,
    Offboarding,
    OffboardingStep,
    SharedAccess,
    SharedAccessHolder,
    Worker,
    WorkerBadge,
    WorkerJournalEntry,
)
from main import CONSTRAINT_MESSAGES
from services import offboarding, shared_accesses
from services.admin_archive import archive, restore_worker
from services.director_journal import count_in_period

pytestmark = pytest.mark.db

BASE = "/api/v1/accesses"


async def make_access(db, owner, name="Пошта складу", *, kind="mailbox", rotation="manual"):
    row = SharedAccess(name=name, kind=kind, rotation=rotation, owner_worker_id=owner.id)
    db.add(row)
    await db.flush()
    return row


async def hold(db, access, person, granted_by=None):
    row = SharedAccessHolder(
        access_id=access.id,
        worker_id=person.id,
        granted_at=now_kyiv() - timedelta(days=30),
        granted_by_id=granted_by.id if granted_by else None,
    )
    db.add(row)
    await db.flush()
    return row


async def checklist_of(db, worker_id):
    return (
        await db.execute(
            select(Offboarding)
            .where(Offboarding.worker_id == worker_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


async def steps_of(db, offboarding_id):
    return list(
        (
            await db.execute(
                select(OffboardingStep)
                .where(OffboardingStep.offboarding_id == offboarding_id)
                .order_by(OffboardingStep.id)
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )


async def fresh(db, model, row_id):
    """The row as the database holds it now, not as this session last saw it."""
    return await db.get(model, row_id, populate_existing=True)


# --------------------------------------------------------------------------
# The schema
# --------------------------------------------------------------------------

NEW_KEYS = (
    "uq_shared_accesses_name",
    "ck_shared_accesses_name_not_blank",
    "ck_shared_accesses_kind",
    "ck_shared_accesses_rotation",
    "fk_shared_accesses_owner",
    "fk_shared_accesses_rotated_by",
    "uq_shared_access_holder_open",
    "ck_shared_access_holders_span",
    "fk_shared_access_holders_access",
    "fk_shared_access_holders_worker",
    "fk_shared_access_holders_granted_by",
    "ck_offboardings_status",
    "ck_offboardings_closed",
    "uq_offboardings_open",
    "fk_offboardings_worker",
    "ck_offboarding_steps_kind",
    "ck_offboarding_steps_status",
    "ck_offboarding_step_skip_note",
    "ck_offboarding_steps_done",
    "ck_offboarding_steps_access",
    "fk_offboarding_steps_offboarding",
    "fk_offboarding_steps_access",
    "fk_offboarding_steps_assignee",
    "fk_offboarding_steps_done_by",
)


def test_every_new_key_has_its_ukrainian_sentence():
    for name in NEW_KEYS:
        assert CONSTRAINT_MESSAGES.get(name), name
    assert CONSTRAINT_MESSAGES["uq_shared_accesses_name"] == "Доступ з такою назвою вже є"
    assert CONSTRAINT_MESSAGES["uq_shared_access_holder_open"] == "Ця людина вже тримає цей доступ"
    assert CONSTRAINT_MESSAGES["ck_offboarding_step_skip_note"] == "Поясніть, чому крок пропущено"


async def test_no_column_of_the_four_tables_could_hold_a_secret(db):
    """Decision 10: names, kinds, holders, dates and hints — never a secret."""
    rows = await db.execute(
        text(
            "SELECT column_name FROM information_schema.columns WHERE table_name IN "
            "('shared_accesses', 'shared_access_holders', 'offboardings', 'offboarding_steps')"
        )
    )
    columns = set(rows.scalars().all())
    for word in ("password", "secret", "token", "key_value", "credential"):
        assert not [c for c in columns if word in c], word


async def _refused(db, sql: str, params: dict) -> str:
    """The constraint name a write is refused by, inside a savepoint."""
    try:
        async with db.begin_nested():
            await db.execute(text(sql), params)
    except IntegrityError as error:
        return error.orig.diag.constraint_name  # type: ignore[union-attr]
    raise AssertionError(f"not refused: {sql}")


async def test_the_checks_refuse_what_the_design_refuses(db, make_worker):
    owner = await make_worker("super_admin")
    access = await make_access(db, owner)
    holder = await hold(db, access, owner)

    insert_access = (
        "INSERT INTO shared_accesses (name, kind, rotation, owner_worker_id) "
        "VALUES (:name, :kind, :rotation, :owner)"
    )
    base = {"name": "Інша", "kind": "mailbox", "rotation": "manual", "owner": owner.id}
    assert await _refused(db, insert_access, base | {"name": "Пошта складу"}) == (
        "uq_shared_accesses_name"
    )
    assert await _refused(db, insert_access, base | {"name": "  "}) == (
        "ck_shared_accesses_name_not_blank"
    )
    assert await _refused(db, insert_access, base | {"kind": "safe"}) == "ck_shared_accesses_kind"
    assert await _refused(db, insert_access, base | {"rotation": "never"}) == (
        "ck_shared_accesses_rotation"
    )
    assert await _refused(db, insert_access, base | {"owner": 987654}) == (
        "fk_shared_accesses_owner"
    )

    assert await _refused(
        db,
        "INSERT INTO shared_access_holders (access_id, worker_id) VALUES (:a, :w)",
        {"a": access.id, "w": owner.id},
    ) == ("uq_shared_access_holder_open")
    assert await _refused(
        db,
        "UPDATE shared_access_holders SET revoked_at = granted_at - interval '1 day' "
        "WHERE id = :id",
        {"id": holder.id},
    ) == ("ck_shared_access_holders_span")

    insert_list = (
        "INSERT INTO offboardings (worker_id, archived_at, status, closed_at) "
        "VALUES (:w, now(), :status, :closed)"
    )
    assert await _refused(
        db, insert_list, {"w": owner.id, "status": "lost", "closed": now_kyiv()}
    ) == ("ck_offboardings_status")
    assert await _refused(db, insert_list, {"w": owner.id, "status": "done", "closed": None}) == (
        "ck_offboardings_closed"
    )
    await db.execute(text(insert_list), {"w": owner.id, "status": "open", "closed": None})
    assert await _refused(db, insert_list, {"w": owner.id, "status": "open", "closed": None}) == (
        "uq_offboardings_open"
    )
    list_id = (
        await db.execute(text("SELECT id FROM offboardings WHERE worker_id = :w"), {"w": owner.id})
    ).scalar_one()

    insert_step = (
        "INSERT INTO offboarding_steps (offboarding_id, title, kind, access_id, "
        "assignee_worker_id, status, note, due_at, done_at) "
        "VALUES (:o, 'Крок', :kind, :access, :who, :status, :note, now(), :done)"
    )
    step = {
        "o": list_id,
        "kind": "vault",
        "access": None,
        "who": owner.id,
        "status": "open",
        "note": None,
        "done": None,
    }
    assert await _refused(db, insert_step, step | {"kind": "coffee"}) == (
        "ck_offboarding_steps_kind"
    )
    assert await _refused(db, insert_step, step | {"status": "maybe", "done": now_kyiv()}) == (
        "ck_offboarding_steps_status"
    )
    skipped = step | {"status": "skipped", "done": now_kyiv()}
    assert await _refused(db, insert_step, skipped) == "ck_offboarding_step_skip_note"
    assert await _refused(db, insert_step, skipped | {"note": "   "}) == (
        "ck_offboarding_step_skip_note"
    )
    assert await _refused(db, insert_step, step | {"status": "done"}) == (
        "ck_offboarding_steps_done"
    )
    assert await _refused(db, insert_step, step | {"kind": "access"}) == (
        "ck_offboarding_steps_access"
    )
    assert await _refused(db, insert_step, step | {"access": access.id}) == (
        "ck_offboarding_steps_access"
    )


async def test_the_journal_takes_the_new_code(db, make_worker):
    person = await make_worker()
    db.add(
        WorkerJournalEntry(
            worker_id=person.id, actor_name="Тест", action_type="access", details="Рядок"
        )
    )
    await db.flush()


# --------------------------------------------------------------------------
# The archive hook
# --------------------------------------------------------------------------


async def test_a_leaver_gets_a_checklist_with_the_in_app_steps_done(db, make_worker):
    boss = await make_worker("super_admin")
    leaver = await make_worker(full_name="Пішов Петро")
    db.add(
        WorkerBadge(
            worker_id=leaver.id, token_hash=badges.badge_hash("I5B-0001"), issued_at=now_kyiv()
        )
    )
    await db.flush()

    await archive(db, leaver, actor=boss, reason=DISMISSED)
    await db.flush()

    row = await checklist_of(db, leaver.id)
    assert row is not None
    steps = await steps_of(db, row.id)
    kinds = [s.kind for s in steps]
    assert kinds == ["sessions", "badge"], "only what existed: the sessions and the badge"
    for step in steps:
        assert step.status == "done"
        assert step.done_at == leaver.archived_at
        assert step.done_by_id == boss.id
    # Nothing outside the site to close: the list is its own proof.
    assert row.status == "done"
    assert row.closed_at == leaver.archived_at


async def test_one_step_per_held_access_with_its_due_time_and_owner(db, make_worker):
    boss = await make_worker("super_admin")
    keeper = await make_worker("sub_admin", full_name="Комірник Олег")
    leaver = await make_worker(full_name="Пішов Петро")
    mail = await make_access(db, keeper, "Пошта складу")
    key = await make_access(db, keeper, "Ключ від складу", kind="key", rotation="retrieve")
    own = await make_access(db, leaver, "Кабінет постачальника", kind="site_account")
    off = await make_access(db, keeper, "Вимкнений сервіс", kind="service")
    off.is_active = False
    for access in (mail, key, own, off):
        await hold(db, access, leaver)

    await archive(db, leaver, actor=boss, reason=DISMISSED)
    await db.flush()

    row = await checklist_of(db, leaver.id)
    steps = [s for s in await steps_of(db, row.id) if s.kind == "access"]
    by_title = {s.title: s for s in steps}
    assert set(by_title) == {
        "Змінити пароль скриньки Пошта складу",
        "Забрати: Ключ від складу",
        "Змінити пароль: Кабінет постачальника",
    }, "a switched-off access is not asked to be closed"
    archived_at = leaver.archived_at
    assert by_title["Змінити пароль скриньки Пошта складу"].due_at == archived_at + timedelta(
        hours=24
    )
    assert by_title["Забрати: Ключ від складу"].due_at == archived_at + timedelta(days=7)
    assert by_title["Змінити пароль скриньки Пошта складу"].assignee_worker_id == keeper.id
    # The owner IS the leaver: the step lands on whoever pressed the button.
    assert by_title["Змінити пароль: Кабінет постачальника"].assignee_worker_id == boss.id
    assert all(s.status == "open" for s in steps)
    assert row.status == "open"
    # A worker's post is no management post: no vault and Drive pair.
    assert not [s for s in await steps_of(db, row.id) if s.kind in ("vault", "drive")]


async def test_a_management_leaver_with_accesses_gets_the_vault_and_drive_pair(db, make_worker):
    boss = await make_worker("super_admin")
    foreman = await make_worker("sub_admin")
    await hold(db, await make_access(db, boss), foreman)

    await archive(db, foreman, actor=boss, reason=DISMISSED)
    await db.flush()

    row = await checklist_of(db, foreman.id)
    titles = {s.kind: s.title for s in await steps_of(db, row.id)}
    assert titles["vault"] == "Прибрати з організації у сховищі паролів"
    assert titles["drive"] == "Відкликати доступи до папок Google Диска"


async def test_a_management_leaver_holding_nothing_gets_no_pair(db, make_worker):
    boss = await make_worker("super_admin")
    foreman = await make_worker("sub_admin")

    await archive(db, foreman, actor=boss, reason=DISMISSED)
    await db.flush()

    row = await checklist_of(db, foreman.id)
    assert {s.kind for s in await steps_of(db, row.id)} == {"sessions"}


async def test_a_failed_trainee_gets_one_and_no_step_says_archive(db, make_worker):
    boss = await make_worker("super_admin")
    trainee = await make_worker(full_name="Стажер Іван")
    await hold(db, await make_access(db, boss), trainee)

    await archive(db, trainee, actor=boss, reason=INTERNSHIP_FAILED)
    await db.flush()

    row = await checklist_of(db, trainee.id)
    assert row is not None
    assert all("архів" not in s.title.lower() for s in await steps_of(db, row.id))


async def test_a_duplicate_card_gets_no_checklist(db, make_worker):
    boss = await make_worker("super_admin")
    twin = await make_worker()
    await hold(db, await make_access(db, boss), twin)

    await archive(db, twin, actor=boss, reason=DUPLICATE)
    await db.flush()

    assert await checklist_of(db, twin.id) is None


async def test_an_open_checklist_is_never_opened_twice(db, make_worker):
    boss = await make_worker("super_admin")
    leaver = await make_worker()
    await hold(db, await make_access(db, boss), leaver)
    first = await offboarding.open_checklist(
        db, leaver, actor=boss, archived_at=now_kyiv(), sessions=0, badge=False, seat=None
    )
    second = await offboarding.open_checklist(
        db, leaver, actor=boss, archived_at=now_kyiv(), sessions=0, badge=False, seat=None
    )
    assert first is not None
    assert second is None


async def test_the_owners_card_is_never_the_subject_of_a_checklist(db):
    owner = Worker(id=offboarding.OWNER_WORKER_ID, full_name="Власник", system_role="super_admin")
    assert (
        await offboarding.open_checklist(
            db, owner, actor=owner, archived_at=now_kyiv(), sessions=0, badge=False, seat=None
        )
        is None
    )


async def test_the_hik_door_is_open_until_the_sync_reads_it_closed(db, make_worker):
    boss = await make_worker("super_admin")
    leaver = await make_worker()
    db.add(
        HikSettings(
            id=1,
            enabled=True,
            department_id="dep-1",
            department_name="Prometeya",
            access_level_id="lvl-1",
            access_level_name="Prometeya",
        )
    )
    door = HikPerson(worker_id=leaver.id, hik_code="E0009901", status="active", attempts=0)
    db.add(door)
    await db.flush()

    await archive(db, leaver, actor=boss, reason=DISMISSED)
    await db.flush()
    row = await checklist_of(db, leaver.id)
    hik = next(s for s in await steps_of(db, row.id) if s.kind == "hik")
    assert hik.status == "open", "the door is open until the sync reads it closed"
    assert row.status == "open"

    door.status = "revoked"
    door.last_synced_at = now_kyiv()
    await db.flush()
    closed = await offboarding.close_settled_doors(db, now_kyiv())
    await db.flush()

    assert closed == 1
    hik = await fresh(db, OffboardingStep, hik.id)
    assert hik.status == "done"
    assert hik.done_by_id is None
    row = await fresh(db, Offboarding, row.id)
    assert row.status == "done"


async def test_restore_cancels_the_open_checklist_and_keeps_its_steps(db, make_worker):
    boss = await make_worker("super_admin")
    leaver = await make_worker()
    await hold(db, await make_access(db, boss), leaver)
    await archive(db, leaver, actor=boss, reason=DISMISSED)
    await db.commit()
    row = await checklist_of(db, leaver.id)
    before = len(await steps_of(db, row.id))

    await restore_worker(db, leaver.id, boss)

    row = await fresh(db, Offboarding, row.id)
    assert row.status == "cancelled"
    assert row.closed_at is not None
    assert len(await steps_of(db, row.id)) == before, "no step is deleted"
    lines = (
        await db.execute(
            select(WorkerJournalEntry.details).where(
                WorkerJournalEntry.worker_id == leaver.id,
                WorkerJournalEntry.action_type == "access",
            )
        )
    ).scalars()
    assert "Список офбордингу скасовано - повернувся" in list(lines)


# --------------------------------------------------------------------------
# Done and skip
# --------------------------------------------------------------------------


async def _leaver_with_a_step(db, make_worker, *, owner_role="sub_admin", rotation="manual"):
    boss = await make_worker("super_admin")
    owner = await make_worker(owner_role, full_name="Власник Доступу")
    leaver = await make_worker(full_name="Пішов Петро")
    access = await make_access(db, owner, rotation=rotation)
    await hold(db, access, leaver)
    await archive(db, leaver, actor=boss, reason=DISMISSED)
    await db.commit()
    row = await checklist_of(db, leaver.id)
    step = next(s for s in await steps_of(db, row.id) if s.kind == "access")
    return boss, owner, leaver, access, row, step


async def test_the_assignee_completes_their_step_and_the_holder_row_closes(
    db, client, make_worker, auth_cookie
):
    _, owner, leaver, access, row, step = await _leaver_with_a_step(db, make_worker)

    response = await client.post(f"{BASE}/steps/{step.id}/done", headers=auth_cookie(owner))

    assert response.status_code == 200, response.text
    assert response.json()["data"] == {"status": "done", "checklist_closed": True}
    assert (await fresh(db, OffboardingStep, step.id)).status == "done"
    holder = (
        await db.execute(
            select(SharedAccessHolder)
            .where(SharedAccessHolder.worker_id == leaver.id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    assert holder.revoked_at is not None
    assert (await fresh(db, SharedAccess, access.id)).last_rotated_at is not None
    assert (await fresh(db, Offboarding, row.id)).status == "done"
    logged = (
        await db.execute(
            select(AdminActionLog.description).where(AdminActionLog.action_type == "Доступи")
        )
    ).scalars()
    assert (
        "Пароль скриньки Пошта складу змінено вручну за посиланням; "
        "Пішов Петро: «Змінити пароль скриньки Пошта складу» - виконано"
    ) in list(logged)


async def test_a_manage_accesses_holder_completes_anybodys_step(
    db, client, make_worker, auth_cookie
):
    boss, *_, step = await _leaver_with_a_step(db, make_worker)

    response = await client.post(f"{BASE}/steps/{step.id}/done", headers=auth_cookie(boss))

    assert response.status_code == 200, response.text


async def test_a_stranger_is_refused(db, client, make_worker, auth_cookie):
    *_, step = await _leaver_with_a_step(db, make_worker)
    stranger = await make_worker("sub_admin")
    lead = await make_worker("shift_lead")

    for person in (stranger, lead):
        response = await client.post(f"{BASE}/steps/{step.id}/done", headers=auth_cookie(person))
        assert response.status_code == 403, response.text


async def test_a_skip_without_a_reason_is_refused_and_with_one_is_kept(
    db, client, make_worker, auth_cookie
):
    _, owner, _, access, _, step = await _leaver_with_a_step(db, make_worker)

    for body in ({}, {"note": "   "}):
        refused = await client.post(
            f"{BASE}/steps/{step.id}/skip", json=body, headers=auth_cookie(owner)
        )
        assert refused.status_code == 422
        assert refused.json()["detail"] == "Поясніть, чому крок пропущено"

    kept = await client.post(
        f"{BASE}/steps/{step.id}/skip",
        json={"note": "Пароль він не знав"},
        headers=auth_cookie(owner),
    )
    assert kept.status_code == 200, kept.text
    done = await fresh(db, OffboardingStep, step.id)
    assert (done.status, done.note) == ("skipped", "Пароль він не знав")
    # A skip is no rotation: the date stays as it was.
    assert (await fresh(db, SharedAccess, access.id)).last_rotated_at is None

    again = await client.post(f"{BASE}/steps/{step.id}/done", headers=auth_cookie(owner))
    assert again.status_code == 409


async def test_a_cancelled_checklist_takes_no_more_marks(db, client, make_worker, auth_cookie):
    boss, _, leaver, _, _, step = await _leaver_with_a_step(db, make_worker)
    await restore_worker(db, leaver.id, boss)

    response = await client.post(f"{BASE}/steps/{step.id}/done", headers=auth_cookie(boss))

    assert response.status_code == 409
    assert response.json()["detail"] == "Список скасовано - людина повернулася на роботу"


async def test_the_person_card_shows_a_stranger_only_their_own_steps(
    db, client, make_worker, auth_cookie
):
    boss, owner, leaver, *_ = await _leaver_with_a_step(db, make_worker)
    stranger = await make_worker("sub_admin")

    whole = await client.get(f"{BASE}/offboardings/worker/{leaver.id}", headers=auth_cookie(boss))
    mine = await client.get(f"{BASE}/offboardings/worker/{leaver.id}", headers=auth_cookie(owner))
    none = await client.get(
        f"{BASE}/offboardings/worker/{leaver.id}", headers=auth_cookie(stranger)
    )

    assert len(whole.json()["data"][0]["steps"]) > 1
    assert [s["title"] for s in mine.json()["data"][0]["steps"]] == [
        "Змінити пароль скриньки Пошта складу"
    ]
    assert mine.json()["data"][0]["steps"][0]["can_act"] is True
    assert none.json()["data"] == []


# --------------------------------------------------------------------------
# The 09:00 reminder
# --------------------------------------------------------------------------


@pytest.fixture
def outbox(monkeypatch):
    sent: list[tuple[str, str]] = []

    async def record(chat_id, text, **kwargs):
        sent.append((chat_id, text))
        return True

    monkeypatch.setattr(offboarding, "send_message", record)
    return sent


async def test_the_reminder_groups_the_overdue_steps_per_assignee(db, make_worker, outbox):
    boss = await make_worker("super_admin", tg_chat_id="5000001")
    keeper = await make_worker("sub_admin", full_name="Комірник Олег", tg_chat_id="5000002")
    leaver = await make_worker(full_name="Пішов Петро")
    await hold(db, await make_access(db, keeper, "Пошта складу"), leaver)
    await hold(db, await make_access(db, keeper, "Ключ", kind="key", rotation="retrieve"), leaver)
    await archive(db, leaver, actor=boss, reason=DISMISSED)
    await db.commit()

    # A day and a half later: the mailbox is overdue, the key (7 days) is not.
    counts = await offboarding.send_overdue_reminders(db, moment=now_kyiv() + timedelta(hours=36))

    assert counts["overdue"] == 1
    assert counts["assignees"] == 1
    to_keeper = [t for chat, t in outbox if chat == "5000002"]
    assert len(to_keeper) == 1
    assert "Змінити пароль скриньки Пошта складу" in to_keeper[0]
    assert "Забрати: Ключ" not in to_keeper[0]
    to_boss = [t for chat, t in outbox if chat == "5000001"]
    assert len(to_boss) == 1, "one summary to the registry keeper"
    assert "відповідає Комірник Олег" in to_boss[0]


async def test_nothing_overdue_sends_nothing(db, make_worker, outbox):
    boss = await make_worker("super_admin", tg_chat_id="5000003")
    leaver = await make_worker()
    await hold(db, await make_access(db, boss), leaver)
    await archive(db, leaver, actor=boss, reason=DISMISSED)
    await db.commit()

    counts = await offboarding.send_overdue_reminders(db, moment=now_kyiv() + timedelta(hours=1))

    assert counts["overdue"] == 0
    assert outbox == []


async def test_the_job_re_raises_after_logging(monkeypatch):
    async def broken(db, **kwargs):
        raise RuntimeError("база впала")

    monkeypatch.setattr(offboarding, "send_overdue_reminders", broken)
    with pytest.raises(RuntimeError):
        await offboarding.remind_overdue()


def test_the_conftest_stub_covers_the_module():
    """Invariant 26: the module imports `send_message` by name, so the autouse
    stub must patch it there — the swallow, not the real sender, is in place."""
    assert offboarding.send_message.__name__ == "swallow"


# --------------------------------------------------------------------------
# The right, the registry, the masks
# --------------------------------------------------------------------------


async def test_the_shift_lead_is_refused_the_registry(client, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    director = await make_worker("super_admin")
    programmer = await make_worker("programmer")

    assert (await client.get(BASE, headers=auth_cookie(lead))).status_code == 403
    assert (await client.get(f"{BASE}/offboardings", headers=auth_cookie(lead))).status_code == 403
    assert (await client.get(BASE, headers=auth_cookie(director))).status_code == 200
    assert (await client.get(BASE, headers=auth_cookie(programmer))).status_code == 200


async def test_the_card_round_trip(db, client, make_worker, auth_cookie):
    director = await make_worker("super_admin")
    keeper = await make_worker("sub_admin", full_name="Комірник Олег")
    headers = auth_cookie(director)

    empty = await client.get(BASE, headers=headers)
    assert empty.json()["data"]["accesses"] == []

    created = await client.post(
        BASE,
        json={
            "name": "  Пошта складу  ",
            "kind": "mailbox",
            "rotation": "manual",
            "owner_worker_id": keeper.id,
            "vault_item_hint": "Офіс / Пошта складу",
        },
        headers=headers,
    )
    assert created.status_code == 200, created.text
    access_id = created.json()["data"]["id"]

    twice = await client.post(
        BASE,
        json={
            "name": "Пошта складу",
            "kind": "mailbox",
            "rotation": "manual",
            "owner_worker_id": keeper.id,
        },
        headers=headers,
    )
    assert twice.status_code == 409
    assert twice.json()["detail"] == "Доступ з такою назвою вже є"
    nameless = await client.post(
        BASE,
        json={"name": " ", "kind": "mailbox", "rotation": "manual", "owner_worker_id": keeper.id},
        headers=headers,
    )
    assert nameless.status_code == 422
    ownerless = await client.post(
        BASE, json={"name": "Х", "kind": "mailbox", "rotation": "manual"}, headers=headers
    )
    assert ownerless.json()["detail"] == "Назвіть відповідального за цей доступ"

    added = await client.post(
        f"{BASE}/{access_id}/holders", json={"worker_id": keeper.id}, headers=headers
    )
    assert added.status_code == 200, added.text
    again = await client.post(
        f"{BASE}/{access_id}/holders", json={"worker_id": keeper.id}, headers=headers
    )
    assert again.status_code == 409
    assert again.json()["detail"] == "Ця людина вже тримає цей доступ"

    rotated = await client.post(f"{BASE}/{access_id}/rotated", headers=headers)
    assert rotated.status_code == 200

    card = (await client.get(BASE, headers=headers)).json()["data"]
    row = card["accesses"][0]
    assert row["name"] == "Пошта складу"
    assert row["owner"]["full_name"] == "Комірник Олег"
    assert row["last_rotated_at"] is not None
    assert [h["person"]["id"] for h in row["holders"]] == [keeper.id]
    assert keeper.id in [p["id"] for p in card["people"]]

    closed = await client.post(
        f"{BASE}/holders/{added.json()['data']['holder_id']}/close", headers=headers
    )
    assert closed.status_code == 200
    closed_twice = await client.post(
        f"{BASE}/holders/{added.json()['data']['holder_id']}/close", headers=headers
    )
    assert closed_twice.status_code == 409
    after = (await client.get(BASE, headers=headers)).json()["data"]["accesses"][0]
    assert after["holders"] == []


async def test_a_retrieved_access_has_no_password_to_mark(db, client, make_worker, auth_cookie):
    director = await make_worker("super_admin")
    key = await make_access(db, director, "Ключ", kind="key", rotation="retrieve")
    await db.commit()

    response = await client.post(f"{BASE}/{key.id}/rotated", headers=auth_cookie(director))

    assert response.status_code == 422


async def test_a_hidden_holder_is_masked_below_the_stealth_gate(db, make_worker):
    director = await make_worker("super_admin")
    granted = await make_worker("sub_admin", granted_permissions=["manage_accesses"])
    hidden = await make_worker(full_name="Прихований Павло", is_hidden=True)
    access = await make_access(db, director)
    await hold(db, access, hidden)

    seen = await shared_accesses.registry(db, director)
    masked = await shared_accesses.registry(db, granted)

    assert seen["accesses"][0]["holders"][0]["person"]["full_name"] == "Прихований Павло"
    chip = masked["accesses"][0]["holders"][0]["person"]
    assert chip == {"id": None, "full_name": "приховано", "spec_order": None, "archived": False}
    assert hidden.id not in [p["id"] for p in masked["people"]]


async def test_the_access_lines_of_a_journal_need_the_right(db, client, make_worker, auth_cookie):
    director = await make_worker("super_admin")
    # «Ж-14»: a journal reader without MANAGE_ACCESSES, so a foreman handed
    # the journal of acts with people; VIEW_ALL_LOGS alone no longer opens it.
    foreman = await make_worker("sub_admin", granted_permissions=["view_people_logs"])
    person = await make_worker()
    access = await make_access(db, director)
    await db.commit()
    await shared_accesses.add_holder(db, director, access.id, person.id)

    url = f"/api/v1/admin/worker/{person.id}/journal"
    for_director = (await client.get(url, headers=auth_cookie(director))).json()["data"]
    for_foreman = (await client.get(url, headers=auth_cookie(foreman))).json()["data"]

    assert "access" in [line["action_type"] for line in for_director]
    assert "access" not in [line["action_type"] for line in for_foreman]


# --- the plant journal: «Доступи» lines only for MANAGE_ACCESSES ---------------

JOURNAL = "/api/v1/director/action-logs"
JOURNAL_EXPORT = "/api/v1/director/action-logs/export.xlsx"
MARCH_2009 = {"date_from": "2009-03-10", "date_to": "2009-03-14"}


async def journal_lines(db, at, *, access_text, other_texts):
    """One «Доступи» line and some others, a minute apart from `at`."""
    entries = [
        AdminActionLog(admin_name="Директор", action_type="Доступи", description=access_text)
    ]
    entries += [
        AdminActionLog(admin_name="Директор", action_type="Явка", description=other)
        for other in other_texts
    ]
    for minute, entry in enumerate(entries):
        entry.timestamp = at + timedelta(minutes=minute)
        db.add(entry)
    await db.commit()


def workbook_lines(content: bytes) -> tuple[str, list[str]]:
    ws = openpyxl.load_workbook(io.BytesIO(content)).active
    return ws["A2"].value, [row[2] for row in ws.iter_rows(min_row=4, values_only=True)]


async def test_the_journal_screen_shows_access_lines_only_to_the_right(
    db, client, make_worker, auth_cookie
):
    director = await make_worker("super_admin")
    lead = await make_worker("shift_lead")
    await journal_lines(
        db,
        now_kyiv() + timedelta(minutes=5),
        access_text="Тримач: надано доступ «Пошта складу (екран)»",
        other_texts=["Відмітив зміну (екран)"],
    )

    for_lead = await client.get(JOURNAL, headers=auth_cookie(lead))
    for_director = await client.get(JOURNAL, headers=auth_cookie(director))

    assert for_lead.status_code == 200, for_lead.text
    assert "Відмітив зміну (екран)" in [row["desc"] for row in for_lead.json()["data"]]
    assert not [row for row in for_lead.json()["data"] if row["action"] == "Доступи"]
    assert "Тримач: надано доступ «Пошта складу (екран)»" in [
        row["desc"] for row in for_director.json()["data"]
    ]


async def test_the_journal_period_and_its_count_leave_access_lines_out(
    db, client, make_worker, auth_cookie
):
    director = await make_worker("super_admin")
    lead = await make_worker("shift_lead")
    await journal_lines(
        db,
        datetime(2009, 3, 12, 10, 0, tzinfo=KYIV_TZ),
        access_text="Тримач: доступ «Пошта складу (період)» закрито",
        other_texts=["Перша (період)", "Друга (період)"],
    )

    lead_page = (await client.get(JOURNAL, params=MARCH_2009, headers=auth_cookie(lead))).json()
    boss_page = (await client.get(JOURNAL, params=MARCH_2009, headers=auth_cookie(director))).json()

    assert [row["action"] for row in lead_page["data"]] == ["Явка", "Явка"]
    assert lead_page["total"] == 2, "the total counts only what the list shows"
    assert boss_page["total"] == 3
    assert "Доступи" in [row["action"] for row in boss_page["data"]]
    first, last = date(2009, 3, 10), date(2009, 3, 14)
    assert await count_in_period(db, first, last, reader=lead) == 2
    assert await count_in_period(db, first, last, reader=director) == 3
    assert await count_in_period(db, first, last, reader=None) == 2


async def test_the_journal_workbook_leaves_access_lines_out_without_the_right(
    db, client, make_worker, auth_cookie
):
    director = await make_worker("super_admin")
    lead = await make_worker("shift_lead")
    await journal_lines(
        db,
        datetime(2009, 3, 13, 10, 0, tzinfo=KYIV_TZ),
        access_text="Тримач: «Змінити пароль: Пошта складу (файл)» - виконано",
        other_texts=["Рядок файлу"],
    )

    for_lead = await client.get(JOURNAL_EXPORT, params=MARCH_2009, headers=auth_cookie(lead))
    for_director = await client.get(
        JOURNAL_EXPORT, params=MARCH_2009, headers=auth_cookie(director)
    )

    assert for_lead.status_code == 200, for_lead.text
    assert workbook_lines(for_lead.content) == ("Записів: 1.", ["Явка"])
    summary, actions = workbook_lines(for_director.content)
    assert summary == "Записів: 2."
    assert sorted(actions) == ["Доступи", "Явка"]


async def test_a_hidden_person_is_never_named_in_an_access_line(db, make_worker):
    director = await make_worker("super_admin")
    hidden = await make_worker(full_name="Прихований Павло", is_hidden=True)
    await db.commit()

    access_id = await shared_accesses.create_access(
        db,
        director,
        name="Кабінет постачальника (стелс)",
        kind="service",
        rotation="manual",
        owner_worker_id=hidden.id,
        vault_item_hint=None,
        notes=None,
    )
    await shared_accesses.add_holder(db, director, access_id, hidden.id)

    lines = (
        (
            await db.execute(
                select(AdminActionLog.description).where(
                    AdminActionLog.action_type == "Доступи",
                    AdminActionLog.description.contains("(стелс)"),
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(lines) == 2
    # Masked when written, so no reader of the plant journal -- a personal
    # MANAGE_ACCESSES grant below the stealth gate included -- can read it.
    assert all("Прихований Павло" not in line for line in lines)
    assert all("приховано" in line for line in lines)


# --------------------------------------------------------------------------
# «И-5f»: the shared mailbox rotated by hand behind a link («В-45» ★ a)
# --------------------------------------------------------------------------


async def _mailbox_leaver(db, make_worker, *, address="sklad@prometeya.test", rotation="manual"):
    boss = await make_worker("super_admin")
    owner = await make_worker("sub_admin", full_name="Власник Скриньки")
    leaver = await make_worker(full_name="Пішов Петро")
    access = SharedAccess(
        name="Пошта складу",
        kind="mailbox",
        rotation=rotation,
        owner_worker_id=owner.id,
        account_address=address,
        vault_item_hint="Офіс / Пошта складу",
    )
    db.add(access)
    await db.flush()
    await hold(db, access, leaver)
    await archive(db, leaver, actor=boss, reason=DISMISSED)
    await db.commit()
    row = await checklist_of(db, leaver.id)
    step = next(s for s in await steps_of(db, row.id) if s.kind == "access")
    return boss, owner, leaver, access, step


async def _drawn_access_step(client, headers, leaver_id):
    answer = await client.get(f"{BASE}/offboardings/worker/{leaver_id}", headers=headers)
    assert answer.status_code == 200, answer.text
    return next(s for s in answer.json()["data"][0]["steps"] if s["kind"] == "access")


async def test_a_mailbox_step_names_the_address_and_draws_the_hand_rotation(
    db, client, make_worker, auth_cookie
):
    boss, _, leaver, _, step = await _mailbox_leaver(db, make_worker)

    assert step.title == "Змінити пароль скриньки sklad@prometeya.test"
    drawn = await _drawn_access_step(client, auth_cookie(boss), leaver.id)
    assert drawn["mailbox"] == {
        "address": "sklad@prometeya.test",
        "console_url": "https://admin.google.com/ac/users?q=sklad@prometeya.test",
        "vault_item_hint": "Офіс / Пошта складу",
    }
    assert drawn["auto"] is None, "the API path stays dark (В-45)"


async def test_a_mailbox_without_an_address_links_to_the_users_list(
    db, client, make_worker, auth_cookie
):
    boss, _, leaver, _, step = await _mailbox_leaver(db, make_worker, address=None)

    assert step.title == "Змінити пароль скриньки Пошта складу"
    drawn = await _drawn_access_step(client, auth_cookie(boss), leaver.id)
    assert drawn["mailbox"]["address"] is None
    assert drawn["mailbox"]["console_url"] == "https://admin.google.com/ac/users"


async def test_a_service_step_has_no_hand_rotation(db, client, make_worker, auth_cookie):
    boss = await make_worker("super_admin")
    leaver = await make_worker(full_name="Пішов Петро")
    cabinet = await make_access(db, boss, "Кабінет постачальника", kind="site_account")
    await hold(db, cabinet, leaver)
    await archive(db, leaver, actor=boss, reason=DISMISSED)
    await db.commit()
    row = await checklist_of(db, leaver.id)
    step = next(s for s in await steps_of(db, row.id) if s.kind == "access")

    drawn = await _drawn_access_step(client, auth_cookie(boss), leaver.id)
    assert drawn["mailbox"] is None
    refused = await client.post(f"{BASE}/steps/{step.id}/password", headers=auth_cookie(boss))
    assert refused.status_code == 422
    assert refused.json()["detail"] == offboarding.NOT_A_MAILBOX


async def test_the_password_is_read_once_and_written_nowhere(db, client, make_worker, auth_cookie):
    boss, owner, leaver, _, step = await _mailbox_leaver(db, make_worker)

    first = await client.post(f"{BASE}/steps/{step.id}/password", headers=auth_cookie(owner))
    assert first.status_code == 200, first.text
    assert first.headers["cache-control"] == "no-store"
    password = first.json()["data"]["password"]
    assert len(password) == 20
    second = await client.post(f"{BASE}/steps/{step.id}/password", headers=auth_cookie(owner))
    again = second.json()["data"]["password"]
    assert again != password, "a second press is a new password"

    done = await client.post(f"{BASE}/steps/{step.id}/done", headers=auth_cookie(owner))
    assert done.status_code == 200, done.text
    for answer in (
        done,
        await client.get(BASE, headers=auth_cookie(boss)),
        await client.get(f"{BASE}/offboardings/worker/{leaver.id}", headers=auth_cookie(boss)),
        await client.get(f"{BASE}/offboardings", headers=auth_cookie(boss)),
    ):
        assert password not in answer.text
        assert again not in answer.text
    dump = (
        await db.execute(
            text(
                "SELECT string_agg(t::text, ' ') FROM ("
                "SELECT row_to_json(a) AS t FROM shared_accesses a UNION ALL "
                "SELECT row_to_json(s) FROM offboarding_steps s UNION ALL "
                "SELECT row_to_json(l) FROM admin_action_logs l UNION ALL "
                "SELECT row_to_json(j) FROM worker_journal j) everything"
            )
        )
    ).scalar_one()
    assert password not in dump
    assert again not in dump


async def test_the_password_needs_the_assignee_or_the_right_and_an_open_step(
    db, client, make_worker, auth_cookie
):
    boss, owner, _, _, step = await _mailbox_leaver(db, make_worker)
    stranger = await make_worker("sub_admin")

    refused = await client.post(f"{BASE}/steps/{step.id}/password", headers=auth_cookie(stranger))
    assert refused.status_code == 403
    by_boss = await client.post(f"{BASE}/steps/{step.id}/password", headers=auth_cookie(boss))
    assert by_boss.status_code == 200

    await client.post(f"{BASE}/steps/{step.id}/done", headers=auth_cookie(owner))
    closed = await client.post(f"{BASE}/steps/{step.id}/password", headers=auth_cookie(owner))
    assert closed.status_code == 409
    assert closed.json()["detail"] == offboarding.STEP_CLOSED


async def test_password_changed_records_when_who_and_manual(db, client, make_worker, auth_cookie):
    # A row the old card left automatic: done by a person, it is done by hand.
    boss, owner, _, access, step = await _mailbox_leaver(db, make_worker, rotation="api_google")

    done = await client.post(f"{BASE}/steps/{step.id}/done", headers=auth_cookie(owner))

    assert done.status_code == 200, done.text
    row = await fresh(db, SharedAccess, access.id)
    assert row.last_rotated_at is not None
    assert row.last_rotated_by_id == owner.id
    assert row.rotation == "manual"
    logged = list(
        (
            await db.execute(
                select(AdminActionLog.description)
                .where(AdminActionLog.action_type == "Доступи")
                .order_by(AdminActionLog.id)
            )
        ).scalars()
    )
    assert (
        "Пароль скриньки sklad@prometeya.test змінено вручну за посиланням; Пішов Петро: "
        "«Змінити пароль скриньки sklad@prometeya.test» - виконано"
    ) in logged
    card = (await client.get(BASE, headers=auth_cookie(boss))).json()["data"]["accesses"][0]
    assert card["rotation"] == "manual"
    assert card["last_rotated_by"]["full_name"] == "Власник Скриньки"


async def test_marked_on_the_card_records_who(db, client, make_worker, auth_cookie):
    director = await make_worker("super_admin", full_name="Директор Іван")
    mail = await make_access(db, director)
    await db.commit()

    marked = await client.post(f"{BASE}/{mail.id}/rotated", headers=auth_cookie(director))

    assert marked.status_code == 200
    assert (await fresh(db, SharedAccess, mail.id)).last_rotated_by_id == director.id
    card = (await client.get(BASE, headers=auth_cookie(director))).json()["data"]["accesses"][0]
    assert card["last_rotated_by"]["full_name"] == "Директор Іван"


async def test_a_never_rotated_access_names_nobody(db, client, make_worker, auth_cookie):
    director = await make_worker("super_admin")
    await make_access(db, director)
    await db.commit()

    card = (await client.get(BASE, headers=auth_cookie(director))).json()["data"]["accesses"][0]
    assert card["last_rotated_by"] is None
