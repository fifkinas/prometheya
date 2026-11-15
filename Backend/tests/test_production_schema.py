"""The scanned shop floor's schema refuses what it must (a3f7d1c5e982, batch «З»).

Every CHECK, partial unique and foreign key of the five new tables is tried
against a row it has to throw out, and each refusal is asserted by the
constraint's NAME. That name is what `integrity_error_handler` looks up in
CONSTRAINT_MESSAGES, so a refusal from the wrong constraint puts the wrong
sentence in front of the person at the station. Rows go in as raw SQL inside a
savepoint: the ORM is not the only writer these rules exist against, and the
test's own transaction has to survive each refusal.

The seed half reads the database prestart migrated — the four bundles the
migration names hold both rights, the three it does not name hold neither —
and runs the post arm again over bundles seeded here, because a freshly
migrated database holds no post clone of the shape the arm exists for.
"""

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from core.permissions import Permission
from core.role_registry import BUILTIN_ROLES
from database.models import BatteryConfig, Role, RolePermission

# asyncio_mode is `auto` (pytest.ini), so async tests need no marker of their own.
pytestmark = pytest.mark.db

MIGRATION = (
    Path(__file__).resolve().parent.parent
    / "alembic"
    / "versions"
    / "a3f7d1c5e982_production_floor.py"
)

BOTH = {"view_production", "manage_production"}


@pytest.fixture(scope="module")
def migration():
    """`a3f7d1c5e982` as a module, read by path the way test_org_chart_roles.py
    reads b6e4d9a2c751 — `alembic/versions` is not a package."""
    spec = importlib.util.spec_from_file_location("a3f7d1c5e982_production_floor", MIGRATION)
    assert spec and spec.loader, MIGRATION
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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


@pytest.fixture
async def battery(db) -> int:
    card = BatteryConfig(name="PRO-СКАНИ-ТЕСТ", norm=1)
    db.add(card)
    await db.flush()
    return card.id


@pytest.fixture
async def workplace(db) -> int:
    return await one(
        db,
        "INSERT INTO workplaces (code, station_kind, label_uk) "
        "VALUES ('zz_weld_1', 'welding', 'Зварка тест') RETURNING id",
    )


@pytest.fixture
async def unit(db, battery) -> int:
    return await one(
        db,
        "INSERT INTO battery_units (serial, battery_id) VALUES ('9999999990', :b) RETURNING id",
        b=battery,
    )


# --------------------------------------------------------------------------
# production_settings
# --------------------------------------------------------------------------


async def test_the_settings_row_is_seeded_and_is_the_only_one(db):
    assert await one(db, "SELECT count(*) FROM production_settings") == 1
    assert await one(db, "SELECT id FROM production_settings") == 1
    assert (
        await refusal(db, "INSERT INTO production_settings (id) VALUES (2)")
        == "ck_production_settings_singleton"
    )


async def test_the_current_battery_is_a_card_and_lets_the_card_go(db, battery):
    assert (
        await refusal(db, "UPDATE production_settings SET current_battery_id = -1 WHERE id = 1")
        == "fk_production_settings_current_battery"
    )
    await accepted(
        db, "UPDATE production_settings SET current_battery_id = :b WHERE id = 1", b=battery
    )
    await accepted(db, "DELETE FROM battery_configs WHERE id = :b", b=battery)
    assert await one(db, "SELECT current_battery_id FROM production_settings") is None


# --------------------------------------------------------------------------
# workplaces
# --------------------------------------------------------------------------


@pytest.mark.parametrize("code", ["Weld_1", "стіл_1", "weld-1", ""])
async def test_a_table_code_is_a_lowercase_slug(db, code):
    assert (
        await refusal(
            db, "INSERT INTO workplaces (code, label_uk) VALUES (:code, 'Стіл')", code=code
        )
        == "ck_workplaces_code"
    )


