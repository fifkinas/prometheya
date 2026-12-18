"""«Ж-1b»: the list of bundles read top to bottom as the plant's org chart.

The owner, 05.09.2026:
«из главных только программист, нету бригадиров, нет директора».

«Системні ролі» is the only screen on which the shape of the plant is written
down, and it had stopped describing the plant — e5b2c8a41f36 retired «Директор»
as a duplicate of «Керівник» and retired «Керівник зміни» because nobody wore
it, which left a map with one boss and no supervisors at all.

Three things landed together and each of them can drift back on its own, which
is why they are pinned here rather than left to the files that implement them:

1.  **The bundle for the shift stands exactly on `SUPERVISOR_RANK`.** That
    number is not spare room. c8f3d1a7b264 moved it 4 → 5 so that raising the
    HR manager to rank 4 would not also hand her authority over shifts, and it
    stood empty from that day until this one. Standing on it is the whole
    wiring: five behaviours read the threshold — editing any brigade's closed
    shift, recalling another foreman's, the recall-after-export alert, a
    dispute on a day without a shift of one's own, and the audience of the
    «табель розблоковано» alert — and not one of them names a code. A bundle
    nudged to rank 4 by a later edit would fall out of all five silently.

2.  **The rights are exactly «Операційний день».** The owner picked shape A,
    eleven rights, over two wider ones on 05.09.2026. The twelfth arrived on
    11.09.2026 without anybody widening the shape: PRINT_FOR_OTHERS was split
    off VIEW_ALL_LOGS, which the bundle already held, and a split names a
    capability rather than handing out a new one. The thirteenth and
    fourteenth, VIEW_PRODUCTION and MANAGE_PRODUCTION, arrived the same day
    and did widen it, on purpose: running the scanned shop floor is part of
    the working day, and neither is a director's key. The line the shape draws
    is the point of it: everything one working day needs, and none of the
    director's keys. A right that creeps into this list in a later edit is the
    one failure this file exists to catch, the same way `test_permissions.py`
    catches it for the bundles that shipped before. **Until 07.10.2026** —
    «Х-1» gave the bundle the director's set one rung lower, and shape A
    stays below as the floor nothing may be taken from.

3.  **Being management is the bundle, and nothing else.** Until «Ж-1b» the
    application also read the POST column, because «director» and
    «shift_supervisor» were job titles «Довідник посад» had no row for and the
    only trace of two people's authority was a string in
    `workers.specialization`. Both are ordinary dictionary rows now with their
    own `post_{id}` bundles behind them, so the second source of truth is gone
    — and with it the shape of bug it always carried, where authority was read
    out of free text a director may rename.

The migration is checked against the shipped map in the same file on purpose.
`b6e4d9a2c751` writes every value literally and imports nothing from `core.*`,
which is right — a migration has to reproduce 5 September 2026 forever — and it
is also exactly the arrangement in which the two copies drift apart without a
word. The database wins over the code wholesale (`refresh_roles` replaces the
snapshot), so a plant whose table says one thing and whose image says another
behaves one way in the API and the other way in `auth_bot` before its first
refresh, and in this entire test suite.
"""

import importlib.util
from pathlib import Path

import pytest

from core.permissions import Permission, ordered_permissions
from core.role_registry import (
    BUILTIN_ROLES,
    FULL_AUTHORITY_RANK,
    SUPERVISOR_RANK,
    ordered_roles,
)
from database.models import Worker
from services.role_service import is_management_worker

SHIFT_LEAD = "shift_lead"

