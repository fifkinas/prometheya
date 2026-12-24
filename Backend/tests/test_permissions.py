"""
The permission matrix as it SHIPS. Pure Python, no database.

These checks look trivial, but each one corresponds to a real hole found during
the audit -- and this is exactly the kind of mistake that a single "harmless"
edit to a dictionary brings straight back.

Since batch 10 the live map is a pair of tables the director edits, and what is
pinned here is BUILTIN_ROLES: the map baked into the image, seeded into `roles`
by migration f2a6c9b4d817, and fallen back to whenever that table is empty or
unreadable. It is the floor the plant stands on when the data goes wrong, so it
is exactly the thing worth pinning. The editing rules live in
tests/test_role_registry.py.
"""

import pytest

from core.role_registry import (
    BUILTIN_ROLES,
    EXTERNAL_ONLY_PERMISSIONS,
    OFFICE_KEY_PERMISSIONS,
    OWNERS_ONLY_PERMISSIONS,
    PROGRAMMER_ONLY_PERMISSIONS,
    SUPERVISOR_RANK,
    UNORDERED_ROLE,
    role_display_order,
)
from core.security import (
    MANAGEMENT_ROLES,
    PASSWORD_2FA_ROLES,
    ROLE_PERMISSIONS,
    Permission,
    permissions_for,
)
from database.models import Worker


@pytest.fixture
def make_worker_obj():
    """A plain, unsaved Worker instance — enough for pure permission math."""

    def _make(system_role: str = "worker", **kwargs) -> Worker:
        return Worker(system_role=system_role, **kwargs)

    return _make


def test_every_management_bundle_has_permissions():
    """
    «Директор» and hr lived in the data and in query filters but had no entry
    in ROLE_PERMISSIONS. `.get(role, [])` quietly returned an empty list, so
    such a user got a 403 on every protected route -- including the very panel
    the role was created for. Written as a loop over the whole map rather than
    over two names, so a bundle added tomorrow cannot repeat it.
    """
    for role, record in BUILTIN_ROLES.items():
        if not record.is_management:
            continue
        assert ROLE_PERMISSIONS.get(role), f"роль {role} лишилася без прав"
        assert Permission.VIEW_ALL_LOGS in ROLE_PERMISSIONS[role]


def test_worker_cannot_see_other_peoples_data():
    perms = ROLE_PERMISSIONS["worker"]
    assert Permission.VIEW_ALL_LOGS not in perms
    assert Permission.DOWNLOAD_EXCEL not in perms
    assert Permission.MANAGE_WAREHOUSE not in perms
    assert Permission.MANAGE_SYSTEM not in perms


@pytest.mark.parametrize("role", ["worker", "sub_admin", "hr"])
def test_warehouse_writes_are_not_granted_by_a_read_permission(role):
    """
    Warehouse writes were once protected by a READ permission (VIEW_ALL_LOGS),
    which every bundle that reads the reports holds. So anyone with access to
    the reports could write the stock down to zero. The write permission is now
    its own.

    «Керівник зміни» left this list on 07.10.2026 («Х-1»): he holds the
    director's set, the stock writes included, by its own right and not by
    reading the reports.
    """
    perms = ROLE_PERMISSIONS[role]
    assert Permission.MANAGE_WAREHOUSE not in perms
    if role == "sub_admin":
        # Reading is still allowed -- taking it away would break the reports.
        assert Permission.VIEW_ALL_LOGS in perms


def test_hr_reads_the_calendar_and_not_the_warehouse():
    """
    «HR менеджер должен видеть только HR календарь» — the owner, 19.08.2026.

    The calendar and the warehouse screen were both gated on VIEW_ALL_LOGS, so
    they came as a pair and neither could be handed over without the other.
    Breaking that pair is the entire reason VIEW_WAREHOUSE exists — an hr
    bundle that quietly picks it back up puts the stock on the HR manager's
    screen again.
    """
    perms = ROLE_PERMISSIONS["hr"]
    assert Permission.VIEW_ALL_LOGS in perms
    assert Permission.VIEW_WAREHOUSE not in perms
    # And the two rights the foreman panel needs. The panel itself is open to
    # any signed-in manager by design (D-2); what keeps HR out of it is holding
    # neither of these.
    assert Permission.SUBMIT_REPORTS not in perms
    assert Permission.PRINT_LABELS not in perms


def test_hr_archives_without_the_right_to_delete():
    """
    Batch «Г5» (the owner, 28.08.2026): «this person has left» lands on HR's
    desk first, but the only right that could archive also deleted outright —
    the row gone and the payroll number back in circulation. The pair pinned
    here IS the feature: gaining the first right must not smuggle the second.
    """
    perms = ROLE_PERMISSIONS["hr"]
    assert Permission.ARCHIVE_WORKERS in perms
    assert Permission.DELETE_WORKERS not in perms