async def test_a_table_code_is_unique_and_a_kind_is_known(db, workplace):
    assert (
        await refusal(db, "INSERT INTO workplaces (code, label_uk) VALUES ('zz_weld_1', 'Інший')")
        == "uq_workplaces_code"
    )
    assert (
        await refusal(
            db,
            "INSERT INTO workplaces (code, station_kind, label_uk) "
            "VALUES ('zz_paint_1', 'painting', 'Фарбування')",
        )
        == "ck_workplaces_station_kind"
    )
    # «ЗВ-3»: packing is a kind since e3c9a5d1f742.
    await accepted(
        db,
        "INSERT INTO workplaces (code, station_kind, label_uk) "
        "VALUES ('zz_pack_1', 'packing', 'Пакування')",
    )
    # A table nobody scans at is a kind of its own: NULL.
    await accepted(db, "INSERT INTO workplaces (code, label_uk) VALUES ('zz_bench', 'Верстак')")
    assert await one(
        db, "SELECT is_active AND display_order = 9999 FROM workplaces WHERE code = 'zz_bench'"
    )


# --------------------------------------------------------------------------
# workplace_bindings
# --------------------------------------------------------------------------


async def test_one_person_per_open_table_and_one_open_table_per_person(db, workplace, make_worker):
    first = await make_worker()
    second = await make_worker()
    other_table = await one(
        db, "INSERT INTO workplaces (code, label_uk) VALUES ('zz_weld_2', 'Зварка 2') RETURNING id"
    )
    await accepted(
        db,
        "INSERT INTO workplace_bindings (workplace_id, worker_id) VALUES (:wp, :w)",
        wp=workplace,
        w=first.id,
    )
    assert (
        await refusal(
            db,
            "INSERT INTO workplace_bindings (workplace_id, worker_id) VALUES (:wp, :w)",
            wp=workplace,
            w=second.id,
        )
        == "uq_workplace_bindings_open_wp"
    )
    assert (
        await refusal(
            db,
            "INSERT INTO workplace_bindings (workplace_id, worker_id) VALUES (:wp, :w)",
            wp=other_table,
            w=first.id,
        )
        == "uq_workplace_bindings_open_worker"
    )


async def test_closed_bindings_are_history_and_repeat_freely(db, workplace, make_worker):
    worker = await make_worker()
    for _ in range(2):
        await accepted(
            db,
            "INSERT INTO workplace_bindings (workplace_id, worker_id, released_at, "
            "release_reason) VALUES (:wp, :w, now(), 'left')",
            wp=workplace,
            w=worker.id,
        )
    await accepted(
        db,
        "INSERT INTO workplace_bindings (workplace_id, worker_id) VALUES (:wp, :w)",
        wp=workplace,
        w=worker.id,
    )
    # And the table takes its history with it: CASCADE.
    await accepted(db, "DELETE FROM workplaces WHERE id = :wp", wp=workplace)
    assert (
        await one(db, "SELECT count(*) FROM workplace_bindings WHERE worker_id = :w", w=worker.id)
        == 0
    )


@pytest.mark.parametrize(
    "released, reason, constraint",
    [
        (True, None, "ck_workplace_bindings_release"),
        (False, "left", "ck_workplace_bindings_release"),
        (True, "fired", "ck_workplace_bindings_reason"),
    ],
)
async def test_a_release_names_its_reason_and_only_a_release_does(
    db, workplace, released, reason, constraint
):
    assert (
        await refusal(
            db,
            "INSERT INTO workplace_bindings (workplace_id, released_at, release_reason) "
            "VALUES (:wp, CASE WHEN :released THEN now() END, :reason)",
            wp=workplace,
            released=released,
            reason=reason,
        )
        == constraint
    )


# --------------------------------------------------------------------------
# battery_units
# --------------------------------------------------------------------------


@pytest.mark.parametrize("serial", ["123456789", "ABCDEFGHIJ", "12345 7890"])
async def test_a_serial_is_exactly_ten_digits(db, battery, serial):
    assert (
        await refusal(
            db,
            "INSERT INTO battery_units (serial, battery_id) VALUES (:s, :b)",
            s=serial,
            b=battery,
        )
        == "ck_battery_units_serial"
    )


async def test_a_serial_names_one_pack(db, battery, unit):
    assert (
        await refusal(
            db,
            "INSERT INTO battery_units (serial, battery_id) VALUES ('9999999990', :b)",
            b=battery,
        )
        == "uq_battery_units_serial"
    )