# Shape A, «Операційний день», in `Permission` declaration order — which is the
# order `RoleRecord` normalises to, so the comparison below can be a tuple and
# catch a reordering as well as an addition. Written out rather than derived
# from anything: a list that computes itself from the code it is checking
# cannot disagree with it.
OPERATIONAL_DAY = (
    Permission.PRINT_LABELS,
    Permission.PRINT_TRAINEE_LABELS,
    Permission.VIEW_OWN_LOGS,
    Permission.VIEW_ALL_LOGS,
    Permission.OVERRIDE_ATTENDANCE,
    Permission.DOWNLOAD_EXCEL,
    Permission.REGISTER_WORKERS,
    Permission.ARCHIVE_WORKERS,
    Permission.SUBMIT_REPORTS,
    Permission.VIEW_WAREHOUSE,
    # 25.09.2026, a7d2e9c4b163 amended in place («Р-16»): the owner answered
    # that only rank 5 and above retire a post, and that the requests from
    # below go to «управляющие смены, директоры». The dictionary opens on this
    # right, so it left the director's keys below — the one key that did. It
    # stands here, not at the end: the map lists rights in `Permission`'s
    # declaration order, and this one is older than everything after it.
    Permission.MANAGE_POSTS,
    Permission.ACCESS_CONTROL_PANEL,
    # 11.09.2026, e3a9f6c1b724: split off VIEW_ALL_LOGS above, so the shape
    # did not widen — the bundle keeps printing for others as it did.
    Permission.PRINT_FOR_OTHERS,
    # 11.09.2026, a3f7d1c5e982 (batch «З»): the scanned shop floor, seen and
    # run. These two DID widen the shape, deliberately — new capabilities,
    # not a split — and neither is one of the director's keys below.
    Permission.VIEW_PRODUCTION,
    Permission.MANAGE_PRODUCTION,
    # 24.09.2026, a7d2e9c4b163 (batch «Р», items «Р-15» and «Р-16»). Neither
    # is a key of the director's kind, and neither widens what this bundle
    # could already do: REGISTER_WORKERS above already assigns any post, and
    # «Принтери» stood behind MANAGE_SYSTEM, which this bundle never held —
    # so the printers one is a real grant, made by the rule that rank 5 and
    # above hold every right batch «Р» adds on the morning it adds it.
    Permission.ASSIGN_TRADE_POSTS,
    Permission.MANAGE_PRINTERS,
    # The same morning «Журнал» left MANAGE_SYSTEM for a right of its own,
    # and this bundle reads it by the same rank-5 rule — a real grant too.
    Permission.VIEW_ACTION_LOGS,
)

# 07.10.2026, d4a8f2c6e917 («Х-1»). The owner: «у управляющего смены должны быть абсолютно такие же права, как и у директора» — one rung below him. Shape
# A ends here: the ten keys the director held and this bundle did not, plus the
# two roster rights of «Х-6». Written out in `Permission` order, as above, so a
# right added to the enum and forgotten here fails the equality below rather
# than slipping in or out unseen.
DIRECTOR_ONE_RUNG_LOWER = (
    Permission.PRINT_LABELS,
    Permission.PRINT_TRAINEE_LABELS,
    Permission.VIEW_OWN_LOGS,
    Permission.VIEW_ALL_LOGS,
    Permission.OVERRIDE_ATTENDANCE,
    Permission.DOWNLOAD_EXCEL,
    Permission.EXPORT_SALARY,
    Permission.REGISTER_WORKERS,
    Permission.DELETE_WORKERS,
    Permission.ARCHIVE_WORKERS,
    Permission.SUBMIT_REPORTS,
    Permission.VIEW_WAREHOUSE,
    Permission.MANAGE_WAREHOUSE,
    Permission.MANAGE_ORDERS,
    Permission.APPROVE_ORDERS,
    Permission.MANAGE_POSTS,
    Permission.ASSIGN_ROLES,
    Permission.MANAGE_SYSTEM,
    Permission.ACCESS_CONTROL_PANEL,
    Permission.PRINT_FOR_OTHERS,
    Permission.VIEW_PRODUCTION,
    Permission.MANAGE_PRODUCTION,
    Permission.VIEW_AS_OTHER,
    Permission.ERASE_LABELS,
    Permission.ASSIGN_TRADE_POSTS,
    Permission.MANAGE_PRINTERS,
    Permission.VIEW_ACTION_LOGS,
    Permission.MANAGE_DEVICES,
    Permission.LEAD_EVERYONE,
    Permission.LEAD_OUTSIDE_TRADES,
    # 25.10.2026, c9e4a7d2f158 («КЯ-4»): the corrections of the production
    # book, by the rank-5 rule — the shift lead puts the book right as the
    # foreman and the director do.
    Permission.CORRECT_PRODUCTION,
    # 29.10.2026, e7b3d9f2a614 («Х-9»): a day corrected after its export,
    # in one confirmed press — the director, the programmer and this bundle.
    Permission.CORRECT_EXPORTED_DAY,
    # 13.11.2026, b8d4f2a6c913 («БХ-1»): the office key — this bundle appoints
    # «Бухгалтер» and the other office posts, up to its own rank.
    Permission.ASSIGN_OFFICE_POSTS,
    # 07.12.2026, d6b3f9a2c847 («ДЛ-2»): the merge of duplicate cards leaves
    # «Лише програміст» — this bundle merges cards below its own rank.
    Permission.MERGE_WORKERS,
    # 10.12.2026, c5e9a3d71f24 («ПМ-1a»): the panel's assistant, from
    # «Груп лідер» up.
    Permission.USE_ASSISTANT,
    # 10.12.2026, e4b8c2f6a917 («БХ-2a»): the rates and the rules of «Оплати»,
    # split off EXPORT_SALARY — this bundle held that, so it holds both.
    Permission.MANAGE_PAY_RATES,
    # 18.12.2026, a7c4e2f9d318 («Ж-14»): the journal of acts with people,
    # seeded on every bundle holding VIEW_ACTION_LOGS, this one among them.
    Permission.VIEW_PEOPLE_LOGS,
)

