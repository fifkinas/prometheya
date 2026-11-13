"""a7d2e9c4b163 («Р-15», «Р-16», «Р-20»): the constants it froze and the rules it added.

Two halves. The first reads the migration as a module and holds its frozen
copies against the living code they were copied from — a migration has to
reproduce 24 September 2026 forever, so it spells its literals out, and the
price of that is a file that can silently drift from the map it was copied out
of. Each pin below names what drift would cost.

The second half tries every constraint the file added against a row it has to
throw out, and asserts the refusal by the constraint's NAME — that name is what
`integrity_error_handler` looks up in CONSTRAINT_MESSAGES, so a refusal from
the wrong constraint puts the wrong sentence on a director's screen. Rows go in
as raw SQL inside a savepoint: the ORM is not the only writer these rules exist
against, and the test's own transaction has to survive each refusal.
"""

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from core.permissions import PERMISSION_LABELS, Permission
from core.print_roles import LABEL_SERIES_BY_GROUP, print_role_for
from core.role_registry import BUILTIN_ROLES, SUPERVISOR_RANK, refresh_roles
from main import CONSTRAINT_MESSAGES
from services.foreman_service import FROZEN_SENIOR_TRADES

# asyncio_mode is `auto` (pytest.ini), so async tests need no marker of their own.
pytestmark = pytest.mark.db

VERSIONS = Path(__file__).resolve().parent.parent / "alembic" / "versions"
STEM = "a7d2e9c4b163_posts_and_sections"


def load(stem: str) -> ModuleType:
    """A migration as a module, read by path -- `alembic/versions` is not a package."""
    spec = importlib.util.spec_from_file_location(stem, VERSIONS / f"{stem}.py")
    assert spec and spec.loader, stem
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MIGRATION = load(STEM)


async def refusal(db, sql: str, **params) -> str | None:
    """Run `sql` in a savepoint, expect the database to refuse it, and name
    the constraint that did."""
    with pytest.raises(IntegrityError) as caught:
        async with db.begin_nested():
            await db.execute(text(sql), params)
    diag = getattr(caught.value.orig, "diag", None)
    return getattr(diag, "constraint_name", None)


async def accepted(db, sql: str, **params):
    async with db.begin_nested():
        return await db.execute(text(sql), params)


async def one(db, sql: str, **params):
    return (await db.execute(text(sql), params)).scalar_one()