async def test_a_new_pack_starts_printed_on_its_first_pass(db, unit):
    """The column default is the stage a minted label is born at.

    It was «assembled» until «П-1» (20.09.2026), when a printed label stopped
    counting as a pack: the assembler fills the holder, sticks the label on it
    and scans it at the assembly table, and that scan is what makes the row
    «assembled». The row this fixture inserts names no stage, so what it gets
    is the default — which is why the new stage has to live there, or every
    mint would still be born a pack.
    """
    assert await one(
        db,
        "SELECT current_stage = 'printed' AND rework_pass = 1 AND created_at IS NOT NULL "
        "FROM battery_units WHERE id = :u",
        u=unit,
    )


@pytest.mark.parametrize(
    "update, constraint",
    [
        (
            "UPDATE battery_units SET current_stage = 'painted' WHERE id = :u",
            "ck_battery_units_stage",
        ),
        ("UPDATE battery_units SET rework_pass = 0 WHERE id = :u", "ck_battery_units_rework_pass"),
        ("UPDATE battery_units SET rework_pass = 10 WHERE id = :u", "ck_battery_units_rework_pass"),
        (
            "UPDATE battery_units SET defect_reason = 'Пробій' WHERE id = :u",
            "ck_battery_units_defect_fields",
        ),
        (
            "UPDATE battery_units SET current_stage = 'ready', defect_stage = 'ВТК' WHERE id = :u",
            "ck_battery_units_defect_fields",
        ),
    ],
)
async def test_a_pack_refuses_what_it_cannot_be(db, unit, update, constraint):
    assert await refusal(db, update, u=unit) == constraint


@pytest.mark.parametrize("stage", ["defect", "scrapped"])
async def test_a_pack_on_the_shelf_or_scrapped_keeps_why(db, unit, stage):
    await accepted(
        db,
        "UPDATE battery_units SET current_stage = :stage, defect_reason = 'Пробій', "
        "defect_stage = 'ВТК', rework_pass = 9 WHERE id = :u",
        stage=stage,
        u=unit,
    )


async def test_a_card_with_packs_cannot_be_deleted(db, battery, unit):
    assert (
        await refusal(db, "DELETE FROM battery_configs WHERE id = :b", b=battery)
        == "fk_battery_units_battery"
    )


# --------------------------------------------------------------------------
# stage_events
# --------------------------------------------------------------------------

EVENT = (
    "INSERT INTO stage_events (unit_id, stage, pass_no, source, workplace_id, "
    "defect_reason, defect_stage) VALUES (:u, :stage, :pass_no, :source, :wp, :reason, :where)"
)


def event(unit, stage="welded", pass_no=1, source="station", wp=None, reason=None, where=None):
    return {
        "u": unit,
        "stage": stage,
        "pass_no": pass_no,
        "source": source,
        "wp": wp,
        "reason": reason,
        "where": where,
    }


@pytest.mark.parametrize(
    "fields, constraint",
    [
        # «assembled» became a scan with «П-1» (20.09.2026), so it is a legal
        # event now; «printed» is the stage a label is born at — a fact about
        # paper, which no scan may ever claim to be.
        ({"stage": "printed"}, "ck_stage_events_stage"),
        ({"source": "phone"}, "ck_stage_events_source"),
        ({"pass_no": 0}, "ck_stage_events_pass"),
        ({"pass_no": 10}, "ck_stage_events_pass"),
        ({"reason": "Пробій"}, "ck_stage_events_defect_fields"),
        ({"stage": "tested_ok", "where": "ВТК"}, "ck_stage_events_defect_fields"),
        ({"wp": -1}, "fk_stage_events_workplace"),
    ],
)
async def test_a_scan_refuses_what_it_cannot_be(db, unit, fields, constraint):
    assert await refusal(db, EVENT, **event(unit, **fields)) == constraint


async def test_a_weld_and_a_solder_are_scanned_once_per_pass(db, unit):
    await accepted(db, EVENT, **event(unit, "welded"))
    assert await refusal(db, EVENT, **event(unit, "welded")) == "uq_stage_events_unit_stage_pass"
    await accepted(db, EVENT, **event(unit, "soldered"))
    assert await refusal(db, EVENT, **event(unit, "soldered")) == "uq_stage_events_unit_stage_pass"
    # The rework pass is a new pass, and it may weld again.
    await accepted(db, EVENT, **event(unit, "welded", pass_no=2))


async def test_test_results_and_reprints_repeat(db, unit):
    for stage in ("tested_ok", "tested_ok", "reprint", "reprint"):
        await accepted(db, EVENT, **event(unit, stage))
    await accepted(
        db, EVENT, **event(unit, "tested_defect", source="manual", reason="Пробій", where="ВТК")
    )
    await accepted(
        db, EVENT, **event(unit, "tested_defect", source="manual", reason="Пробій", where="ВТК")
    )