# What stays out of this bundle since «Х-1»: the programmer's two keys and
# nothing else — erasing the journal, and the order partner's post («У-1»).
# Until 07.10.2026 this list held the director's ten as well, each argued about
# in its day (the bundle, the settings, the payroll workbook, the deletion, the
# stock, the two order rights, the devices of «С»); the owner's word moved them
# all at once.
PROGRAMMER_ONLY_KEYS = (
    Permission.DELETE_ACTION_LOGS,
    Permission.ASSIGN_EXTERNAL_POSTS,
)

MIGRATION = (
    Path(__file__).resolve().parent.parent
    / "alembic"
    / "versions"
    / "b6e4d9a2c751_org_chart_roles.py"
)


@pytest.fixture(scope="module")
def migration():
    """`b6e4d9a2c751` as a module, loaded from its file.

    Read by path rather than imported, the way `test_staging_stack.py` reads
    `scripts/staging_migrate.py`: `alembic/versions` is not a package, its
    modules are found by Alembic's own loader, and two of the revision ids in
    it start with a digit, so `import` is not a general option there at all.
    Executing the file is safe — everything at module level is a constant, and
    `upgrade()` does something only when Alembic hands it a bind.
    """
    spec = importlib.util.spec_from_file_location("b6e4d9a2c751_org_chart_roles", MIGRATION)
    assert spec and spec.loader, MIGRATION
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --------------------------------------------------------------------------
# The bundle
# --------------------------------------------------------------------------