class TestTheFrozenCopies:
    """What the file spelled out, against what it was spelled out of."""

    def test_the_trade_groups_agree_with_the_rule_that_decides_a_label(self):
        """
        `GROUP_BY_POST` says a welder is in the welders' group, and since «Л-2a»
        (07.10.2026) the group is what decides the label: `LABEL_SERIES_BY_GROUP`
        maps the welders' group onto the welder roll. The migration copied the
        post list that used to decide it, so the backfilled groups must land every
        seeded trade post on the series it printed before — or the tablet prints
        a person in a series he did not print in yesterday.
        """
        assert set(LABEL_SERIES_BY_GROUP) == {MIGRATION.GROUP_WELDER, MIGRATION.GROUP_SOLDERER}
        assert set(LABEL_SERIES_BY_GROUP) <= set(MIGRATION.POST_GROUPS)
        for post, group in MIGRATION.GROUP_BY_POST.items():
            assert print_role_for(group) == LABEL_SERIES_BY_GROUP.get(group), post

    def test_every_group_the_backfill_names_is_a_group_the_check_admits(self):
        """A backfill that wrote a group the CHECK refuses would abort the deploy at
        half past six, after the rights had already been seeded."""
        assert set(MIGRATION.GROUP_BY_POST.values()) <= set(MIGRATION.POST_GROUPS)
        assert set(MIGRATION.GROUP_DEFAULT_POSTS) <= set(MIGRATION.POST_GROUPS)

    def test_a_groups_default_post_is_the_one_that_carries_its_name(self):
        """The defaults are derived, not chosen: the post whose code IS the group's
        name. That is true of all four trade groups and of none of management, which
        is never offered to a trainee anyway. A hand-picked default here would be a
        seed set, and a seed set is a decision the head of HR makes."""
        for group, post in MIGRATION.GROUP_DEFAULT_POSTS.items():
            assert post == group, group
        assert MIGRATION.GROUP_MANAGEMENT not in MIGRATION.GROUP_DEFAULT_POSTS

    def test_the_senior_posts_are_the_posts_the_service_calls_senior(self):
        """Arm two of the seed reaches a post base through this list. Since «Л-2a»
        the live rule is the group (`post_groups.trade_of`); what it falls back to
        on an empty cache is `foreman_service.FROZEN_SENIOR_TRADES`, the same
        24.09 map this list was copied from. The two frozen copies must agree."""
        assert set(MIGRATION.SENIOR_POSTS) == set(FROZEN_SENIOR_TRADES)

    def test_the_bundles_seeded_by_code_are_builtin_and_near_the_top(self):
        """«Р-16»'s rule: rank 5 and above hold every right this batch adds, on the
        morning it is added. A code here that is not builtin would seed a bundle a
        director had made and could rename."""
        for code in MIGRATION.FULL_AUTHORITY:
            bundle = BUILTIN_ROLES[code]
            assert bundle.is_builtin
            assert bundle.rank >= SUPERVISOR_RANK, code
        assert set(MIGRATION.TRADE_ASSIGNERS) == set(MIGRATION.FULL_AUTHORITY) | {"senior"}

    def test_the_three_rights_are_the_three_the_enum_gained(self):
        assert Permission.ASSIGN_TRADE_POSTS.value == MIGRATION.ASSIGN_TRADE_POSTS
        assert Permission.MANAGE_PRINTERS.value == MIGRATION.MANAGE_PRINTERS
        assert Permission.VIEW_ACTION_LOGS.value == MIGRATION.VIEW_ACTION_LOGS
        assert Permission.ASSIGN_TRADE_POSTS in PERMISSION_LABELS
        assert Permission.MANAGE_PRINTERS in PERMISSION_LABELS
        assert Permission.VIEW_ACTION_LOGS in PERMISSION_LABELS

    def test_every_constraint_the_file_names_has_a_sentence(self):
        """`integrity_error_handler` looks the name up, and a miss falls back on
        «Дані не відповідають правилам системи» -- a sentence that names neither
        the cause nor the repair."""
        for name in (
            MIGRATION.CK_GROUP,
            MIGRATION.CK_GROUP_DEFAULT,
            MIGRATION.UQ_GROUP_DEFAULT,
            MIGRATION.CK_REQUEST_STATUS,
            MIGRATION.UQ_REQUEST_OPEN,
        ):
            assert name in CONSTRAINT_MESSAGES, name


class TestTheGroupsRefuseWhatTheyMust:
    """The three rules on `specializations`, each by the name of its constraint."""

    async def test_a_sixth_group_is_refused(self, db):
        name = await refusal(
            db,
            "INSERT INTO specializations (code, label_uk, default_role_code, group_code, pay_rate_id) "
            "VALUES ('p_test_kuznia', 'Тест групи', 'worker', 'kuznia', "
            "(SELECT default_pay_rate_id FROM payroll_settings WHERE id = 1))",
        )
        assert name == MIGRATION.CK_GROUP

    async def test_a_default_post_outside_every_group_is_refused(self, db):
        name = await refusal(
            db,
            "INSERT INTO specializations "
            "(code, label_uk, default_role_code, is_group_default, pay_rate_id) "
            "VALUES ('p_test_stray', 'Тест замовчування', 'worker', true, "
            "(SELECT default_pay_rate_id FROM payroll_settings WHERE id = 1))",
        )
        assert name == MIGRATION.CK_GROUP_DEFAULT

    async def test_a_second_default_inside_one_group_is_refused(self, db):
        """By the index, not by the service: the trainee picker reads this column
        with nothing to fall back on, so «which of the two» may never be a question
        the database can be asked."""
        group = await one(
            db,
            "SELECT group_code FROM specializations WHERE is_group_default "
            "ORDER BY display_order, id LIMIT 1",
        )
        name = await refusal(
            db,
            "INSERT INTO specializations "
            "(code, label_uk, default_role_code, group_code, is_group_default, pay_rate_id) "
            "VALUES ('p_test_second', 'Другий за замовчуванням', 'worker', :group, true, "
            "(SELECT default_pay_rate_id FROM payroll_settings WHERE id = 1))",
            group=group,
        )
        assert name == MIGRATION.UQ_GROUP_DEFAULT

    async def test_a_post_with_a_group_and_no_default_is_accepted(self, db):
        """The ordinary shape: most of the dictionary carries a group and no
        default, and the two CHECKs above must not stand in its way."""
        await accepted(
            db,
            "INSERT INTO specializations (code, label_uk, default_role_code, group_code, pay_rate_id) "
            "VALUES ('p_test_plain', 'Звичайна посада', 'worker', 'handyman', "
            "(SELECT default_pay_rate_id FROM payroll_settings WHERE id = 1))",
        )