def test_every_deleter_can_also_archive():
    """The split follows the capability: archiving was inside DELETE_WORKERS,
    so whoever could archive yesterday still can — a split renames a
    capability and is not allowed to take one away (the view_warehouse
    lesson, third time round)."""
    for role, record in BUILTIN_ROLES.items():
        if Permission.DELETE_WORKERS in record.permissions:
            assert Permission.ARCHIVE_WORKERS in record.permissions, (
                f"роль {role} втратила архів у розколі"
            )


def test_the_warehouse_split_took_the_screen_from_nobody_else():
    """
    Before VIEW_WAREHOUSE, VIEW_ALL_LOGS opened `/warehouse`. Every other
    holder of it therefore has to come out of the split with the new right as
    well, or the screen goes dark for a shift supervisor who has had it since
    the beginning. Exactly one bundle was meant to lose it; «Бухгалтер»
    («БХ-1», 13.11.2026) was born without it, reading people and pay only.
    """
    lost = {
        role
        for role, perms in ROLE_PERMISSIONS.items()
        if Permission.VIEW_ALL_LOGS in perms and Permission.VIEW_WAREHOUSE not in perms
    }
    assert lost == {"hr", "accountant"}


def test_correcting_the_calendar_is_not_granted_by_reading_it():
    """
    The same shape of mistake as the warehouse one above, found on 22.08.2026:
    the single-row override, the day-wide override and «Скинути явку» were all
    gated on VIEW_ALL_LOGS. That is the right to SEE the calendar, and every
    foreman holds it — so any foreman could erase any worker's day, and the
    erased day went into payroll.

    «Бригадир» is the one bundle meant to lose it: he marks his own shift
    through the foreman panel, which has its own guard, while these routes
    reach across every foreman's shift at once.

    «Керівник зміни» joined the holders in «Ж-1b» (05.09.2026) and is the only
    one of them that is neither full authority nor the office: correcting
    attendance across every brigade is what `core/permissions.py` calls this
    right's own job description, and it is the bundle that job belongs to.
    """
    holders = {r for r, p in ROLE_PERMISSIONS.items() if Permission.OVERRIDE_ATTENDANCE in p}
    assert holders == {"super_admin", "hr", "programmer", "shift_lead"}
    assert Permission.VIEW_ALL_LOGS in ROLE_PERMISSIONS["sub_admin"]
    assert Permission.OVERRIDE_ATTENDANCE not in ROLE_PERMISSIONS["sub_admin"]


def test_correcting_the_calendar_implies_seeing_it():
    """A bundle that may rewrite a day but not read one can only work blind."""
    for role, perms in ROLE_PERMISSIONS.items():
        if Permission.OVERRIDE_ATTENDANCE in perms:
            assert Permission.VIEW_ALL_LOGS in perms, f"{role} править явку, але не бачить її"


def test_writing_the_warehouse_implies_reading_it():
    """A bundle that may change stock but not see it can only work blind."""
    for role, perms in ROLE_PERMISSIONS.items():
        if Permission.MANAGE_WAREHOUSE in perms:
            assert Permission.VIEW_WAREHOUSE in perms, f"{role} пише склад, але не бачить його"


def test_running_the_shop_floor_implies_seeing_it():
    """A bundle that may mark a pack defective but not see the board can only
    work blind — the same pairing as the two above, for batch «З»."""
    for role, perms in ROLE_PERMISSIONS.items():
        if Permission.MANAGE_PRODUCTION in perms:
            assert Permission.VIEW_PRODUCTION in perms, f"{role} керує цехом, але не бачить його"
        # «КЯ-4»: the corrections are drawn on «Виробництво».
        if Permission.CORRECT_PRODUCTION in perms:
            assert Permission.VIEW_PRODUCTION in perms, (
                f"{role} виправляє облік, але не бачить його"
            )


def test_the_shop_floor_is_run_by_the_four_bundles_that_run_the_floor():
    """
    VIEW_PRODUCTION and MANAGE_PRODUCTION are new capabilities (11.09.2026),
    not a split, so they went to a named list rather than following another
    right: the director, the programmer, the shift lead and the foreman.

    «Старший» is left out of MANAGE_PRODUCTION on purpose — the tables,
    their QR sheets and the current article are management. Since «КЯ-4»
    (25.10.2026, the owner: «груп лидер, управляющий и выше») he reads the
    board and corrects the book: VIEW_PRODUCTION and CORRECT_PRODUCTION, the
    named extras below. HR keeps the calendar and nothing on the floor.
    """
    floor = {"super_admin", "programmer", "shift_lead", "sub_admin"}
    holders = {r for r, p in ROLE_PERMISSIONS.items() if Permission.MANAGE_PRODUCTION in p}
    assert holders == floor
    for right in (Permission.VIEW_PRODUCTION, Permission.CORRECT_PRODUCTION):
        holders = {r for r, p in ROLE_PERMISSIONS.items() if right in p}
        assert holders == floor | {"senior"}, right