def test_the_shift_lead_holds_exactly_the_directors_set_one_rung_lower():
    """Thirty-seven rights, in order, and not a thirty-eighth.

    Thirty-seven since 18.12.2026 («Ж-14»): `view_people_logs`.

    Thirty-six since 10.12.2026 («БХ-2a»): `manage_pay_rates`.

    Thirty-five since 10.12.2026 («ПМ-1a»): `use_assistant`.

    Thirty-four since 07.12.2026 («ДЛ-2»): `merge_workers`.

    Thirty-three since 13.11.2026 («БХ-1»): `assign_office_posts`.

    Thirty-one since 25.10.2026 («КЯ-4»): `correct_production`.

    Since 07.10.2026 («Х-1»): every right of the enum but the programmer's two.
    The history below is the shape this replaced.

    Eighteen rights until then.

    Eleven until 11.09.2026, when PRINT_FOR_OTHERS was split off VIEW_ALL_LOGS
    and every bundle that held both that and PRINT_LABELS kept printing for
    others under the new name — a rename of a capability, not a grant. The
    same day batch «З» added the two shop-floor rights, and those ARE a grant:
    the owner's plan names this bundle among the four that run the floor.

    Sixteen since 24.09.2026: batch «Р» set itself the rule that rank 5 and
    above hold every right it adds, on the morning it adds it, so that no
    screen appears for a foreman before it appears for the people who answer
    for him. `assign_trade_posts` opens nothing new here; `manage_printers`
    does, because «Принтери» left MANAGE_SYSTEM, which this bundle never held.
    Eighteen since 25.09.2026: «Журнал» the same way, and `manage_posts`, the
    owner's answer that the post requests are decided at rank 5 and above.

    Equality rather than a subset check: the owner may tick another box in
    «Системні ролі» any morning and that is the point of bundles being data,
    but the map that SHIPS is the floor the plant falls back to when the table
    is empty or unreadable, and a right that appears there appears for every
    wearer of the bundle at once, without anybody deciding it.
    """
    assert BUILTIN_ROLES[SHIFT_LEAD].permissions == DIRECTOR_ONE_RUNG_LOWER
    # Shape A is inside it: «Х-1» added, it took nothing away.
    assert set(OPERATIONAL_DAY) <= set(DIRECTOR_ONE_RUNG_LOWER)


def test_the_shift_lead_holds_neither_of_the_programmers_keys():
    """The line «Х-1» draws, named right by right.

    The equality above already implies this. It is spelled out anyway because
    the two lists fail differently: that one reports that the shape changed,
    this one reports WHICH key was handed over — the sentence somebody needs
    when a diff quietly gives the shift lead the journal eraser.
    """
    held = set(BUILTIN_ROLES[SHIFT_LEAD].permissions)
    smuggled = [p.value for p in PROGRAMMER_ONLY_KEYS if p in held]
    assert not smuggled, f"«Керівник зміни» отримав права програміста: {smuggled}"


def test_the_shift_lead_stands_exactly_on_the_supervisor_threshold():
    """Rank 5 is the wiring, not a decoration.

    `supervisor_roles()` derives its answer from this number, so the bundle
    joins the five shift behaviours by standing here and by nothing else. It
    also has to stay BELOW full authority: since «Х-1» he holds the director's
    rights, and the ladder — strictly lower — is what keeps the director and
    the programmer out of his reach.
    """
    record = BUILTIN_ROLES[SHIFT_LEAD]

    assert record.rank == SUPERVISOR_RANK
    assert record.rank < FULL_AUTHORITY_RANK


def test_the_shift_lead_keeps_its_place_in_the_org_chart():
    """display_order 35, between «Програміст» (30) and «Бригадир» (40).

    Slot 10 was free — e5b2c8a41f36 vacated it — and it is the one number this
    bundle may not have: 10 sits ABOVE «Директор» at 20, and the head of this
    list is asserted precisely because a bundle that outranks nobody must not
    head the org chart. The column exists so that a place left by a retirement
    is filled without renumbering anybody, and 35 does that.
    """
    places = {code: record.display_order for code, record in BUILTIN_ROLES.items()}

    assert places[SHIFT_LEAD] == 35
    assert places["programmer"] < places[SHIFT_LEAD] < places["sub_admin"]
    assert [record.code for record in ordered_roles()] == [
        "super_admin",
        "programmer",
        SHIFT_LEAD,
        "sub_admin",
        "hr",
        # «БХ-1» (13.11.2026): HR's sibling, display_order 55.
        "accountant",
        "senior",
        "worker",
    ]


def test_the_shift_lead_signs_in_and_stays_off_the_roster():
    """Two flags, both of which decide whether the bundle works at all.

    `long_session` is the password door: without it the wearer cannot sign in
    with a password and cannot bind Telegram, so the bundle would be a name on
    a screen. `is_management` is the other half of the same person — no
    «авто-явка» row written for them, off the foreman's roster as a person to
    be marked, out of the line broadcasts. `is_builtin` is what keeps the row
    from being deleted from the panel and what puts the code into the maps
    `core/security.py` derives at import.
    """
    record = BUILTIN_ROLES[SHIFT_LEAD]

    assert record.is_builtin is True
    assert record.is_management is True
    assert record.long_session is True
    assert record.is_post_base is False