class TestTheDeletionRequests:
    """«Видалити посаду» below rank 5 is a request somebody answers."""

    async def test_a_state_outside_the_three_is_refused(self, db):
        name = await refusal(
            db,
            "INSERT INTO post_deletion_requests (spec_code, spec_label, requested_by_name, "
            "status) VALUES ('packer', 'Пакувальник', 'Бригадир Вручну', 'розглядається')",
        )
        assert name == MIGRATION.CK_REQUEST_STATUS

    async def test_one_open_request_per_post(self, db):
        """Two foremen asking the same thing is one question. The second asker is
        told so by the index rather than adding a second line for one decision."""
        await accepted(
            db,
            "INSERT INTO post_deletion_requests (spec_code, spec_label, requested_by_name) "
            "VALUES ('p_test_req', 'Тест запиту', 'Бригадир Вручну')",
        )
        name = await refusal(
            db,
            "INSERT INTO post_deletion_requests (spec_code, spec_label, requested_by_name) "
            "VALUES ('p_test_req', 'Тест запиту', 'Груп Лідер Вручну')",
        )
        assert name == MIGRATION.UQ_REQUEST_OPEN

    async def test_an_answered_request_frees_the_post_to_be_asked_about_again(self, db):
        """The index is partial on «open», so a declined request does not block the
        next one -- a post refused in March may be asked about again in June."""
        await accepted(
            db,
            "INSERT INTO post_deletion_requests (spec_code, spec_label, requested_by_name, "
            "status, decided_by_name, decided_at) VALUES ('p_test_again', 'Тест повтору', "
            "'Бригадир Вручну', 'declined', 'Директор Вручну', NOW())",
        )
        await accepted(
            db,
            "INSERT INTO post_deletion_requests (spec_code, spec_label, requested_by_name) "
            "VALUES ('p_test_again', 'Тест повтору', 'Бригадир Вручну')",
        )