def test_only_top_roles_manage_the_system():
    holders = {r for r, p in ROLE_PERMISSIONS.items() if Permission.MANAGE_SYSTEM in p}
    # «Програміст» joined «Директор» at the top on 27.08.2026 and holds the
    # same rights plus the journal key. «Керівник зміни» joined them on
    # 07.10.2026 («Х-1», the owner: «такие же права, как и у директора») —
    # the three bundles of SUPERVISOR_RANK and up, which is what «top» means
    # here now. Below them nobody: the settings and «скинути явку за день»
    # still live behind this one right, and a foreman or HR who picks it up
    # is the mistake this test exists to catch.
    assert holders == {"super_admin", "programmer", "shift_lead"}


def test_every_bundle_of_rank_five_and_up_holds_every_right_but_the_programmers_pair():
    """«Х-1» (07.10.2026), the rule written once over the whole enum.

    Batch «Р» (24.09.2026) pinned the three rights it added onto the three
    top bundles one by one, and every batch after it had to remember to do
    the same. This replaces that list: a bundle of rank 5 and up holds every
    `Permission` member except `PROGRAMMER_ONLY_PERMISSIONS`, so a right
    seeded to the director tomorrow and forgotten on the shift lead fails
    here, and so does one forgotten on both.

    One written exception since 23.10.2026 («И-5b», decision 8): the shift
    lead holds everything but `OWNERS_ONLY_PERMISSIONS` as well — the
    registry «Доступи» is the director's and the programmer's.

    «ЗВ-4» (P-127): the external-only rights are nobody's on the plant -- an
    outside partner's bundle alone may hold them -- so «every right» reads
    «every plant right».

    «Ж-16b» (24.12.2026): `edit_any_photo` is HR's alone -- whoever outranks
    a person changes that photograph by the ladder -- and is given with the
    office key (`OFFICE_KEY_PERMISSIONS`).
    """
    everything = set(Permission) - set(EXTERNAL_ONLY_PERMISSIONS) - set(OFFICE_KEY_PERMISSIONS)
    expected = everything - set(PROGRAMMER_ONLY_PERMISSIONS)
    supervisors = {
        code: record for code, record in BUILTIN_ROLES.items() if record.rank >= SUPERVISOR_RANK
    }
    assert set(supervisors) == {"shift_lead", "super_admin", "programmer"}
    for code, record in supervisors.items():
        if code == "programmer":
            continue
        wanted = expected - set(OWNERS_ONLY_PERMISSIONS) if code == "shift_lead" else expected
        missing = wanted - set(record.permissions)
        assert not missing, (code, sorted(p.value for p in missing))


def test_the_registry_of_accesses_is_the_two_owners_and_not_the_shift_lead():
    """«И-5b», decision 8: MANAGE_ACCESSES sits on «Директор» and «Програміст»
    only. The shift lead's MANAGE_SYSTEM is not the door to the map of the
    plant's keys, and no bundle below rank 6 carries it either."""
    holders = {
        code
        for code, record in BUILTIN_ROLES.items()
        if Permission.MANAGE_ACCESSES in record.permissions
    }
    assert holders == {"super_admin", "programmer"}
    # «ЗК-1»: «Звернення» of the topic «Інше» joined the list — the owner's
    # «директор і HR»; «HR-Менеджер» (rank 4) holds it by its own bundle.
    # «ПМ-1a» S3: the assistant's money settings joined it — the shift lead
    # could raise his own daily limit and the plant's budget.
    assert set(OWNERS_ONLY_PERMISSIONS) == {
        Permission.MANAGE_ACCESSES,
        Permission.ANSWER_STAFF_REQUESTS,
        Permission.MANAGE_ASSISTANT,
    }
    assistant_keepers = {
        code
        for code, record in BUILTIN_ROLES.items()
        if Permission.MANAGE_ASSISTANT in record.permissions
    }
    assert assistant_keepers == {"super_admin", "programmer"}
    staff_readers = {
        code
        for code, record in BUILTIN_ROLES.items()
        if Permission.ANSWER_STAFF_REQUESTS in record.permissions
    }
    assert staff_readers == {"super_admin", "programmer", "hr"}
    assert Permission.MANAGE_ACCESSES not in BUILTIN_ROLES["shift_lead"].permissions