async def test_a_pack_with_scans_cannot_be_deleted(db, unit):
    await accepted(db, EVENT, **event(unit))
    assert (
        await refusal(db, "DELETE FROM battery_units WHERE id = :u", u=unit)
        == "fk_stage_events_unit"
    )


async def test_a_deleted_table_leaves_its_scans_behind(db, unit, workplace):
    await accepted(db, EVENT, **event(unit, wp=workplace))
    await accepted(db, "DELETE FROM workplaces WHERE id = :wp", wp=workplace)
    assert await one(db, "SELECT workplace_id FROM stage_events WHERE unit_id = :u", u=unit) is None


# --------------------------------------------------------------------------
# payroll_settings, and the serial sequence
# --------------------------------------------------------------------------


async def test_the_premium_ships_off_at_105_percent(db):
    """«ПР-1»: no «Премія діє з», «Премія від» 105, the coefficient 1,30."""
    assert await one(
        db,
        "SELECT premium_from IS NULL AND piece_bonus_threshold = 105 "
        "AND premium_coefficient = 1.30 FROM payroll_settings WHERE id = 1",
    )
    for edge in (100, 200):
        await accepted(
            db, "UPDATE payroll_settings SET piece_bonus_threshold = :t WHERE id = 1", t=edge
        )
    for outside in (99, 201):
        assert (
            await refusal(
                db,
                "UPDATE payroll_settings SET piece_bonus_threshold = :t WHERE id = 1",
                t=outside,
            )
            == "ck_payroll_settings_bonus_threshold"
        )


async def test_the_serial_sequence_hands_each_number_out_once(db):
    first = await one(db, "SELECT nextval('battery_unit_serial_seq')")
    second = await one(db, "SELECT nextval('battery_unit_serial_seq')")
    assert second == first + 1
    # Nine digits of body and never round again: the check digit makes ten.
    assert await one(
        db,
        "SELECT max_value = 999999999 AND NOT cycle FROM pg_sequences "
        "WHERE sequencename = 'battery_unit_serial_seq'",
    )
    # And no column defaults to it — the minting service calls nextval itself.
    assert (
        await one(
            db,
            "SELECT column_default FROM information_schema.columns "
            "WHERE table_name = 'battery_units' AND column_name = 'serial'",
        )
        is None
    )


# --------------------------------------------------------------------------
# The two rights, and the label kind
# --------------------------------------------------------------------------


async def rights_of(db, code: str) -> set[str]:
    rows = await db.execute(
        text(
            "SELECT permission_code FROM role_permissions WHERE role_code = :c "
            "AND permission_code IN ('view_production', 'manage_production')"
        ),
        {"c": code},
    )
    return set(rows.scalars().all())


@pytest.mark.parametrize("code", ["super_admin", "programmer", "shift_lead", "sub_admin"])
async def test_the_bundles_that_run_the_floor_were_seeded_both_rights(db, code):
    assert await rights_of(db, code) == BOTH


@pytest.mark.parametrize("code", ["hr", "worker"])
async def test_the_other_builtin_bundles_were_seeded_neither(db, code):
    assert await rights_of(db, code) == set()


async def test_the_senior_reads_the_floor_and_does_not_run_it(db):
    """Neither right from this migration; the read since c9e4a7d2f158
    («КЯ-4», 25.10.2026), the section his corrections are drawn in. The
    tables stay the foreman's."""
    assert await rights_of(db, "senior") == {"view_production"}


async def bundle(db, code: str, rights: list[str], *, is_post_base: bool = True) -> None:
    db.add(Role(code=code, label_uk=code, is_post_base=is_post_base))
    await db.flush()
    for right in rights:
        db.add(RolePermission(role_code=code, permission_code=right))
    await db.flush()