class TestWhatTheSeedLeftBehind:
    """The rows the deploy wrote, read back from the database it wrote them to."""

    async def test_everyone_above_the_senior_may_assign_a_post(self, db):
        """The senior held it from this file until d4a8f2c6e917 («Х-7»,
        07.10.2026, the owner: «старшие не должны иметь возможности изменять профессию и специальность»); the bundles above him keep it."""
        held = {
            row[0]
            for row in (
                await db.execute(
                    text(
                        "SELECT role_code FROM role_permissions "
                        "WHERE permission_code = :right AND role_code = ANY(:codes)"
                    ),
                    {
                        "right": Permission.ASSIGN_TRADE_POSTS.value,
                        "codes": list(MIGRATION.TRADE_ASSIGNERS),
                    },
                )
            ).all()
        }
        assert held == set(MIGRATION.TRADE_ASSIGNERS) - {"senior"}

    async def test_and_the_senior_posts_own_bundles_lost_it_with_him(self, db):
        """Since «Д1» a live senior wears his post's own clone, so a right taken
        off the builtin `senior` alone would change nothing on the floor —
        d4a8f2c6e917 takes it off both."""
        bases = await one(
            db,
            "SELECT count(*) FROM roles r JOIN specializations s "
            "ON s.default_role_code = r.code WHERE r.is_post_base AND s.code = ANY(:posts)",
            posts=list(MIGRATION.SENIOR_POSTS),
        )
        seeded = await one(
            db,
            "SELECT count(*) FROM role_permissions rp JOIN roles r ON r.code = rp.role_code "
            "JOIN specializations s ON s.default_role_code = r.code "
            "WHERE rp.permission_code = :right AND r.is_post_base AND s.code = ANY(:posts)",
            right=Permission.ASSIGN_TRADE_POSTS.value,
            posts=list(MIGRATION.SENIOR_POSTS),
        )
        assert bases > 0
        assert seeded == 0

    async def test_the_deciders_and_the_group_leader_keep_the_dictionary(self, db):
        """Amended in on 25.09.2026 («Р-16»): «Керівник зміни» answers the post
        requests and the group leader adds and edits the posts below her, and
        both need the right the dictionary opens on."""
        lead_base = await one(
            db,
            "SELECT count(*) FROM role_permissions rp JOIN roles r ON r.code = rp.role_code "
            "JOIN specializations s ON s.default_role_code = r.code "
            "WHERE rp.permission_code = :right AND r.is_post_base AND s.code = :post",
            right=Permission.MANAGE_POSTS.value,
            post=MIGRATION.LEAD_POST,
        )
        bases = await one(
            db,
            "SELECT count(*) FROM roles r JOIN specializations s "
            "ON s.default_role_code = r.code WHERE r.is_post_base AND s.code = :post",
            post=MIGRATION.LEAD_POST,
        )
        top = await one(
            db,
            "SELECT count(*) FROM role_permissions "
            "WHERE permission_code = :right AND role_code = ANY(:codes)",
            right=Permission.MANAGE_POSTS.value,
            codes=list(MIGRATION.FULL_AUTHORITY),
        )
        assert lead_base == bases
        assert top == len(MIGRATION.FULL_AUTHORITY)

    async def test_a_request_carries_the_deciders_line(self, db):
        """A decline is answered in words, and the words are kept on the row."""
        await accepted(
            db,
            "INSERT INTO post_deletion_requests (spec_code, spec_label, requested_by_name, "
            "status, decided_by_name, decided_at, decision_note) VALUES ('p_test_note', "
            "'Тест відповіді', 'Груп Лідер Вручну', 'declined', 'Директор Вручну', NOW(), "
            "'Посада ще потрібна')",
        )

    async def test_nobody_lost_a_screen_when_the_printers_left_manage_system(self, db):
        """Every bundle that opened «Принтери» through MANAGE_SYSTEM opens it through
        the new right. A bundle missed here is a foreman who came in on the morning
        of the deploy to a tab that had gone."""
        missed = await one(
            db,
            "SELECT count(*) FROM role_permissions rp WHERE rp.permission_code = :system "
            "AND NOT EXISTS (SELECT 1 FROM role_permissions m WHERE m.role_code = rp.role_code "
            "AND m.permission_code = :printers)",
            system=Permission.MANAGE_SYSTEM.value,
            printers=Permission.MANAGE_PRINTERS.value,
        )
        assert missed == 0

    async def test_nobody_lost_the_journal_when_it_left_manage_system(self, db):
        """The same promise for «Журнал», amended in on 24.09.2026: every bundle
        that read the journal through MANAGE_SYSTEM reads it through the new
        right."""
        missed = await one(
            db,
            "SELECT count(*) FROM role_permissions rp WHERE rp.permission_code = :system "
            "AND NOT EXISTS (SELECT 1 FROM role_permissions m WHERE m.role_code = rp.role_code "
            "AND m.permission_code = :journal)",
            system=Permission.MANAGE_SYSTEM.value,
            journal=Permission.VIEW_ACTION_LOGS.value,
        )
        assert missed == 0

    async def test_the_journal_reached_no_bundle_that_reads_only_the_calendar(self, db):
        """Audit L-1: the journal must not open on VIEW_ALL_LOGS. Among the
        builtins, the seed reached the three of rank 5 and above and nobody else
        -- «Бригадир», the HR manager and the senior hold VIEW_ALL_LOGS or less
        and must read nothing here. (The group leader's post base is the one
        non-builtin reader, by the owner's decision, and is not in this list.)"""
        rows = await db.execute(
            text(
                "SELECT rp.role_code FROM role_permissions rp JOIN roles r "
                "ON r.code = rp.role_code WHERE rp.permission_code = :journal AND r.is_builtin"
            ),
            {"journal": Permission.VIEW_ACTION_LOGS.value},
        )
        assert set(rows.scalars().all()) == set(MIGRATION.FULL_AUTHORITY)

    async def test_the_group_leaders_base_reads_the_journal(self, db):
        """Arm three: the bundle the split was made for."""
        held = await one(
            db,
            "SELECT count(*) FROM role_permissions rp JOIN specializations s "
            "ON s.default_role_code = rp.role_code "
            "WHERE s.code = :post AND rp.permission_code = :journal",
            post=MIGRATION.LEAD_POST,
            journal=Permission.VIEW_ACTION_LOGS.value,
        )
        assert held == 1

    async def test_the_section_list_is_null_everywhere_but_the_bundles_seeded(self, db):
        """NULL is the rule that held before the column existed -- every section the
        bundle's rights already allow. Anything else here would have narrowed a
        panel nobody asked to narrow. Two bundles were narrowed on purpose: the
        group leader's here, and since e5b8c2f7a931 («У-1», 02.10.2026) the order
        partner's, which opens «orders» alone. Since c9e4a7d2f158 («КЯ-4»,
        25.10.2026) the senior bundles too -- the builtin «Старший» and the senior
        posts' bases -- which open «production» alone. Since b8d4f2a6c913 («БХ-1»,
        13.11.2026) «Бухгалтер» («people», «payments») and the plant's own order
        clerk's base («orders»)."""
        listed = {
            row[0]
            for row in (
                await db.execute(
                    text("SELECT code FROM roles WHERE control_panel_sections IS NOT NULL")
                )
            ).all()
        }
        lead_base = await one(
            db,
            "SELECT default_role_code FROM specializations WHERE code = :post",
            post=MIGRATION.LEAD_POST,
        )
        partner_base = await one(
            db, "SELECT default_role_code FROM specializations WHERE code = 'order_manager'"
        )
        seniors = {
            row[0]
            for row in (
                await db.execute(
                    text(
                        "SELECT default_role_code FROM specializations "
                        "WHERE code IN ('senior_welder', 'senior_solderer')"
                    )
                )
            ).all()
        } | {"senior"}
        clerk_base = await one(
            db, "SELECT default_role_code FROM specializations WHERE code = 'order_clerk'"
        )
        assert listed <= {lead_base, partner_base, clerk_base, "accountant"} | seniors

    async def test_an_empty_section_list_is_refused_as_a_shape_nobody_means(self, db):
        """Not by a constraint -- the ids are the client's nav and carry none -- but
        by the repair, which is what the deploy runs. The shape is still worth a
        test: «жодного розділу» and «усі, які дозволяють права» are different
        answers, and only one of them is spellable."""
        emptied = await one(
            db, "SELECT count(*) FROM roles WHERE cardinality(control_panel_sections) = 0"
        )
        assert emptied == 0