def test_the_two_owners_hold_everything_but_the_named_exceptions():
    """The completeness pin of «Р-16», kept literal beside the rule above.

    «Програміст» holds every right the enum has; «Директор» holds every one but
    the journal-emptying key and, since 02.10.2026 («У-1»), the key to the
    order partner's post -- both the programmer's alone. The merge of two
    cards of one person was the third from «ДЛ-1b» (25.11.2026) until «ДЛ-2»
    (06.12.2026) gave it to the director and the keepers. A right added
    tomorrow fails here until one of the two is given it or the exception is
    written down with its reason. The same pair is
    `PROGRAMMER_ONLY_PERMISSIONS`; the literal stays so that growing that
    tuple is a visible edit here too.

    «ЗВ-4»: «every right» is every plant right -- `view_floor` is an outside
    partner's alone, and the programmer gives it without holding it
    (`admin_authority.grantable_rights`). «Ж-16b»: the same goes for
    `edit_any_photo`, HR's alone and given with the office key.
    """
    assert set(EXTERNAL_ONLY_PERMISSIONS) == {Permission.VIEW_FLOOR}
    assert set(OFFICE_KEY_PERMISSIONS) == {Permission.EDIT_ANY_PHOTO}
    everything = set(Permission) - set(EXTERNAL_ONLY_PERMISSIONS) - set(OFFICE_KEY_PERMISSIONS)
    assert set(ROLE_PERMISSIONS["programmer"]) == everything
    assert not set(EXTERNAL_ONLY_PERMISSIONS) & {
        p for record in BUILTIN_ROLES.values() for p in record.permissions
    }
    # «ЗК-1»: the bug reports are the programmer's alone (P-180 D4).
    assert everything - set(ROLE_PERMISSIONS["super_admin"]) == {
        Permission.DELETE_ACTION_LOGS,
        Permission.ASSIGN_EXTERNAL_POSTS,
        Permission.ANSWER_BUG_REPORTS,
    }
    assert set(PROGRAMMER_ONLY_PERMISSIONS) == {
        Permission.DELETE_ACTION_LOGS,
        Permission.ASSIGN_EXTERNAL_POSTS,
        Permission.ANSWER_BUG_REPORTS,
    }


def test_the_journal_is_not_read_on_the_calendar_key():
    """Audit L-1, restated for the right of its own (24.09.2026): no builtin
    below rank 5 reads the plant-wide journal — «Бригадир» and the HR manager
    hold VIEW_ALL_LOGS, and that must open nothing here."""
    readers = {r for r, p in ROLE_PERMISSIONS.items() if Permission.VIEW_ACTION_LOGS in p}
    assert readers == {"shift_lead", "super_admin", "programmer"}


def test_access_control_panel_holders():
    """The panel is the screen; MANAGE_SYSTEM is the dangerous half inside it.

    The panel itself is open to any signed-in manager by design (D-2) and
    every tab in it is gated on its own right, so reaching it grants nothing
    on its own. «Керівник зміни» held this and not that until 07.10.2026; he
    holds both since «Х-1». «Старший» since «КЯ-4» (25.10.2026): he is not a
    manager, so the D-2 door is shut to him without the right, and his bundle
    narrows the panel to «Виробництво» (`control_panel_sections`).
    «Бухгалтер» since «БХ-1» (13.11.2026): narrowed to «Люди» and «Оплати».
    """
    holders = {r for r, p in ROLE_PERMISSIONS.items() if Permission.ACCESS_CONTROL_PANEL in p}
    assert holders == {"super_admin", "programmer", "shift_lead", "senior", "accountant"}


def test_choosing_a_bundle_is_a_narrower_right_than_editing_one():
    """`assign_roles`, split off MANAGE_SYSTEM on 27.08.2026.

    HR was raised to rank 4 so a foreman's card would be hers to keep, and the
    bundle on it is part of the card. The only key to that door was
    MANAGE_SYSTEM — which is also the audit log and the printer registry, the
    two things she has been deliberately refused since 21.08.2026. So the
    capability was split, exactly as manage_posts and export_salary were.
    """
    assigners = {r for r, p in ROLE_PERMISSIONS.items() if Permission.ASSIGN_ROLES in p}
    # «Керівник зміни» since 07.10.2026 («Х-1»), below the director and the
    # programmer by the ladder. HR held it from 27.08.2026 until «Ж-13»
    # (P-239, 18.12.2026): she gives plain posts only, and a bundle is not one.
    assert assigners == {"super_admin", "programmer", "shift_lead"}
    assert Permission.MANAGE_SYSTEM not in ROLE_PERMISSIONS["hr"]
    # The foreman registers people; he does not decide what they may do.
    assert Permission.ASSIGN_ROLES not in ROLE_PERMISSIONS["sub_admin"]