def test_the_name_at_the_head_of_the_list_is_the_director():
    """The relabel, and the fact that it was only a relabel.

    «Керівник» became «Директор» because the owner reads this list as the org
    chart and the plant has a director. The CODE did not move: it is what sits
    in `workers.system_role`, in every token and in the break-glass protection
    of `services/role_service.py`, which keys on the code and never on the
    label. Nineteen rights and rank 6 were the same nineteen rights and the same
    rank they had been the day before.

    Twenty since 11.09.2026, and not because of the relabel: PRINT_FOR_OTHERS
    was split off VIEW_ALL_LOGS by e3a9f6c1b724, and a split lands in every
    bundle that could already print for somebody else, this one included.
    Twenty-two the same day, with the two shop-floor rights of a3f7d1c5e982.

    Twenty-three since 12.09.2026 («К-N15b», the owner's question 7): the
    view-as key sits on this bundle and on «Програміст», and on nothing else.
    It is counted here rather than left to the seed alone because the director
    holding it is what lets him switch the mode off at all — a right nobody in
    «Системні ролі» holds is a right nobody can untick.

    Twenty-four since 20.09.2026 («П-8»): `erase_labels`, the key that wipes a
    discarded label out of the database for good. It sits on this bundle and
    on «Програміст» and nowhere lower, for the same reason as the view-as key
    — the act cannot be undone from any screen, so it belongs to the two
    people who answer for the plant's numbers.

    Twenty-six since 24.09.2026 (batch «Р»): `assign_trade_posts`, which a
    senior needed and which this bundle could already do through
    REGISTER_WORKERS, and `manage_printers`, which is «Принтери» split off
    MANAGE_SYSTEM so a group leader can be handed the machines without the
    audit log. Neither is a key of the two above — both are held by every
    bundle of rank 5 and up, by the rule batch «Р» set for itself.

    Twenty-seven the same day: `view_action_logs`, «Журнал» split off
    MANAGE_SYSTEM onto a right of its own rather than VIEW_ALL_LOGS (audit
    L-1), under the same rule.

    Twenty-eight since 27.09.2026 (batch «С»): `manage_devices`, the page of
    every PC and device and the two acts on a PC. Unlike the three above it
    stopped at rank 6 -- a reboot stops a table, and the owner said
    «только у элиты» -- until 07.10.2026, when «Х-1» gave «Керівник зміни»
    the director's whole set, this key included.

    Thirty since 07.10.2026 («Х-6»): `lead_everyone` and
    `lead_outside_trades`, the two rights the roster reads instead of
    VIEW_ALL_LOGS. Both reach every bundle of rank 5 and up by the rule
    `test_permissions.py` asserts over the whole enum.

    Thirty-one since 23.10.2026 («И-5b»): `manage_accesses`, the registry
    «Доступи» and the leaver's checklist — this bundle and «Програміст», and,
    alone among the rights since «Х-1», not «Керівник зміни»
    (`OWNERS_ONLY_PERMISSIONS`).

    Thirty-two since 25.10.2026 («КЯ-4»): `correct_production`, the
    corrections of the production book — every builtin bundle that runs the
    floor, and «Старший».

    Thirty-three since 29.10.2026 («Х-9»): `correct_exported_day`, the
    confirmed correction of a day already on Drive.

    Thirty-four since 13.11.2026 («БХ-1»): `assign_office_posts`, the key to
    the posts of «Інше».

    Thirty-five since 07.12.2026 («ДЛ-2»): `merge_workers`, the merge of
    duplicate cards, no longer the programmer's alone.

    Thirty-six since 07.12.2026 («ЗК-1»): `answer_staff_requests`, the
    workers' «Звернення» of the topic «Інше» — the director's and HR's.

    Thirty-seven since 10.12.2026 («ПМ-1a»): `use_assistant`, the panel's
    assistant, from «Груп лідер» up.

    Thirty-eight since 10.12.2026 («ПМ-1a» S3): `manage_assistant`, the
    assistant's money settings — the director's and the programmer's, not
    this bundle's (`OWNERS_ONLY_PERMISSIONS`).

    Thirty-nine since 10.12.2026 («БХ-2a»): `manage_pay_rates`, the rates and
    the rules of «Оплати», split off `export_salary`.

    Forty since 18.12.2026 («Ж-14»): `view_people_logs`, the journal of acts
    with people, on every bundle that already read the whole journal.
    """
    director = BUILTIN_ROLES["super_admin"]

    assert director.label_uk == "Директор"
    assert director.rank == FULL_AUTHORITY_RANK
    assert director.display_order == 20
    assert len(director.permissions) == 40
    assert BUILTIN_ROLES[SHIFT_LEAD].label_uk == "Керівник зміни"