class TestTheSessionShipsTheSections:
    """The nav filters on the list the session ships and on nothing else, so the
    sections a bundle was narrowed to in the database are the ones drawn."""

    async def test_the_group_leader_is_shipped_the_three_sections_seeded(
        self, db, client, make_worker, auth_cookie
    ):
        lead_base = await one(
            db,
            "SELECT default_role_code FROM specializations WHERE code = :post",
            post=MIGRATION.LEAD_POST,
        )
        await refresh_roles(db)
        # A post clone is not a management code, so the fixture links no
        # Telegram by itself -- and check-session answers nobody without it.
        leader = await make_worker(
            lead_base, specialization=MIGRATION.LEAD_POST, tg_chat_id="1000000"
        )

        res = await client.get("/api/v1/foreman/check-session", headers=auth_cookie(leader))

        assert res.status_code == 200, res.text
        assert res.json()["sections"] == MIGRATION.LEAD_SECTIONS

    async def test_a_bundle_nobody_narrowed_is_shipped_null(self, client, make_worker, auth_cookie):
        """Null, not every id: the rule before the column existed is «every
        section the rights allow», and only the client knows the ids."""
        director = await make_worker("super_admin")

        res = await client.get("/api/v1/foreman/check-session", headers=auth_cookie(director))

        assert res.status_code == 200, res.text
        assert res.json()["sections"] is None