def test_writing_an_order_and_approving_one_are_two_separate_rights():
    """Batch «Ж-0». An order is a request, and a request whose author may also
    grant it is not a request.

    The shipped map gives both to the top tier — somebody has to be able to
    approve on day one — but the pair must stay separable, because the whole
    point is the accountant's bundle: `manage_orders` and not the other. A
    later edit that folds them into one right, or hands `approve_orders` to
    whoever may merely submit, puts the approval step back in the author's
    hands.
    """
    holders_of_writing = {r for r, p in ROLE_PERMISSIONS.items() if Permission.MANAGE_ORDERS in p}
    holders_of_approval = {r for r, p in ROLE_PERMISSIONS.items() if Permission.APPROVE_ORDERS in p}
    assert holders_of_writing == {"super_admin", "programmer", "shift_lead"}
    assert holders_of_approval == {"super_admin", "programmer", "shift_lead"}

    # Nobody below the top tier picked either up by accident. A foreman decides
    # what his shift builds today, not what the plant is contracted to build.
    # «Керівник зміни» was on this list until 07.10.2026; «Х-1» gave him the
    # director's order rights (the owner's word, reversing «У-1» of 02.10).
    for role in ("worker", "senior", "sub_admin", "hr"):
        assert Permission.MANAGE_ORDERS not in ROLE_PERMISSIONS[role]
        assert Permission.APPROVE_ORDERS not in ROLE_PERMISSIONS[role]


def test_permissions_for_reads_the_personal_overlay(make_worker_obj):
    """The D1 formula: bundle ∪ granted − revoked, and nothing else.

    The old is_elite flag is the first branch — a foreman with the panel in
    `granted_permissions` holds it exactly as the elite toggle used to give
    it. The second is the other direction, which is_elite never had: a right
    the bundle grants, personally taken away.
    """
    foreman = make_worker_obj(system_role="sub_admin")
    assert Permission.ACCESS_CONTROL_PANEL not in permissions_for(foreman)

    foreman.granted_permissions = [Permission.ACCESS_CONTROL_PANEL.value]
    assert Permission.ACCESS_CONTROL_PANEL in permissions_for(foreman)

    foreman.granted_permissions = []
    assert Permission.SUBMIT_REPORTS in permissions_for(foreman)
    foreman.revoked_permissions = [Permission.SUBMIT_REPORTS.value]
    assert Permission.SUBMIT_REPORTS not in permissions_for(foreman)


def test_every_role_has_a_place_in_the_list():
    """
    A role nobody ordered sinks to the bottom of «Системні ролі» without a
    word. The panel is read as the hierarchy, so a new role gets its place
    deliberately or not at all.
    """
    missing = [role for role in ROLE_PERMISSIONS if role_display_order(role) == UNORDERED_ROLE]
    assert not missing, f"ролі без порядку відображення: {missing}"


def test_the_list_is_ordered_by_its_own_column_and_not_by_rank():
    """
    «Какого хуя Директор ниже керивника» — the owner, batch 10.

    Two bundles shared rank 6, so no sort by rank could ever separate them and
    the order fell out of however ROLE_PERMISSIONS happened to be written. That
    is what display order exists to say out loud. The tie itself is settled —
    e5b2c8a41f36 retired one of the two as a duplicate name for the same
    fourteen rights, and «Ж-1b» gave the surviving code that name — but the
    column stays: rank is a coarse ladder for «who may edit whom», and the
    plant can put two bundles on one step any morning.

    The column then paid for itself a second time. «Керівник зміни» went in at
    35, between «Програміст» (30) and «Бригадир» (40), and not one other place
    moved — which is also why the head of the list is asserted below rather
    than assumed: 10 is still free and is the one number a new bundle may not
    take, because it sits above «Директор».
    """
    orders = [role_display_order(code) for code in ROLE_PERMISSIONS]
    assert len(set(orders)) == len(orders), "два набори прав на одному місці"
    by_place = sorted(ROLE_PERMISSIONS, key=role_display_order)
    assert by_place[0] == "super_admin"
    assert by_place[-1] == "worker"


def test_no_two_roles_share_a_place():
    """A tie here is the same tie the ranks already failed to break."""
    places = [role_display_order(role) for role in ROLE_PERMISSIONS]
    assert len(set(places)) == len(places)


def test_an_unordered_role_sorts_below_every_named_one():
    assert max(role_display_order(role) for role in ROLE_PERMISSIONS) < UNORDERED_ROLE


