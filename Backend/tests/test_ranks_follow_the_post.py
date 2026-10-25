"""«Л-2c» (`c7e3a1d9b620`): the raise, the seat and the post, run against rows.

The harness (`scripts/check_migration_repairs.py`, stage 32 of 35) proves this
migration over a database that has been through every other one. What it cannot
do is run the file twice from a dozen different starting shapes in a minute,
and every promise this migration makes is about a shape it did NOT find:
a rank a director set higher, a flag already true, a right ticked on by hand,
a person somebody deliberately seated where he is.

So the file is imported by path — `alembic/versions` is not a package, the
`test_k_schema.load()` idiom — and its two halves are called with the test's own
connection inside a savepoint. That is what `run_upgrade(bind)` and
`run_downgrade(bind)` exist for.

The world is planted by hand and, where the database already holds a row this
migration names, overwritten rather than inserted beside: the suite runs
against a database at `head`, which means against this migration's own work.
Every planted row is written inside the test's transaction and rolled back with
it, so resetting «Бригадир» here costs the next test nothing.
"""

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest
from sqlalchemy import text

from core.role_registry import BUILTIN_ROLES, refresh_roles, role_rank
from services.admin_rights import _same_rights

pytestmark = pytest.mark.db

VERSIONS = Path(__file__).resolve().parent.parent / "alembic" / "versions"