async def test_the_post_arm_reaches_the_clones_that_run_the_floor_and_no_other(db, migration):
    # The senior's bundle as it stood the day this migration ran: the door,
    # the floor's read and the corrections came with c9e4a7d2f158 («КЯ-4»).
    since = {"access_control_panel", "view_production", "correct_production"}
    senior = [p.value for p in BUILTIN_ROLES["senior"].permissions if p.value not in since]
    await bundle(db, "post_t_panel", ["print_labels", "access_control_panel"])
    await bundle(db, "post_t_group_lead", ["submit_reports", "view_all_logs", "print_labels"])
    await bundle(db, "post_t_senior", senior)
    await bundle(db, "post_t_reports", ["submit_reports"])
    await bundle(db, "post_t_system", ["manage_system", "view_all_logs"])
    await bundle(db, "t_hand_made_panel", ["access_control_panel"], is_post_base=False)

    await db.execute(text(migration.POST_ARM), {"rights": migration.RIGHTS})

    assert await rights_of(db, "post_t_panel") == BOTH
    assert await rights_of(db, "post_t_group_lead") == BOTH
    # A senior's clone holds submit_reports without view_all_logs: a line
    # worker with a login, not somebody who runs the floor.
    assert await rights_of(db, "post_t_senior") == set()
    assert await rights_of(db, "post_t_reports") == set()
    # MANAGE_SYSTEM implies neither, and a bundle the director invented is his.
    assert await rights_of(db, "post_t_system") == set()
    assert await rights_of(db, "t_hand_made_panel") == set()


async def test_the_builtin_arm_passes_over_a_code_that_is_no_longer_builtin(db, migration):
    """Arm 1 goes by code only while the row is still `is_builtin`, the guard
    e3a9f6c1b724 put on its own arm: a row under a builtin code that is not
    the image's is somebody's own, and this migration does not reach into it.
    The migrated-database side of both arms is checked by
    scripts/check_migration_repairs.py, which plants the clones a fresh test
    database does not have."""
    await db.execute(
        text(
            "DELETE FROM role_permissions WHERE role_code IN ('sub_admin', 'shift_lead') "
            "AND permission_code IN ('view_production', 'manage_production')"
        )
    )
    await db.execute(text("UPDATE roles SET is_builtin = false WHERE code = 'sub_admin'"))

    added = await one(
        db, migration.BUILTIN_ARM, rights=migration.RIGHTS, codes=migration.BUILTIN_HOLDERS
    )

    assert added == 1
    assert await rights_of(db, "shift_lead") == BOTH
    assert await rights_of(db, "sub_admin") == set()


def test_the_migration_names_the_bundles_the_image_ships(migration):
    """The migration spells its codes out and imports nothing from `core.*`,
    which is the doctrine — and exactly the arrangement in which two copies
    drift apart without a word. «Старший» reads the floor since c9e4a7d2f158
    («КЯ-4», 25.10.2026), which seeds him by its own arm."""
    assert Permission.VIEW_PRODUCTION.value == migration.VIEW_PRODUCTION
    assert Permission.MANAGE_PRODUCTION.value == migration.MANAGE_PRODUCTION
    later = {Permission.VIEW_PRODUCTION: ["senior"], Permission.MANAGE_PRODUCTION: []}
    for right, added in later.items():
        holders = [code for code, record in BUILTIN_ROLES.items() if right in record.permissions]
        assert holders == [*migration.BUILTIN_HOLDERS, *added], right


async def test_the_unit_label_prints_on_the_spec_roll_after_the_box(db):
    row = (
        await db.execute(
            text("SELECT printer_code, position, label_uk FROM label_kinds WHERE code = 'unit_qr'")
        )
    ).one()
    assert tuple(row) == ("spec", 5, "Етикетка виробу")


async def printer(db, code: str, *, active: bool = True) -> None:
    await db.execute(
        text(
            "INSERT INTO printers (code, label_uk, usb_serial, width_mm, height_mm, gap_mm, "
            "darkness, speed, is_active) VALUES (:c, :c, :c, 58, 40, 2, 10, 3, :a)"
        ),
        {"c": code, "a": active},
    )


async def test_an_idle_spec_roll_still_takes_the_unit_label(db, migration):
    """The plan names the `spec` printer outright: switched off, it is switched
    back on, not replaced by whatever else is running."""
    await db.execute(text("UPDATE printers SET is_active = false WHERE code = 'spec'"))
    assert await one(db, migration.UNIT_QR_PRINTER_PICK, spec="spec") == "spec"