def test_management_roles_are_all_known():
    """MANAGEMENT_ROLES turns off login without Telegram -- there must be no typo in it."""
    for role in MANAGEMENT_ROLES:
        assert role in ROLE_PERMISSIONS, f"{role} згаданий як керівний, але прав не має"


def test_password_2fa_roles_is_exactly_management_plus_senior():
    """
    PASSWORD_2FA_ROLES gates the password login, the Telegram requirement and
    the off-LAN exemption. It must stay a strict superset of MANAGEMENT_ROLES:
    dropping a management role here would let that role sign in without the
    second factor's mandatory-Telegram check.
    """
    assert set(PASSWORD_2FA_ROLES) == set(MANAGEMENT_ROLES) | {"senior"}
    for role in PASSWORD_2FA_ROLES:
        assert role in ROLE_PERMISSIONS, f"{role} входить без QR, але прав не має"


# The rights a senior holds that a line worker does not. Three, and each was
# granted for a stated reason:
#
# - PRINT_TRAINEE_LABELS, on the owner's instruction in batch 11: a trainee
#   turns up for a trial day and is handed to the senior solderer, who has to
#   put a number on what they build.
# - SUBMIT_REPORTS, 28.08.2026. «Старший зварник» is a foreman of one trade,
#   and /foreman-dashboard is behind this right — without it the bundle was a
#   login and nothing else, and a clean «Старший» was bounced off the only
#   screen the promotion existed for.
# - PRINT_FOR_OTHERS, 11.09.2026 (owner item N4). The foreman panel's print
#   picker lists the senior's own trade, and every print from it was refused
#   because the route asked for VIEW_ALL_LOGS. The right was split off that
#   read right rather than the read right handed over, so it reaches his
#   roster and nothing more.
#
# ASSIGN_TRADE_POSTS was the fourth from 24.09.2026 («Р-15») until 07.10.2026,
# when the owner said a senior marks and prints for his trade and changes no
# post («Х-7»). The right stays with rank 5 and up and as a personal tick.
#
# «КЯ-4» (25.10.2026), the owner: whoever is «груп лидер, управляющий и выше»
# may put the production book right. CORRECT_PRODUCTION is that, and the door
# and the section it is drawn in come with it — ACCESS_CONTROL_PANEL and
# VIEW_PRODUCTION, narrowed by the bundle to «Виробництво» alone. Never
# MANAGE_PRODUCTION: the tables and the current article stay the foreman's.
SENIOR_EXTRAS = {
    Permission.PRINT_TRAINEE_LABELS,
    Permission.SUBMIT_REPORTS,
    Permission.PRINT_FOR_OTHERS,
    Permission.ACCESS_CONTROL_PANEL,
    Permission.VIEW_PRODUCTION,
    Permission.CORRECT_PRODUCTION,
}


def test_senior_rights_are_a_workers_plus_the_named_extras():
    """
    The senior role carries the password login and nothing else that management
    has. The moment its permission list drifts further from the worker's than
    the lines above admit, it has silently become a fourth management tier
    nobody designed — so the difference is spelled out rather than allowed.

    The set went from two to three on 11.09.2026 with printing for others,
    to four on 24.09.2026 with assigning his own trade's posts, and back to
    three on 07.10.2026 when that right left the senior («Х-7»), and to six on
    25.10.2026 with the corrections of «Виробництво» («КЯ-4»). No extra is
    management: without LEAD_EVERYONE each stops at the senior's own roster,
    and the panel opens him one section.
    """
    extra = set(ROLE_PERMISSIONS["senior"]) - set(ROLE_PERMISSIONS["worker"])
    assert extra == SENIOR_EXTRAS
    assert Permission.MANAGE_PRODUCTION not in ROLE_PERMISSIONS["senior"]
    # And nothing was taken away: a senior is still a worker first.
    assert set(ROLE_PERMISSIONS["worker"]) <= set(ROLE_PERMISSIONS["senior"])


def test_senior_stays_out_of_management_roles():
    """
    Everything keyed on MANAGEMENT_ROLES must keep treating a senior as a line
    worker: the «авто-явка» default row, elite eligibility, the status board and
    management broadcasts.
    """
    assert "senior" not in MANAGEMENT_ROLES