def load(stem: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(stem, VERSIONS / f"{stem}.py")
    assert spec and spec.loader, stem
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MIGRATION = load("c7e3a1d9b620_ranks_follow_the_post")


async def upgrade(db) -> None:
    await db.run_sync(lambda session: MIGRATION.run_upgrade(session.connection()))


async def downgrade(db) -> None:
    await db.run_sync(lambda session: MIGRATION.run_downgrade(session.connection()))


async def one(db, sql: str, **params):
    return (await db.execute(text(sql), params)).scalar()


async def rights_of(db, code: str) -> set[str]:
    rows = await db.execute(
        text("SELECT permission_code FROM role_permissions WHERE role_code = :code"),
        {"code": code},
    )
    return {row[0] for row in rows.all()}


async def set_rights(db, code: str, rights) -> None:
    """Exactly these rights on this bundle, whatever it held a moment ago."""
    await db.execute(text("DELETE FROM role_permissions WHERE role_code = :code"), {"code": code})
    for right in rights:
        await db.execute(
            text("INSERT INTO role_permissions (role_code, permission_code) VALUES (:code, :perm)"),
            {"code": code, "perm": right},
        )


async def plant_bundle(db, code: str, *, rank: int, flags: bool = True) -> None:
    """One builtin bundle as the image ships it, rows and rights.

    The migration reads these rows live — the whole point of copying from
    «Бригадир» rather than from a frozen list — so a director's edit on this
    database must not decide what the test is measuring.
    """
    await db.execute(
        text(
            "INSERT INTO roles (code, label_uk, rank, display_order, is_builtin, "
            "is_management, long_session, is_post_base) "
            "VALUES (:code, :label, :rank, :place, true, :flag, :flag, false) "
            "ON CONFLICT (code) DO UPDATE SET rank = EXCLUDED.rank, "
            "is_builtin = true, is_post_base = false, "
            "is_management = EXCLUDED.is_management, long_session = EXCLUDED.long_session"
        ),
        {
            "code": code,
            "label": BUILTIN_ROLES[code].label_uk,
            "rank": rank,
            "place": BUILTIN_ROLES[code].display_order,
            "flag": flags,
        },
    )
    await set_rights(db, code, [p.value for p in BUILTIN_ROLES[code].permissions])


async def plant_post(db, code: str, label: str, *, rank: int, rights: list[str]) -> str:
    """A dictionary row and the `post_{id}` clone every post has owned since D1."""
    spec_id = await one(
        db,
        "INSERT INTO specializations "
        "(code, label_uk, display_order, pay_rate_id, is_retired, default_role_code) "
        "VALUES (:code, :label, 10, (SELECT default_pay_rate_id FROM payroll_settings WHERE id = 1), false, 'worker') "
        "ON CONFLICT (code) DO UPDATE SET label_uk = EXCLUDED.label_uk, "
        "is_retired = false RETURNING id",
        code=code,
        label=label,
    )
    base = f"post_{spec_id}"
    await db.execute(
        text(
            "INSERT INTO roles (code, label_uk, rank, display_order, is_builtin, "
            "is_management, long_session, is_post_base) "
            "VALUES (:base, :label, :rank, 910, false, false, false, true) "
            "ON CONFLICT (code) DO UPDATE SET rank = EXCLUDED.rank, "
            "is_management = false, long_session = false, is_post_base = true, "
            "is_builtin = false"
        ),
        {"base": base, "label": label, "rank": rank},
    )
    await set_rights(db, base, rights)
    await db.execute(
        text("UPDATE specializations SET default_role_code = :base WHERE id = :id"),
        {"base": base, "id": spec_id},
    )
    return base


async def clear_the_stage(db, base: str) -> None:
    """Take this database's own people off the two shapes the migration reads.

    A developer's database has been through `head`, so «HR-менеджер» is already
    seeded and somebody may already be sitting on the group leader's base. Every
    count below is about the five people the fixture plants, so anybody else
    standing on those rows is moved aside — inside the savepoint, for the length
    of one test.
    """
    await db.execute(
        text(
            "UPDATE workers SET specialization = NULL "
            "WHERE specialization IN ('group_leader', 'hr_manager') "
            "AND id NOT BETWEEN 9791 AND 9799"
        )
    )
    await db.execute(
        text(
            "UPDATE workers SET system_role = 'worker' "
            "WHERE system_role = :base AND id NOT BETWEEN 9791 AND 9799"
        ),
        {"base": base},
    )
    clone = await one(db, "SELECT default_role_code FROM specializations WHERE code = 'hr_manager'")
    if clone is not None:
        await db.execute(
            text("UPDATE workers SET system_role = 'worker' WHERE system_role = :clone"),
            {"clone": clone},
        )
        await db.execute(text("DELETE FROM specializations WHERE code = 'hr_manager'"))
        await set_rights(db, clone, [])
        await db.execute(text("DELETE FROM roles WHERE code = :clone"), {"clone": clone})


async def plant_worker(
    db,
    worker_id: int,
    name: str,
    code: str,
    *,
    role: str,
    post: str | None,
    version: int = 1,
    granted: list[str] | None = None,
    revoked: list[str] | None = None,
    archived: bool = False,
) -> None:
    await db.execute(
        text(
            "INSERT INTO workers (id, full_name, unique_code, system_role, specialization, "
            "is_hidden, token_version, granted_permissions, revoked_permissions, archived_at) "
            "VALUES (:id, :name, :code, :role, :post, false, :version, :granted, :revoked, "
            ":archived)"
        ),
        {
            "id": worker_id,
            "name": name,
            "code": code,
            "role": role,
            "post": post,
            "version": version,
            "granted": granted or [],
            "revoked": revoked or [],
            "archived": "2026-09-01 10:00+03" if archived else None,
        },
    )


@pytest.fixture
async def world(db):
    """The plant as the census of 14.09.2026 found it, in five rows and three
    bundles: the group leader on «Бригадир», the head of HR carrying the same
    post on `hr`, somebody already seated from the dossier, a solderer a human
    put on «Бригадир» on purpose, and an archived card.

    The post's base starts at rank 2 with `export_salary` beside the two rights
    of «Працівник» — a shape only «Права посади» could have left, and the one
    every «raise-only, add-only» promise is measured against.
    """
    # The migration under test is frozen at 15.09.2026 and writes a post with
    # the `is_high_rate` flag c5e8a2f4d716 («Щ») later replaced by a rate. The
    # shape it wrote into comes back for this transaction only — DDL rolls back
    # with the fixture — so the frozen code runs against what it was written for.
    await db.execute(
        text(
            "ALTER TABLE specializations ADD COLUMN IF NOT EXISTS is_high_rate BOOLEAN "
            "NOT NULL DEFAULT false"
        )
    )
    await db.execute(text("ALTER TABLE specializations ALTER COLUMN pay_rate_id DROP NOT NULL"))
    for code, rank in (("worker", 0), ("sub_admin", 3), ("hr", 4)):
        await plant_bundle(db, code, rank=rank, flags=code != "worker")
    base = await plant_post(
        db,
        "group_leader",
        "Груп лідер",
        rank=2,
        rights=["print_labels", "view_own_logs", "export_salary"],
    )
    await clear_the_stage(db, base)
    await plant_worker(
        db,
        9791,
        "Груп Лідер Живий",
        "L2C-01",
        role="sub_admin",
        post="group_leader",
        version=7,
        granted=["access_control_panel"],
        revoked=["delete_workers"],
    )
    await plant_worker(
        db, 9792, "Кадровик З Посадою", "L2C-02", role="hr", post="group_leader", version=3
    )
    await plant_worker(
        db, 9793, "Груп Лідер Заздалегідь", "L2C-03", role=base, post="group_leader", version=5
    )
    await plant_worker(db, 9794, "Бригадир Вручну", "L2C-04", role="sub_admin", post="solderer")
    await plant_worker(
        db,
        9796,
        "Груп Лідер В Архіві",
        "L2C-06",
        role="sub_admin",
        post="group_leader",
        archived=True,
    )
    await db.flush()
    return base


class TestTheConstantsAreTheDecision:
    """Three literals carry the owner's words, and each is pinned to the code
    it was copied from — so the day the image moves, this file fails rather
    than the plant."""

    def test_the_rank_is_one_step_above_the_foreman(self):
        # «рангом выше, чем бригадир, на одну ступень» (owner, 12.09.2026).
        assert BUILTIN_ROLES["sub_admin"].rank + 1 == MIGRATION.LEAD_RANK

    def test_the_frozen_foreman_set_is_the_image_it_was_copied_from(self):
        # Not what the migration copies — that is read live — but what the
        # deploy log compares against before it says the two have drifted.
        # «Бригадир» gained `lead_everyone` from d4a8f2c6e917 («Х-6», 07.10.2026)
        # — a right that did not exist when the image was taken, and
        # `correct_production` from c9e4a7d2f158 («КЯ-4», 25.10.2026) the same way.
        assert set(MIGRATION.FOREMAN_SET_2026_09_14) == {
            permission.value for permission in BUILTIN_ROLES["sub_admin"].permissions
        } - {"lead_everyone", "correct_production"}

    def test_the_new_rank_ties_the_hr_manager_and_that_is_the_decision(self):
        # The price of the raise, stated in docs/auth.md rather than met as a
        # surprise: rank 4 does not clear rank 4, so the head of HR keeps every
        # other card on the plant and loses this one.
        assert role_rank("hr") == MIGRATION.LEAD_RANK


class TestTheRaise:
    async def test_the_base_takes_the_rank_the_flags_and_the_rights(self, db, world):
        await upgrade(db)

        assert await one(db, "SELECT rank FROM roles WHERE code = :c", c=world) == 4
        assert await one(
            db, "SELECT is_management AND long_session FROM roles WHERE code = :c", c=world
        )
        assert await rights_of(db, "sub_admin") <= await rights_of(db, world)

    async def test_running_it_twice_changes_nothing_the_second_time(self, db, world):
        await upgrade(db)
        first = await rights_of(db, world)
        version = await one(db, "SELECT token_version FROM workers WHERE id = 9793")

        await upgrade(db)

        assert await rights_of(db, world) == first
        # The bump is decided by the two UPDATEs' rowcounts, so a re-run signs
        # nobody out for a change it did not make.
        assert await one(db, "SELECT token_version FROM workers WHERE id = 9793") == version

    async def test_a_rank_a_director_set_higher_is_never_lowered(self, db, world):
        await db.execute(text("UPDATE roles SET rank = 5 WHERE code = :c"), {"c": world})

        await upgrade(db)

        assert await one(db, "SELECT rank FROM roles WHERE code = :c", c=world) == 5

    async def test_a_flag_already_true_is_never_cleared(self, db, world):
        # `sub_admin` carries both flags, so the OR can only raise here — the
        # case that matters is a post whose own flag is true beside a source
        # that is false, which is what this plants.
        await db.execute(
            text(
                "UPDATE roles SET is_management = false, long_session = false WHERE code = 'sub_admin'"
            )
        )
        await db.execute(
            text("UPDATE roles SET is_management = true, long_session = true WHERE code = :c"),
            {"c": world},
        )

        await upgrade(db)

        assert await one(
            db, "SELECT is_management AND long_session FROM roles WHERE code = :c", c=world
        )

    async def test_the_copy_adds_and_never_removes(self, db, world):
        await upgrade(db)

        # `export_salary` is not «Бригадир»'s, and it is still there: a right
        # ticked onto a post by hand is a decision, and this file adds only.
        assert "export_salary" in await rights_of(db, world)

    async def test_a_post_whose_base_is_a_builtin_bundle_is_left_alone(self, db, world):
        # Somebody pointed the dictionary row straight at «Бригадир». Cutting a
        # base out of nothing is a security decision a migration does not make,
        # so steps 1 and 3 are skipped and say so in the log.
        await db.execute(
            text(
                "UPDATE specializations SET default_role_code = 'sub_admin' WHERE code = 'group_leader'"
            )
        )

        await upgrade(db)

        assert await one(db, "SELECT rank FROM roles WHERE code = 'sub_admin'") == 3
        assert await one(db, "SELECT system_role FROM workers WHERE id = 9791") == "sub_admin"


class TestWhoMoves:
    async def test_the_group_leader_lands_on_the_posts_own_base(self, db, world):
        await upgrade(db)

        assert await one(db, "SELECT system_role FROM workers WHERE id = 9791") == world
        assert await one(db, "SELECT token_version FROM workers WHERE id = 9791") == 8
        assert await one(db, "SELECT role_notice_from FROM workers WHERE id = 9791") == "sub_admin"
        assert await one(db, "SELECT role_notice_at IS NOT NULL FROM workers WHERE id = 9791")

    async def test_and_keeps_both_personal_deviations(self, db, world):
        # `apply_post_rights` empties the two arrays and b6e4d9a2c751's chair
        # move emptied them; this file does neither, because owner decision 26
        # keeps the control panel a per-person tick and «К-N6» was built to
        # carry exactly that tick across a post change.
        await upgrade(db)

        assert await one(db, "SELECT granted_permissions FROM workers WHERE id = 9791") == [
            "access_control_panel"
        ]
        assert await one(db, "SELECT revoked_permissions FROM workers WHERE id = 9791") == [
            "delete_workers"
        ]

    async def test_and_nobody_else_moves(self, db, world):
        await upgrade(db)

        # A solderer a human seated on «Бригадир»; an archived group leader;
        # and the head of HR, whose bundle this file never touches.
        assert await one(db, "SELECT system_role FROM workers WHERE id = 9794") == "sub_admin"
        assert await one(db, "SELECT system_role FROM workers WHERE id = 9796") == "sub_admin"
        assert await one(db, "SELECT system_role FROM workers WHERE id = 9792") == "hr"
        assert await one(db, "SELECT token_version FROM workers WHERE id = 9792") == 3

    async def test_the_notice_is_stamped_only_on_whoever_moved(self, db, world):
        await upgrade(db)

        # 9793 was already sitting on the base: the rank and the rights moved
        # under him, so his cookies go — but a notice about a bundle change
        # that did not happen would overwrite a real one he may not have read.
        assert await one(db, "SELECT token_version FROM workers WHERE id = 9793") == 6
        assert await one(db, "SELECT role_notice_from IS NULL FROM workers WHERE id = 9793")

    async def test_the_move_is_signed_in_the_journal_a_deploy_signs(self, db, world):
        await upgrade(db)

        assert (
            await one(
                db,
                "SELECT count(*) FROM admin_action_logs WHERE action_type = 'Ролі' "
                "AND admin_name = 'Система (міграція)' AND description LIKE '%L2C-01%'",
            )
            == 1
        )
        # And in no other: worker_journal is the dossier history of what a
        # human did to a person.
        assert (
            await one(
                db,
                "SELECT count(*) FROM worker_journal WHERE actor_name = 'Система (міграція)'",
            )
            == 0
        )


class TestTheHrManagersPost:
    async def test_the_relabel_touches_only_the_hr_wearer(self, db, world):
        await upgrade(db)

        assert await one(db, "SELECT specialization FROM workers WHERE id = 9792") == "hr_manager"
        # Everybody else keeps «Груп лідер», the archived card included.
        assert (
            await one(
                db,
                "SELECT count(*) FROM workers WHERE specialization = 'group_leader'",
            )
            == 3
        )

    async def test_the_clone_is_the_bundle_she_already_wears(self, db, world):
        await upgrade(db)
        await refresh_roles(db)

        clone = await one(
            db, "SELECT default_role_code FROM specializations WHERE code = 'hr_manager'"
        )
        # All four axes: rights, rank, session length, management flag. So the
        # first dossier save on her card is the quiet branch of «К-N6» rather
        # than a demotion to a line worker.
        assert _same_rights("hr", clone)

    async def test_the_post_is_assignable_and_owns_its_own_bundle(self, db, world):
        await upgrade(db)

        assert await one(
            db,
            "SELECT NOT is_retired AND default_role_code = 'post_' || id::text "
            "FROM specializations WHERE code = 'hr_manager'",
        )


class TestTheWayBackDown:
    async def test_only_the_people_the_upgrade_moved_come_back(self, db, world):
        await upgrade(db)
        # A hire registered onto the post after the deploy: same bundle, no
        # notice, and the rollback has no business moving him.
        await plant_worker(
            db, 9795, "Новенький На Посаді", "L2C-05", role=world, post="group_leader"
        )

        await downgrade(db)

        assert await one(db, "SELECT system_role FROM workers WHERE id = 9791") == "sub_admin"
        assert await one(db, "SELECT role_notice_from IS NULL FROM workers WHERE id = 9791")
        assert await one(db, "SELECT system_role FROM workers WHERE id = 9795") == world

    async def test_the_rights_stay_under_a_live_wearer(self, db, world):
        await upgrade(db)

        # 9793 is still standing on the base after 9791 leaves it.
        await downgrade(db)

        assert await rights_of(db, "sub_admin") <= await rights_of(db, world)

    async def test_and_exactly_eleven_go_when_nobody_is_standing_there(self, db, world):
        await upgrade(db)
        await db.execute(text("UPDATE workers SET system_role = 'worker' WHERE id = 9793"))

        await downgrade(db)

        # «Бригадир»'s set minus «Працівник»'s floor: the two the post owned
        # before the deploy stay, and so does the hand-ticked one.
        assert await rights_of(db, world) == {"print_labels", "view_own_logs", "export_salary"}

    async def test_the_rank_and_the_flags_stay_because_nothing_stored_them(self, db, world):
        await upgrade(db)
        await db.execute(text("UPDATE workers SET system_role = 'worker' WHERE id = 9793"))

        await downgrade(db)

        assert await one(db, "SELECT rank FROM roles WHERE code = :c", c=world) == 4

    async def test_the_relabel_is_reversed_only_for_the_hr_wearer(self, db, world):
        await upgrade(db)
        # Somebody registered onto the new post since the deploy, wearing its
        # own clone rather than `hr`. He fails the second arm of the key and
        # keeps his post — which is what stops the row being deleted too.
        clone = await one(
            db, "SELECT default_role_code FROM specializations WHERE code = 'hr_manager'"
        )
        await plant_worker(db, 9799, "Кадровик Новий", "L2C-09", role=clone, post="hr_manager")

        await downgrade(db)

        assert await one(db, "SELECT specialization FROM workers WHERE id = 9792") == "group_leader"
        assert await one(db, "SELECT specialization FROM workers WHERE id = 9799") == "hr_manager"
        assert await one(db, "SELECT is_retired FROM specializations WHERE code = 'hr_manager'")

    async def test_and_the_post_goes_when_nobody_carries_it(self, db, world):
        await upgrade(db)
        clone = await one(
            db, "SELECT default_role_code FROM specializations WHERE code = 'hr_manager'"
        )

        await downgrade(db)

        assert await one(db, "SELECT count(*) FROM specializations WHERE code = 'hr_manager'") == 0
        # And the hidden bundle with it, in the order the RESTRICT foreign keys
        # police — a post base left behind is a row the registry warns about on
        # every refresh and nobody can reach to delete.
        assert await one(db, "SELECT count(*) FROM roles WHERE code = :c", c=clone) == 0