# --------------------------------------------------------------------------
# Who is management
# --------------------------------------------------------------------------


def test_management_is_decided_by_the_bundle_alone():
    """One post string, two bundles, two answers — which is the whole rule.

    The post is held constant on purpose: `is_management_worker` used to read
    both columns, so the pair below would have come out True and True, and the
    string would have been deciding. What the change means for rows that exist
    today is stated where it belongs, in tests/test_marking_rules.py; what is
    pinned here is the narrower structural fact that the function is a question
    about `system_role` and about nothing else.

    Unsaved rows: the function reads one attribute and consults the registry,
    and building this in the database would add a transaction to a question
    that has none.
    """
    on_the_bundle = Worker(system_role=SHIFT_LEAD, specialization="shift_supervisor")
    on_the_post_only = Worker(system_role="worker", specialization="shift_supervisor")

    assert is_management_worker(on_the_bundle) is True
    assert is_management_worker(on_the_post_only) is False


# --------------------------------------------------------------------------
# The migration and the shipped map, which must not drift
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def print_for_others_migration():
    """`e3a9f6c1b724`, loaded the same way and for the same reason as above."""
    path = MIGRATION.parent / "e3a9f6c1b724_print_for_others.py"
    spec = importlib.util.spec_from_file_location("e3a9f6c1b724_print_for_others", path)
    assert spec and spec.loader, path
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def posts_and_sections_migration():
    """`a7d2e9c4b163`, loaded the same way and for the same reason as above."""
    path = MIGRATION.parent / "a7d2e9c4b163_posts_and_sections.py"
    spec = importlib.util.spec_from_file_location("a7d2e9c4b163_posts_and_sections", path)
    assert spec and spec.loader, path
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def production_migration():
    """`a3f7d1c5e982`, loaded the same way and for the same reason as above."""
    path = MIGRATION.parent / "a3f7d1c5e982_production_floor.py"
    spec = importlib.util.spec_from_file_location("a3f7d1c5e982_production_floor", path)
    assert spec and spec.loader, path
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def corrections_migration():
    """`c9e4a7d2f158`, loaded the same way and for the same reason as above."""
    path = MIGRATION.parent / "c9e4a7d2f158_production_corrections.py"
    spec = importlib.util.spec_from_file_location("c9e4a7d2f158_production_corrections", path)
    assert spec and spec.loader, path
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def exported_day_migration():
    """`e7b3d9f2a614`, loaded the same way and for the same reason as above."""
    path = MIGRATION.parent / "e7b3d9f2a614_management_shift_and_exported_day_right.py"
    spec = importlib.util.spec_from_file_location("e7b3d9f2a614_exported_day", path)
    assert spec and spec.loader, path
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def supervisor_rights_migration():
    """`d4a8f2c6e917`, loaded the same way and for the same reason as above."""
    path = MIGRATION.parent / "d4a8f2c6e917_supervisor_rights.py"
    spec = importlib.util.spec_from_file_location("d4a8f2c6e917_supervisor_rights", path)
    assert spec and spec.loader, path
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def office_posts_migration():
    """`b8d4f2a6c913`, loaded the same way and for the same reason as above."""
    path = MIGRATION.parent / "b8d4f2a6c913_office_posts_and_accountant.py"
    spec = importlib.util.spec_from_file_location("b8d4f2a6c913_office_posts", path)
    assert spec and spec.loader, path
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def merge_rights_migration():
    """`d6b3f9a2c847`, loaded the same way and for the same reason as above."""
    path = MIGRATION.parent / "d6b3f9a2c847_merge_workers_for_the_keepers.py"
    spec = importlib.util.spec_from_file_location("d6b3f9a2c847_merge_rights", path)
    assert spec and spec.loader, path
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def assistant_migration():
    """`c5e9a3d71f24`, loaded the same way and for the same reason as above."""
    path = MIGRATION.parent / "c5e9a3d71f24_assistant_threads_and_settings.py"
    spec = importlib.util.spec_from_file_location("c5e9a3d71f24_assistant", path)
    assert spec and spec.loader, path
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def people_journal_migration():
    """`a7c4e2f9d318` («Ж-14»), loaded the same way and for the same reason."""
    path = MIGRATION.parent / "a7c4e2f9d318_people_journal_right.py"
    spec = importlib.util.spec_from_file_location("a7c4e2f9d318_people_journal", path)
    assert spec and spec.loader, path
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def pay_rates_migration():
    """`e4b8c2f6a917` («БХ-2a»), loaded the same way and for the same reason."""
    path = MIGRATION.parent / "e4b8c2f6a917_manage_pay_rates_right.py"
    spec = importlib.util.spec_from_file_location("e4b8c2f6a917_pay_rates", path)
    assert spec and spec.loader, path
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_migrations_freeze_the_same_rights(
    migration,
    print_for_others_migration,
    production_migration,
    posts_and_sections_migration,
    supervisor_rights_migration,
    corrections_migration,
    exported_day_migration,
    office_posts_migration,
    merge_rights_migration,
    assistant_migration,
    pay_rates_migration,
    people_journal_migration,
):
    """The copies of shape A, compared as text.

    `b6e4d9a2c751` spells its list out as strings and imports nothing from
    `core.*`, which is the doctrine and is right: a migration reproduces one
    day forever, and an import reproduces whatever the application says next
    year. The cost of that doctrine is exactly this drift, and it is a silent
    one — the database wins over the code wholesale, so a plant seeded with
    twelve rights and an image shipping eleven answers differently in the API
    and in `auth_bot` before its first refresh, and differently again in this
    whole suite, which runs on the fallback map.

    Since 11.09.2026 the seeded list is two migrations deep: b6e4d9a2c751's
    frozen eleven, then e3a9f6c1b724's grant appended — it is the last member
    of `Permission`, so declaration order puts it at the end. The frozen list
    is not edited to match; a migration that already ran on the plant is a
    record of what it wrote that day. Later the same day it became three deep:
    a3f7d1c5e982 appends the two shop-floor rights, in the order `Permission`
    declares them. Four deep since 24.09.2026: a7d2e9c4b163 appends the two
    rights of batch «Р», and seeds them here by code because this bundle is one
    of the three the batch's own rank rule names. The same file seeds
    `manage_posts` here since its in-place amendment of 25.09.2026. Five deep
    since 07.10.2026: d4a8f2c6e917 hands this bundle the director's ten and
    the two roster rights of «Х-6», by code. Six deep since 25.10.2026:
    c9e4a7d2f158 seeds `correct_production` here by code («КЯ-4»). Seven deep
    since 29.10.2026: e7b3d9f2a614 seeds `correct_exported_day` the same way
    («Х-9»). Eight deep since 13.11.2026: b8d4f2a6c913 seeds
    `assign_office_posts` the same way («БХ-1»). Nine deep since 07.12.2026:
    d6b3f9a2c847 seeds `merge_workers` the same way («ДЛ-2»). Ten deep since
    10.12.2026: c5e9a3d71f24 seeds `use_assistant` the same way («ПМ-1a»).
    Eleven deep the same day: e4b8c2f6a917 seeds `manage_pay_rates` on every
    bundle holding `export_salary` but the builtin accountant («БХ-2a»), by
    condition rather than by a list of holders. Twelve deep since 18.12.2026:
    a7c4e2f9d318 seeds `view_people_logs` on every bundle holding
    `view_action_logs` («Ж-14»), by condition as well.
    """
    shipped = [permission.value for permission in BUILTIN_ROLES[SHIFT_LEAD].permissions]

    # Put back into declaration order, which is how the map lists them:
    # `manage_posts` is older than the rights appended before it here.
    def declared(codes: list[str]) -> list[str]:
        return [p.value for p in ordered_permissions(Permission(code) for code in codes)]

    assert SHIFT_LEAD in print_for_others_migration.BUILTIN_HOLDERS
    assert SHIFT_LEAD in production_migration.BUILTIN_HOLDERS
    assert SHIFT_LEAD in posts_and_sections_migration.TRADE_ASSIGNERS
    assert SHIFT_LEAD in posts_and_sections_migration.FULL_AUTHORITY
    assert supervisor_rights_migration.SHIFT_LEAD == SHIFT_LEAD
    assert SHIFT_LEAD in supervisor_rights_migration.SUPERVISORS
    assert SHIFT_LEAD in corrections_migration.BUILTIN_HOLDERS
    assert SHIFT_LEAD in exported_day_migration.BUILTIN_HOLDERS
    assert SHIFT_LEAD in office_posts_migration.BUILTIN_HOLDERS
    assert SHIFT_LEAD in merge_rights_migration.BUILTIN_HOLDERS
    assert SHIFT_LEAD in assistant_migration.BUILTIN_HOLDERS
    assert SHIFT_LEAD != pay_rates_migration.ACCOUNTANT
    assert pay_rates_migration.EXPORT_SALARY in shipped
    assert people_journal_migration.VIEW_ACTION_LOGS in shipped
    assert shipped == declared(
        [
            *migration.SHIFT_LEAD_PERMISSIONS,
            print_for_others_migration.PRINT_FOR_OTHERS,
            *production_migration.RIGHTS,
            posts_and_sections_migration.ASSIGN_TRADE_POSTS,
            posts_and_sections_migration.MANAGE_PRINTERS,
            posts_and_sections_migration.VIEW_ACTION_LOGS,
            posts_and_sections_migration.MANAGE_POSTS,
            *supervisor_rights_migration.DIRECTORS_RIGHTS,
            *supervisor_rights_migration.NEW_RIGHTS,
            corrections_migration.CORRECT_PRODUCTION,
            exported_day_migration.CORRECT_EXPORTED_DAY,
            office_posts_migration.ASSIGN_OFFICE_POSTS,
            merge_rights_migration.MERGE_WORKERS,
            assistant_migration.USE_ASSISTANT,
            pay_rates_migration.MANAGE_PAY_RATES,
            people_journal_migration.VIEW_PEOPLE_LOGS,
        ]
    )


def test_the_migration_writes_the_bundle_the_image_ships(migration):
    """Code, label, rank and place — the row and the record, side by side."""
    record = BUILTIN_ROLES[SHIFT_LEAD]

    assert record.code == migration.SHIFT_LEAD
    assert record.label_uk == migration.SHIFT_LEAD_LABEL
    assert record.rank == migration.SHIFT_LEAD_RANK
    assert record.display_order == migration.SHIFT_LEAD_DISPLAY_ORDER
    assert BUILTIN_ROLES["super_admin"].label_uk == migration.NEW_LABEL


def test_the_two_job_titles_are_cut_from_the_bundles_that_name_them(migration):
    """Each new post's `post_{id}` clone comes off the bundle of the same name.

    The clone source is the whole safety of step 3. `seed_post_bundle` defaults
    to «Працівник», and a post «Директор» whose base was a worker clone would
    demote its wearer to rank 0 on the first dossier save — which is precisely
    the person nobody else can put back.
    """
    assert migration.POSTS == (
        ("director", "Директор", "super_admin"),
        ("shift_supervisor", "Керівник зміни", SHIFT_LEAD),
    )
    for _code, label, source in migration.POSTS:
        assert BUILTIN_ROLES[source].label_uk == label