def test_admin_code_header_is_gone_from_the_codebase():
    """
    `curl -H 'admin-code: 001'` granted full super_admin rights: the numbers are
    handed out sequentially, so guessing one took a single request.

    The test looks at the parse tree, not at the text: a mention in a comment or a
    docstring explains the history and harms nobody, whereas the string
    "admin-code" in an expression (in Header(alias=...), say) means something is
    reading that header again.
    """
    import ast
    import pathlib

    root = pathlib.Path(__file__).resolve().parent.parent
    offenders = []

    # observability.py mentions the header in the list of what is STRIPPED from
    # Sentry events. That is the opposite of a vulnerability, and the mention must
    # stay: if someone ever sends such a header again, at least it will not travel
    # to an external service.
    allowed = {root / "core" / "observability.py"}

    sources = [
        p
        for p in list((root / "api").rglob("*.py")) + list((root / "core").rglob("*.py"))
        if p not in allowed
    ]

    for path in sources:
        tree = ast.parse(path.read_text(encoding="utf-8"))

        # Docstrings are documented history, not live code.
        docstrings = {
            id(node.body[0].value)
            for node in ast.walk(tree)
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and node.body
            and isinstance(node.body[0], ast.Expr)
            and isinstance(node.body[0].value, ast.Constant)
            and isinstance(node.body[0].value.value, str)
        }

        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and "admin-code" in node.value.lower()
                and id(node) not in docstrings
            ):
                offenders.append(f"{path.relative_to(root)}:{node.lineno}")

        # Separately: a route parameter carrying that name.
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                names = [a.arg for a in node.args.args + node.args.kwonlyargs]
                if "admin_code" in names:
                    offenders.append(f"{path.relative_to(root)}:{node.lineno} ({node.name})")

    assert not offenders, f"admin-code повернувся в код: {offenders}"


# «Ч-2» / «Ч-3»: the «Права» tab draws every right under a heading and says
# what else it needs. The structure below is the server's, and these tests
# keep it complete and acyclic as the enum grows.


def test_every_permission_sits_in_exactly_one_group():
    from core.permissions import PERMISSION_GROUPS

    placed = [p for group in PERMISSION_GROUPS for p in group.members]

    assert len(placed) == len(set(placed)), "право в двох групах одразу"
    assert set(placed) == set(Permission), "право без групи не з'явиться на вкладці"


def test_the_groups_are_the_five_the_design_names_in_order():
    from core.permissions import PERMISSION_GROUPS

    assert [g.label_uk for g in PERMISSION_GROUPS] == [
        "Явка і кабінет",
        "Панель бригадира",
        "Панель керування",
        "Дії над людьми",
        "Лише програміст",
    ]
    by_code = {g.code: g for g in PERMISSION_GROUPS}
    assert by_code["control_panel"].members[0] is Permission.ACCESS_CONTROL_PANEL
    assert by_code["attendance"].flags == ("can_mark_self",)
    # The programmer's pair, and the dormant key «Ш-3» parked beside
    # DELETE_ACTION_LOGS: still seeded in the top-tier bundles, opening nothing.
    assert set(by_code["programmer"].members) == set(PROGRAMMER_ONLY_PERMISSIONS) | {
        Permission.DELETE_WORKERS
    }
    assert {Permission.VIEW_AS_OTHER, Permission.ERASE_LABELS} <= set(by_code["people"].members)
    assert all(g.opens_uk for g in PERMISSION_GROUPS), "заголовок групи каже, що вона відкриває"


def test_every_flag_a_group_draws_has_its_words():
    from core.permissions import CARD_FLAGS, PERMISSION_GROUPS

    flags = [f for group in PERMISSION_GROUPS for f in group.flags]
    assert sorted(flags) == sorted(CARD_FLAGS)
    assert "HR-менеджер і бухгалтер себе не відмічають" in CARD_FLAGS["can_mark_self"][1]


def test_every_requirement_names_a_right_that_exists_and_never_loops():
    from core.permissions import PERMISSION_REQUIRES, PERMISSION_REQUIRES_FOR

    for permission, needs in PERMISSION_REQUIRES.items():
        assert isinstance(permission, Permission)
        assert all(isinstance(n, Permission) for n in needs)
        assert permission not in needs

    def reaches(start: Permission, target: Permission, seen: frozenset = frozenset()) -> bool:
        for nxt in PERMISSION_REQUIRES.get(start, ()):
            if nxt is target or (nxt not in seen and reaches(nxt, target, seen | {nxt})):
                return True
        return False

    assert not [p for p in PERMISSION_REQUIRES if reaches(p, p)], "кільце вимог"
    for permission, needed in PERMISSION_REQUIRES_FOR:
        assert needed in PERMISSION_REQUIRES[permission], "часткова вимога — теж вимога"


def test_every_hard_requirement_is_also_a_hint():
    """«БХ-2c»: every guard has its hint, so the «Права» tab says why a right
    held without its pair does nothing (`missingHint`)."""
    from core.permissions import HARD_REQUIRES, PERMISSION_REQUIRES

    assert HARD_REQUIRES, "the one enforced pair is gone"
    for permission, needs in HARD_REQUIRES.items():
        for needed in needs:
            assert needed in PERMISSION_REQUIRES.get(permission, ()), (permission, needed)