async def test_without_a_spec_roll_the_unit_label_goes_to_the_active_one_last_in_line(
    db, migration
):
    """No printer under the code — bound here as a code nobody holds, because
    `spec` cannot be renamed under its label kinds' RESTRICT: an active printer
    beats an inactive one, and among the active the one carrying the
    highest-placed label kind wins."""
    await printer(db, "zz_busy")
    await printer(db, "zz_idle")
    await printer(db, "zz_off", active=False)
    await db.execute(
        text(
            "INSERT INTO label_kinds (code, label_uk, printer_code, position) VALUES "
            "('zz_k_busy', 'т', 'zz_busy', 900), ('zz_k_off', 'т', 'zz_off', 901)"
        )
    )
    assert await one(db, migration.UNIT_QR_PRINTER_PICK, spec="zz_absent") == "zz_busy"


async def test_with_no_printers_there_is_no_unit_label_row(db, migration):
    """The registry's BUILTIN_LABEL_KINDS carries unit_qr for that plant; a row
    pointing at no machine could not be written under the foreign key anyway."""
    await db.execute(text("DELETE FROM label_kinds"))
    await db.execute(text("DELETE FROM printers"))

    await db.run_sync(lambda session: migration._seed_label_kind(session.connection()))

    assert await one(db, "SELECT count(*) FROM label_kinds") == 0


# --------------------------------------------------------------------------
# The two rules the migration froze
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw, slug",
    [
        ("стіл_1", "stil_1"),
        ("T1_2", "t1_2"),
        ("Зварка №2", "zvarka_2"),
        ("!!!", "stil"),
        ("a" * 20, "a" * 16),
    ],
)
def test_a_hand_made_table_code_becomes_a_slug(migration, raw, slug):
    assert migration._slugify(raw) == slug


def test_a_slug_already_taken_gets_a_suffix_within_sixteen(migration):
    assert migration._unique("t1_2", {"t1_2"}) == "t1_2_2"
    assert migration._unique("t1_2", {"t1_2", "t1_2_2"}) == "t1_2_3"
    assert migration._unique("a" * 16, {"a" * 16}) == "a" * 14 + "_2"


def test_a_hand_made_serial_stays_only_if_a_station_could_scan_it(migration):
    """Padded already; kept are ten digits with a good check digit, once.
    `0000100017` fails the check digit (…16 passes), so every station would
    refuse the pack — it is re-minted, not kept to pass the CHECK and die."""
    highest, remint = migration._serial_triage(
        [
            (1, "0000100016"),
            (2, "0000100017"),
            (3, "0000100016"),
            (4, "ABC"),
            (5, None),
            (6, "0000100032"),
        ]
    )
    assert highest == 10003
    assert [(row_id, old) for row_id, old, _why in remint] == [
        (2, "0000100017"),
        (3, "0000100016"),
        (4, "ABC"),
        (5, None),
    ]
    assert migration._serial_triage([]) == (0, [])


async def test_a_hand_made_table_gets_a_key_and_a_default_on_id(db, migration):
    """A psql table with `id int`, no key, a repeated id and a missing one: the
    first of the repeat keeps its number, the rest go past the highest, and the
    application's next INSERT lands past all of them."""
    await db.execute(text("CREATE TABLE zz_hand_made (id INTEGER, note TEXT)"))
    await db.execute(
        text(
            "INSERT INTO zz_hand_made (id, note) VALUES "
            "(7, 'first'), (7, 'repeat'), (NULL, 'nameless')"
        )
    )

    await db.run_sync(
        lambda session: migration._ensure_identity(session.connection(), "zz_hand_made")
    )

    rows = dict((await db.execute(text("SELECT note, id FROM zz_hand_made"))).all())
    assert rows["first"] == 7
    assert sorted(rows.values()) == [7, 8, 9]
    assert await one(
        db,
        "SELECT count(*) FROM pg_constraint "
        "WHERE conrelid = 'zz_hand_made'::regclass AND contype = 'p'",
    )
    assert await one(db, "INSERT INTO zz_hand_made (note) VALUES ('app') RETURNING id") == 10


def test_the_frozen_check_digit_agrees_with_the_minting_one(migration):
    """A serial re-minted by the migration must pass the check the stations
    run. Skipped until `core/serials.py` exists (the minting lane of this batch)."""
    serials = pytest.importorskip("core.serials")
    for body in ("000000001", "000010001", "000010003", "123456789", "999999999"):
        assert migration._luhn_digit(body) == serials.luhn_digit(body), body