def test_no_shipped_bundle_holds_a_right_without_its_hard_requirement():
    """The seed and the code floor: a bundle that broke the pair would lose
    the right on every route the day it shipped, without a word."""
    from core.permissions import HARD_REQUIRES

    for code, role in BUILTIN_ROLES.items():
        held = set(role.permissions)
        for permission, needs in HARD_REQUIRES.items():
            if permission in held:
                assert set(needs) <= held, (code, permission)


def test_a_right_without_its_hard_requirement_does_not_act(make_worker_obj):
    """`permissions_for` drops it; nothing stored is rewritten, so giving the
    requirement back brings the right back."""
    clerk = make_worker_obj(system_role="hr")
    assert {Permission.EXPORT_SALARY, Permission.MANAGE_PAY_RATES} <= set(permissions_for(clerk))

    clerk.revoked_permissions = [Permission.EXPORT_SALARY.value]
    held = permissions_for(clerk)
    assert Permission.EXPORT_SALARY not in held
    assert Permission.MANAGE_PAY_RATES not in held
    # Everything else the bundle holds still acts.
    assert Permission.MANAGE_POSTS in held

    clerk.revoked_permissions = []
    assert {Permission.EXPORT_SALARY, Permission.MANAGE_PAY_RATES} <= set(permissions_for(clerk))


def test_the_hard_drop_repeats_to_a_fixed_point_and_keeps_the_order(monkeypatch):
    from core import role_registry
    from core.role_registry import hard_requires_dropped

    held = [
        Permission.VIEW_ALL_LOGS,
        Permission.MANAGE_PAY_RATES,
        Permission.ACCESS_CONTROL_PANEL,
    ]
    assert hard_requires_dropped(held) == [
        Permission.VIEW_ALL_LOGS,
        Permission.ACCESS_CONTROL_PANEL,
    ]
    assert hard_requires_dropped([*held, Permission.EXPORT_SALARY]) == [
        *held,
        Permission.EXPORT_SALARY,
    ]
    # A chain: a right that needs a dropped right drops too.
    chain = {
        Permission.MANAGE_PAY_RATES: (Permission.EXPORT_SALARY,),
        Permission.VIEW_ALL_LOGS: (Permission.MANAGE_PAY_RATES,),
    }
    monkeypatch.setattr(role_registry, "HARD_REQUIRES", chain)
    assert hard_requires_dropped(held) == [Permission.ACCESS_CONTROL_PANEL]


def test_every_panel_section_right_requires_the_door():
    from core.permissions import PANEL_SECTION_RIGHTS, PERMISSION_GROUPS, PERMISSION_REQUIRES

    panel = next(g for g in PERMISSION_GROUPS if g.code == "control_panel")
    for permission in PANEL_SECTION_RIGHTS:
        assert permission in panel.members
        assert Permission.ACCESS_CONTROL_PANEL in PERMISSION_REQUIRES[permission], permission
    assert Permission.ACCESS_CONTROL_PANEL not in PERMISSION_REQUIRES
    # The journal's card tab needs «Люди»: the one partial requirement.
    assert Permission.VIEW_ALL_LOGS in PERMISSION_REQUIRES[Permission.VIEW_ACTION_LOGS]


def test_the_catalog_ships_every_right_once_in_group_order():
    from services.admin_rights import permission_catalog

    catalog = permission_catalog()
    rows = catalog["all_permissions"]

    assert sorted(r["code"] for r in rows) == sorted(p.value for p in Permission)
    assert [r["order"] for r in rows] == list(range(len(rows)))
    groups = [g["code"] for g in catalog["permission_groups"]]
    assert [groups.index(r["group"]) for r in rows] == sorted(
        groups.index(r["group"]) for r in rows
    )
    by_code = {r["code"]: r for r in rows}
    assert by_code["view_as_other"]["min_rank"] == SUPERVISOR_RANK
    assert by_code["erase_labels"]["min_rank"] == SUPERVISOR_RANK
    assert by_code["delete_action_logs"]["programmer_only"] is True
    assert by_code["print_for_others"]["condition_uk"]
    assert by_code["assign_trade_posts"]["condition_uk"]
    # «Ш-5»: «Зберігання даних» opens by rank, whatever this right says.
    assert by_code["manage_system"]["condition_uk"] == (
        "Вікна зберігання даних - з рівня керівника зміни."
    )
    assert by_code["view_warehouse"]["requires"] == ["access_control_panel"]
    assert by_code["view_action_logs"]["requires_partial"] == {
        "view_all_logs": "вкладки «Журнал» у картці людини"
    }
