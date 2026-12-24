"""Named permission bundles («набори прав»), as data — with the code as the floor.

A role used to be a key in a dictionary in this repository. Adding one meant a
deploy, and the plant could not describe a job the seven hardcoded roles did
not already describe. Since batch 10 a role is a row in `roles` plus its rights
in `role_permissions`, both editable from the control panel.

That trade is the dangerous half of the batch: rights that are data are rights
that can be switched off with a click, including the click that locks the last
«Директор» out of the plant. Three things hold the floor up:

1.  **`BUILTIN_ROLES` below is a complete, working access map.** It is what
    ships in the image, what the migration seeds the table from, and what every
    lookup falls back to when `roles` is empty or unreadable. A wiped table is a
    factory that still runs on this morning's rules — not a factory nobody can
    log into.
2.  **`super_admin` is `is_builtin` and cannot be edited or deleted** (enforced
    in `services/role_service.py`). It is the break-glass account.
3.  The cache **never empties itself on a failed read**: `refresh_roles` keeps
    the last good snapshot when the query raises, because a database hiccup at
    03:00 must not silently demote everyone to the fallback map.

`permissions_for()` stays synchronous, so this cache is a module-level dict
rather than a lookup: six call sites (`RequirePermission`, `/session`, the
websocket subscribe check, `printer_service`, `stats_service`, `foreman.py`)
read permissions from places that have no database session to hand.

**One backend replica.** The cache is per-process: the API refreshes it after
every write and on a 60 s timer, and `auth_bot.py` — a separate process —
catches up through `ensure_roles_fresh`. A second API replica would need a
version key in Redis to invalidate the other process; today there is one.
"""

import time
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.logger import logger
from core.permissions import HARD_REQUIRES, Permission, ordered_permissions


class RoleRecord:
    """One bundle: its identity, where it sits on the ladder, and its rights.

    Immutable by convention — the cache hands the same object to every request,
    and a request that edited it would edit everyone's access.
    """

    __slots__ = (
        "code",
        "control_panel_sections",
        "display_order",
        "is_builtin",
        "is_external",
        "is_management",
        "is_post_base",
        "label_uk",
        "long_session",
        "permissions",
        "rank",
    )

    def __init__(
        self,
        code: str,
        label_uk: str,
        rank: int,
        display_order: int,
        permissions: Iterable[Permission],
        is_builtin: bool = True,
        is_management: bool = False,
        long_session: bool = False,
        is_post_base: bool = False,
        control_panel_sections: Iterable[str] | None = None,
        is_external: bool = False,
    ) -> None:
        self.code = code
        self.label_uk = label_uk
        self.rank = rank
        self.display_order = display_order
        self.is_builtin = is_builtin
        self.is_management = is_management
        self.long_session = long_session
        self.is_post_base = is_post_base
        # Worn by somebody who is not staff («У-1», 02.10.2026): the order
        # partner from Dnipro. Never on a builtin (a CHECK says so).
        self.is_external = is_external
        # None = every section the rights allow; a tuple narrows that («Р-16»).
        self.control_panel_sections = (
            None if control_panel_sections is None else tuple(control_panel_sections)
        )
        self.permissions = ordered_permissions(permissions)


# The rank ladder. Below the top tier you may only edit someone STRICTLY below
# you; at the top tier the comparison flips to «not higher than mine», so two
# holders of full authority can still edit each other. That carve-out was
# written for the «Директор»/«Керівник» tie of the original seven bundles and
# has now outlived it twice: e5b2c8a41f36 retired «Директор» as a second name
# for the same fourteen rights, and «Ж-1b» (05.09.2026) handed that name to the
# bundle that survived. The tie it settles today is «Директор»/«Програміст» —
# the person paying for the plant taking the maintenance bundle back off
# whoever holds it, which is the one direction a rank rule must never block.
#
# Narrowed on 07.10.2026 («Х-3», the owner: «самая главная роль это программист, после программиста идет директор»): the tie no longer runs both
# ways. A wearer of «Програміст» is managed only by another programmer, and the
# bundle is handed out only by one (`admin_authority.can_manage` and
# `role_grant_refusal`); director over director stays as it was.
# Ranks are comparative-only and never persisted in a token, so renumbering is
# safe.
FULL_AUTHORITY_RANK = 6

# From here up a role settles the day across the whole plant: it hears about a
# shift submitted, recalled or disputed, and it may edit any brigade's shift
# rather than only its own. Derived from the ladder rather than from a
# permission because no right marks the difference — a foreman held a right
# «Керівник зміни» did not (DELETE_WORKERS, until «Х-1») and still must not be
# told about every brigade's paperwork.
#
# Moved 4 → 5 on 27.08.2026, when «HR-Менеджер» rose to rank 4 so she could
# edit a foreman's card. Left at 4 that raise would also have made her a
# supervisor of shifts, silently, in five places nobody was changing: editing
# any brigade's shift after it closed (`assert_can_edit_shift`), recalling
# another foreman's shift, disputing a report on a day she never had a shift,
# and two Telegram audiences — the recall-after-export alert and the unlocked
# day. None of that is HR's work; correcting a person's attendance is, and that
# runs on OVERRIDE_ATTENDANCE, which she already holds.
#
# So the two things are different axes, and the number is where they part:
# authority over PEOPLE is the rank ladder, authority over SHIFTS starts here.
#
# The step itself stood empty from that move until «Ж-1b» (05.09.2026), and it
# does not any more: «Керівник зміни» below stands exactly on it. That is the
# job the number was written for — the person who settles the day across every
# brigade. The bundle joined all five behaviours by being created at rank 5,
# with no edit here and none in the five call sites, which is the whole reason
# this line is a threshold and not a list of codes.
#
# Since 07.10.2026 («Х-1» / «Х-2», the owner: «у управляющего смены должны быть абсолютно такие же права, как и у директора») the number is also the floor of
# the director's own doors: rank 5 and up holds every right but
# `PROGRAMMER_ONLY_PERMISSIONS`, and the doors that used to open at rank 6 open
# here, always over a person strictly below the actor.
SUPERVISOR_RANK = 5

# The two rights no rank-5 or rank-6 bundle holds except «Програміст»: erasing
# the journal (maintenance, not management — the journal is the record of what
# management did) and handing out the order partner's post («У-1», the owner's
# «посада, яку може призначати лише програміст»). The rule «rank 5 and up hold
# every right but these» is tested over the whole enum (`test_permissions.py`),
# so a right seeded to the director and forgotten on the shift lead fails CI.
#
# The merge of two cards of one person stood here from «ДЛ-1b» (25.11.2026)
# until «ДЛ-2» (06.12.2026, P-184 «В-126»): the owner built it for HR and the
# keepers, so it is a right like any other now, held by the director, the
# shift lead, HR and the four management posts. What keeps it safe is the
# ladder (the actor above BOTH cards) and the own-card refusal in
# `services/worker_merge.own_card_refusal`, not this list.
#
# «ЗК-1» (P-180 D4, 06.12.2026) adds the bug reports: the owner's «bugs by the
# programmer, each sees only their part», and the plan refused MANAGE_SYSTEM
# for them because the shift lead holds that one.
PROGRAMMER_ONLY_PERMISSIONS: tuple[Permission, ...] = (
    Permission.DELETE_ACTION_LOGS,
    Permission.ASSIGN_EXTERNAL_POSTS,
    Permission.ANSWER_BUG_REPORTS,
)

# The one right the two owners hold and the shift lead does not («И-5b»,
# decision 8, 23.10.2026): the registry «Доступи» is the map of the plant's
# keys — which mailbox, cabinet or key exists and who holds it — and the shift
# lead's MANAGE_SYSTEM was ruled not to be the door to it. The rank-5 rule in
# `test_permissions.py` reads «every right but PROGRAMMER_ONLY_PERMISSIONS and
# these» for «Керівник зміни»; «Директор» and «Програміст» hold it.
#
# «ЗК-1» (P-180 D4) adds the workers' «Звернення» of the topic «Інше»: the
# owner's answer of 05.12.2026 named «директор і HR» as their readers, so the
# shift lead's equal-rights rule stops here too; «HR-Менеджер» holds it below.
#
# «ПМ-1a» S3 (10.12.2026) adds the assistant's money settings: the shift lead
# could raise his own daily limit, the plant's budget and the model through
# MANAGE_SYSTEM; the director and the programmer hold MANAGE_ASSISTANT alone.
OWNERS_ONLY_PERMISSIONS: tuple[Permission, ...] = (
    Permission.MANAGE_ACCESSES,
    Permission.ANSWER_STAFF_REQUESTS,
    Permission.MANAGE_ASSISTANT,
)

# The rights only a bundle flagged `roles.is_external` may hold («ЗВ-4», P-127):
# the partner's read of the floor is shaped for a reader outside the plant, and
# the plant reads its own parts. So no builtin holds it -- «Програміст» and
# «Директор» included, the one written exception to «they hold every right»
# (`test_permissions.py`) -- and it is enforced three ways: the services refuse
# to save it on any other bundle or as a person's deviation
# (`EXTERNAL_ONLY_REFUSAL`); the registry drops it from a non-external bundle's
# rows when it loads them and `security.permissions_for` drops it from a
# non-external person's `granted_permissions`, so a row written past the
# service opens nothing; and `GET /floor/live` asks `is_external_role` beside
# the right. A cross-table CHECK cannot say it (the flag is on `roles`, the
# right on `role_permissions` / `workers.granted_permissions`).
EXTERNAL_ONLY_PERMISSIONS: tuple[Permission, ...] = (Permission.VIEW_FLOOR,)

# The rights given with the key to the posts with rights and never by whoever
# merely holds them («Ж-16b», 24.12.2026). `edit_any_photo` reaches the card of
# everybody on the plant, so «grant what you hold» would let the HR officer
# hand it on, and «every right» would put it on the bundles that outrank a
# person anyway. So no bundle of rank 5 and up holds it, the third written
# exception to «they hold every right» (`test_permissions.py`), and
# `admin_authority.grantable_rights` adds it for a holder of
# `assign_office_posts` and takes it out for everybody else.
OFFICE_KEY_PERMISSIONS: tuple[Permission, ...] = (Permission.EDIT_ANY_PHOTO,)

EXTERNAL_ONLY_REFUSAL = (
    "Право «Бачить цех наживо» ставиться лише на посаду зовнішнього партнера - "
    "завод бачить цех у своїх розділах"
)


def external_only_dropped(permissions: Iterable[Permission], is_external: bool) -> list[Permission]:
    """The rights as held: an external-only right counts on an external holder only."""
    if is_external:
        return list(permissions)
    return [p for p in permissions if p not in EXTERNAL_ONLY_PERMISSIONS]


def hard_requires_dropped(permissions: Iterable[Permission]) -> list[Permission]:
    """The rights as held: a right whose hard requirement is missing does not act.

    «БХ-2c» (`permissions.HARD_REQUIRES`): repeated until nothing changes, so a
    right that needs a dropped right drops too. Pure and order-keeping; the
    bundles and the person's two arrays are never touched, which is why giving
    the requirement back brings the right back with no other write.
    """
    held = list(permissions)
    while True:
        present = set(held)
        kept = [p for p in held if all(r in present for r in HARD_REQUIRES.get(p, ()))]
        if len(kept) == len(held):
            return kept
        held = kept


# From here up a person runs at least a brigade; «Старший» (rank 1) and
# «Працівник» (rank 0) sit below it. The owner, 12.09.2026: a senior solderer
# or a senior welder must not be able to switch off an announcement from
# management, while a foreman, «Керівник зміни», «Груп лідер», the director and
# the programmer may. No right marks that line — a senior holds SUBMIT_REPORTS
# exactly as a foreman does, which is why he is in the announcement's audience
# at all — so the ladder answers it, the way SUPERVISOR_RANK answers for
# shifts. Read by `core/notification_kinds.py` and by nothing else so far.
#
# One thing the number cannot know, stated where it is read: a post's own
# bundle carries the rank the director gave that post. «Груп лідер»'s base
# stands at 4 since L-2c («c7e3a1d9b620»), so its wearer declines the broadcast
# by rank the way a foreman does. The pre-D1 senior on «Бригадир» outright is
# gone — the census of 14.09.2026 found none — and the repair for one found
# anywhere else is «Повернути права посади», not a migration.
FOREMAN_RANK = 3

# Every post carries its own auto-managed bundle («базові права посади»),
# created by the D1 migration and by create_specialization, and named after
# the dictionary row it belongs to: `post_{spec.id}`. The id and not the code,
# because a post's code is free Ukrainian text the director may rename, and a
# bundle code is a stable key stored in workers.system_role.
#
# The prefix is a naming convention, not the truth — `roles.is_post_base` is
# the flag everything filters on. It exists so a bundle created by hand in
# «Системні ролі» can never collide with the next post's clone.
POST_ROLE_PREFIX = "post_"


def post_role_code(spec_id: int) -> str:
    """The code of the bundle that belongs to the post with this id."""
    return f"{POST_ROLE_PREFIX}{spec_id}"


# A role nobody ordered sorts to the BOTTOM. Defaulting to 0 would park an
# unknown role above «Директор», which is the one place it must not be.
UNORDERED_ROLE = 999

# display_order ascending, in tens, so a new bundle slots between two without
# renumbering. Since «Ж-1b» (05.09.2026) the owner reads this list top to bottom
# as the plant's org chart, so the order is explicit rather than inferred from
# `rank` — which does not distinguish the bundles finely enough to sort them
# and was never meant to. «Директор» opens at 20 rather than 10: 10 is where
# the retired bundle of that name used to sit and it stays free. The spacing
# then paid for itself — «Керівник зміни» went in at 35, between «Програміст»
# (30) and «Бригадир» (40), and not one other number moved.
BUILTIN_ROLES: dict[str, RoleRecord] = {
    # «Керівник» until «Ж-1b» (owner, 05.09.2026: «нету бригадиров, нет директора»
    # — the list of bundles was not the plant's org chart and had to become it).
    # The label moved and nothing else did: the code is what sits in
    # `workers.system_role` and in every token, and the break-glass protection
    # in `services/role_service.py` keys on the code, not on the name.
    #
    # The post «Директор» in «Довідник посад» is a different thing wearing the
    # same word — an ordinary dictionary row with its own `post_{id}` clone,
    # deletable and editable. This row is the protected original, and it is
    # deliberately still worn by one person: protection on a bundle nobody
    # wears guards nothing.
    "super_admin": RoleRecord(
        code="super_admin",
        label_uk="Директор",
        rank=FULL_AUTHORITY_RANK,
        display_order=20,
        is_management=True,
        long_session=True,
        permissions=[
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
            # 25.10.2026, «КЯ-4»: corrections of the production book.
            Permission.CORRECT_PRODUCTION,
            # 29.10.2026, «Х-9»: a mark rewritten after the day went to Drive.
            Permission.CORRECT_EXPORTED_DAY,
            # 12.09.2026, «К-N15b». The owner's words:
            # «только у программиста и у директора».
            # Read-only, so nothing opened this way can be written under the
            # other person's name — and the director is the one who gets told
            # «у мене цього не видно». It is also the only way he can switch
            # the mode off at all: a right nobody holds cannot be unticked.
            Permission.VIEW_AS_OTHER,
            # 19.09.2026, «П-8»: the hard half of the label bin. A foreman
            # throws a label away and takes it back — that pair is
            # MANAGE_PRODUCTION. Deleting the row for good is not, and
            # `TOP_TIER_ONLY_PERMISSIONS` admits no bundle below rank 5
            # (rank 6 until «Х-1», 07.10.2026).
            Permission.ERASE_LABELS,
            # 24.09.2026, «Р-15» and «Р-16». Both by the same rule: rank 5 and
            # above hold every right this batch adds, on the morning it is
            # added, so no screen appears for a foreman before it appears for
            # the people who answer for him. Neither one opens anything new
            # here -- REGISTER_WORKERS already assigns any post, and
            # MANAGE_SYSTEM already opened «Принтери» -- they keep the two
            # bundles whole now that a narrower holder exists for each.
            Permission.ASSIGN_TRADE_POSTS,
            Permission.MANAGE_PRINTERS,
            # «Журнал» left MANAGE_SYSTEM the same morning, for a right of its
            # own rather than VIEW_ALL_LOGS (audit 26.08.2026, L-1).
            Permission.VIEW_ACTION_LOGS,
            # 27.09.2026, «С»: the device page and the two acts on a PC
            # (the owner's «только у элиты» then; «Керівник зміни» joined on
            # 07.10.2026, «Х-1»).
            Permission.MANAGE_DEVICES,
            # 07.10.2026, «Х-6»: the attendance and print rosters stop reading
            # VIEW_ALL_LOGS. Rank 5 and up hold both, by the rule above.
            Permission.LEAD_EVERYONE,
            Permission.LEAD_OUTSIDE_TRADES,
            # 23.10.2026, «И-5b»: the registry «Доступи» and the offboarding
            # checklist — the director's and the programmer's, not the shift
            # lead's (`OWNERS_ONLY_PERMISSIONS`).
            Permission.MANAGE_ACCESSES,
            # 13.11.2026, «БХ-1»: the posts of «Інше», rank 5 and up.
            Permission.ASSIGN_OFFICE_POSTS,
            # 06.12.2026, «ДЛ-2»: the merge of duplicate cards left the
            # programmer's list — the owner named HR, the group leader, the
            # shift supervisor, the director and above.
            Permission.MERGE_WORKERS,
            # «ЗК-1»: the workers' «Звернення» of the topic «Інше» — the
            # owner's «директор і HR» (`OWNERS_ONLY_PERMISSIONS`).
            Permission.ANSWER_STAFF_REQUESTS,
            # «ПМ-1a»: the panel's assistant, from «Груп лідер» up.
            Permission.USE_ASSISTANT,
            # «ПМ-1a» S3: its money settings -- the two owners'
            # (`OWNERS_ONLY_PERMISSIONS`).
            Permission.MANAGE_ASSISTANT,
            # «БХ-2a»: the rates and the rules of «Оплати», split off
            # EXPORT_SALARY -- every holder of that kept both but «Бухгалтер».
            Permission.MANAGE_PAY_RATES,
            # «Ж-14»: the journal of acts with people, seeded to every holder
            # of VIEW_ACTION_LOGS.
            Permission.VIEW_PEOPLE_LOGS,
        ],
    ),
    # Whoever keeps this system running, as opposed to whoever runs the plant.
    #
    # At FULL_AUTHORITY_RANK rather than above it. Until 07.10.2026 that was so
    # the director could take this bundle back from whoever held it; since «Х-3»
    # (the owner: «самая главная роль это программист») the tie is one-way —
    # a programmer manages a director, a director never a programmer, and the
    # bundle is handed out by a programmer only. Kept at 6 rather than raised to
    # 7 because every «rank ≥ 6» reader would otherwise need a second look.
    #
    # It holds every right «Директор» holds plus DELETE_ACTION_LOGS and, since
    # 02.10.2026, ASSIGN_EXTERNAL_POSTS (below). The first was the reason the
    # bundle exists at all: erasing a line of the
    # journal was maintenance, not management, and management should not be
    # able to edit the record of what management did. Since «Р-9» (the owner,
    # 20.09.2026) nothing may erase a line, so the right opens no route — it
    # stays as the marker of that difference, and the ladder below is what the
    # bundle is now for in practice.
    "programmer": RoleRecord(
        code="programmer",
        label_uk="Програміст",
        rank=FULL_AUTHORITY_RANK,
        display_order=30,
        is_management=True,
        long_session=True,
        permissions=[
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
            Permission.DELETE_ACTION_LOGS,
            Permission.PRINT_FOR_OTHERS,
            Permission.VIEW_PRODUCTION,
            Permission.MANAGE_PRODUCTION,
            # 25.10.2026, «КЯ-4»: corrections of the production book.
            Permission.CORRECT_PRODUCTION,
            # 29.10.2026, «Х-9»: a mark rewritten after the day went to Drive.
            Permission.CORRECT_EXPORTED_DAY,
            # 11.09.2026, f1b3c5e7a802 («К-N15»); «Директор» joined it on
            # 12.09.2026 («К-N15b», the owner's question 7). It is NOT the
            # DELETE_ACTION_LOGS case: erasing a journal line was a right the
            # journal's own subject may not hold, while wearing a screen
            # read-only writes nothing. So DELETE_ACTION_LOGS above stays a
            # member that makes this bundle more than «Директор», even now that
            # it opens nothing; ASSIGN_EXTERNAL_POSTS at the end is the other.
            Permission.VIEW_AS_OTHER,
            # 19.09.2026, «П-8», on the same tier as «Директор» above and for
            # the same reason: the act leaves no way back from any screen.
            Permission.ERASE_LABELS,
            # 24.09.2026, «Р-15» and «Р-16». Both by the same rule: rank 5 and
            # above hold every right this batch adds, on the morning it is
            # added, so no screen appears for a foreman before it appears for
            # the people who answer for him. Neither one opens anything new
            # here -- REGISTER_WORKERS already assigns any post, and
            # MANAGE_SYSTEM already opened «Принтери» -- they keep the two
            # bundles whole now that a narrower holder exists for each.
            Permission.ASSIGN_TRADE_POSTS,
            Permission.MANAGE_PRINTERS,
            # «Журнал» left MANAGE_SYSTEM the same morning, for a right of its
            # own rather than VIEW_ALL_LOGS (audit 26.08.2026, L-1).
            Permission.VIEW_ACTION_LOGS,
            # 27.09.2026, «С»: the device page and the two acts on a PC
            # (the top tier then; rank 5 too since «Х-1», 07.10.2026).
            Permission.MANAGE_DEVICES,
            # 02.10.2026, «У-1»: the order partner's post. This bundle only --
            # the owner's «посада, яку може призначати лише програміст».
            Permission.ASSIGN_EXTERNAL_POSTS,
            # 07.10.2026, «Х-6»: the roster rights, rank 5 and up.
            Permission.LEAD_EVERYONE,
            Permission.LEAD_OUTSIDE_TRADES,
            # 23.10.2026, «И-5b»: the registry «Доступи» and the checklist.
            Permission.MANAGE_ACCESSES,
            # 13.11.2026, «БХ-1»: the posts of «Інше», rank 5 and up.
            Permission.ASSIGN_OFFICE_POSTS,
            # 25.11.2026, «ДЛ-1b»: the merge of duplicates — this bundle only
            # until «ДЛ-2» (06.12.2026) gave it to the keepers as well.
            Permission.MERGE_WORKERS,
            # «ЗК-1»: every right, so «Інше» too; the bug reports are this
            # bundle's alone (`PROGRAMMER_ONLY_PERMISSIONS`).
            Permission.ANSWER_STAFF_REQUESTS,
            Permission.ANSWER_BUG_REPORTS,
            # «ПМ-1a»: every right, so the assistant too.
            Permission.USE_ASSISTANT,
            Permission.MANAGE_ASSISTANT,
            # «БХ-2a»: every right, so the rules of «Оплати» too.
            Permission.MANAGE_PAY_RATES,
            # «Ж-14»: every right, so the journal of acts with people too.
            Permission.VIEW_PEOPLE_LOGS,
        ],
    ),
    # The person who settles the working day, one step under the two who own
    # the plant. New with «Ж-1b» (owner, 05.09.2026); the code is `shift_lead`
    # and not `shift_supervisor` on purpose — the latter is a POST people carry
    # in `workers.specialization`, and it is also the code of a bundle
    # e5b2c8a41f36 deleted. Bundle codes and post codes are two namespaces that
    # must stay visibly apart.
    #
    # It stands on SUPERVISOR_RANK rather than on a number of its own. That
    # threshold was written for this job in the first place: the five shift
    # behaviours (`assert_can_edit_shift`, recalling another foreman's shift,
    # the recall-after-export alert, disputing a report on a day without a
    # shift of one's own, the «табель розблоковано» audience) all read the
    # ladder, so putting the bundle here is what joins it to them, and nothing
    # had to be listed anywhere.
    #
    # The rights were «Операційний день» (owner, 05.09.2026): everything the
    # day needs and none of the director's keys. That shape ended on
    # 07.10.2026 («Х-1», the owner: «у управляющего смены должны быть абсолютно такие же права, как и у директора… элементарно управляющая смена не может скинуть пароль»): the bundle holds every right
    # «Директор» holds, one rung lower — the doors open over people strictly
    # below rank 5, so the director and the programmer stay out of his reach.
    # The ten keys he lacked are at the end of the list, seeded on the plant
    # by the `supervisor_rights` migration.
    #
    # PRINT_FOR_OTHERS joined on 11.09.2026 without anybody widening the shape:
    # it was split off VIEW_ALL_LOGS, which the bundle already held, and a
    # split renames a capability rather than handing out a new one.
    #
    # VIEW_PRODUCTION and MANAGE_PRODUCTION joined on 11.09.2026 (batch «З»),
    # and those two DO widen the shape, on purpose: they are new capabilities,
    # not a split, and the tables, the current article and the defect shelf
    # are the operational day's work if anything is. Still none of the
    # director's keys then.
    #
    # The printers and the action journal joined on 24.09.2026 («Р-16»), when
    # both were split off MANAGE_SYSTEM: rank 5 holds every right the batch
    # adds. The journal is the one read here that the bundle never had -- a
    # shift lead now sees who changed what overnight, which is the question
    # the plant asks him in the morning. It is VIEW_ACTION_LOGS, never
    # VIEW_ALL_LOGS widened: a foreman holds that one, and must not read this.
    "shift_lead": RoleRecord(
        code="shift_lead",
        label_uk="Керівник зміни",
        rank=SUPERVISOR_RANK,
        display_order=35,
        is_management=True,
        long_session=True,
        permissions=[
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
            Permission.ACCESS_CONTROL_PANEL,
            Permission.PRINT_FOR_OTHERS,
            Permission.VIEW_PRODUCTION,
            Permission.MANAGE_PRODUCTION,
            # 25.10.2026, «КЯ-4»: corrections of the production book.
            Permission.CORRECT_PRODUCTION,
            # 29.10.2026, «Х-9»: a mark rewritten after the day went to Drive.
            Permission.CORRECT_EXPORTED_DAY,
            # 24.09.2026, «Р-15» and «Р-16», the rank-5 rule above. The
            # printers one does open a screen here: «Принтери» left
            # MANAGE_SYSTEM, which this bundle did not hold then, and a shift lead
            # who runs the floor at night is who the plant asks about a
            # printer that stopped.
            Permission.ASSIGN_TRADE_POSTS,
            Permission.MANAGE_PRINTERS,
            Permission.VIEW_ACTION_LOGS,
            # 25.09.2026, «Р-16» as amended: only rank 5 and above retire a
            # post, and the requests below that rank come to this bundle to be
            # answered -- the dictionary opens on this right, so without it
            # he would hold the decision and not the screen it is made on.
            Permission.MANAGE_POSTS,
            # 07.10.2026, «Х-1»: the director's ten keys, one rung lower. The
            # rule is «rank 5 and up hold every right but
            # PROGRAMMER_ONLY_PERMISSIONS»; `test_permissions.py` holds it.
            Permission.APPROVE_ORDERS,
            Permission.ASSIGN_ROLES,
            Permission.DELETE_WORKERS,
            Permission.ERASE_LABELS,
            Permission.EXPORT_SALARY,
            Permission.MANAGE_DEVICES,
            Permission.MANAGE_ORDERS,
            Permission.MANAGE_SYSTEM,
            Permission.MANAGE_WAREHOUSE,
            Permission.VIEW_AS_OTHER,
            # 07.10.2026, «Х-6»: the roster rights.
            Permission.LEAD_EVERYONE,
            Permission.LEAD_OUTSIDE_TRADES,
            # 13.11.2026, «БХ-1»: the posts of «Інше» — the owner named
            # «керівник зміни» first among those who assign them.
            Permission.ASSIGN_OFFICE_POSTS,
            # 06.12.2026, «ДЛ-2»: the merge of duplicate cards, by the rank-5
            # rule above and by the owner's own list.
            Permission.MERGE_WORKERS,
            # «ПМ-1a»: the panel's assistant, by the rank-5 rule above.
            Permission.USE_ASSISTANT,
            # «БХ-2a»: the rates and the rules of «Оплати», by the rank-5 rule.
            Permission.MANAGE_PAY_RATES,
            # «Ж-14»: the journal of acts with people, by the rank-5 rule.
            Permission.VIEW_PEOPLE_LOGS,
        ],
    ),
    "sub_admin": RoleRecord(
        code="sub_admin",
        label_uk="Бригадир",
        rank=3,
        display_order=40,
        is_management=True,
        long_session=True,
        permissions=[
            Permission.PRINT_LABELS,
            Permission.PRINT_TRAINEE_LABELS,
            Permission.VIEW_OWN_LOGS,
            Permission.VIEW_ALL_LOGS,
            Permission.DOWNLOAD_EXCEL,
            Permission.REGISTER_WORKERS,
            Permission.DELETE_WORKERS,
            Permission.ARCHIVE_WORKERS,
            Permission.SUBMIT_REPORTS,
            Permission.VIEW_WAREHOUSE,
            # Split off VIEW_ALL_LOGS on 11.09.2026. The foreman is who the
            # refusal on the other side of it sends a senior to, so he keeps
            # printing for the whole plant exactly as before.
            Permission.PRINT_FOR_OTHERS,
            # 11.09.2026, batch «З»: the foreman stands on the floor the scans
            # describe — he sees the board, sets the current article and takes
            # a pack off the line when it fails.
            Permission.VIEW_PRODUCTION,
            Permission.MANAGE_PRODUCTION,
            # 25.10.2026, «КЯ-4»: the foreman puts the book right where the
            # scans got it wrong — the defect shelf's three acts and
            # «Зарахувати іншому».
            Permission.CORRECT_PRODUCTION,
            # 07.10.2026, «Х-6»: the roster stopped reading VIEW_ALL_LOGS, and
            # this is the right that keeps the foreman's plant-wide reach --
            # attendance and printing for everybody, management included
            # (the owner's 19.08.2026 wish was about the foremen).
            Permission.LEAD_EVERYONE,
        ],
    ),
    # The one bundle that deliberately does NOT get VIEW_WAREHOUSE. The owner's
    # instruction of 19.08.2026 is that an HR manager sees the attendance
    # calendar and nothing else — that, the Excel export, and adding people.
    # VIEW_ALL_LOGS stays, because the calendar itself is built on it.
    #
    # MANAGE_POSTS joined on 21.08.2026. She registers everybody, so she is the
    # one who finds out a post is missing — and the alternative was handing her
    # MANAGE_SYSTEM, which was the audit log and the printer registry too
    # (since 24.09.2026 each has a right of its own; she holds neither).
    #
    # OVERRIDE_ATTENDANCE joined on 22.08.2026 for the same reason it left
    # «Бригадир»: correcting the calendar IS the HR manager's work, and it was
    # never a capability she had to be given — she has been doing it all along
    # through VIEW_ALL_LOGS, which is exactly the problem the split solves.
    #
    # Rank 2 → 4 on 27.08.2026. She registers everybody and keeps their cards,
    # and «everybody» includes the foremen and the seniors whose posts hand
    # them `sub_admin` (rank 3) — a group leader, the senior solderer. Under
    # the old number the ladder in `admin_authority` refused her their photo,
    # their phone number and their post, and the refusal read as a bug on the
    # shop floor because from HR's side there is no difference between those
    # cards and any other. 4 clears rank 3 and still stops below 5, so
    # «Керівник зміни», «Директор» and «Програміст» remain hers to look at
    # and not to edit.
    #
    # It deliberately does NOT make her a supervisor of shifts — see
    # SUPERVISOR_RANK above, which moved to 5 in the same change and is where
    # «Керівник зміни» has stood since «Ж-1b». Rank 4 is below it, so she is
    # still not told about anybody's shift paperwork.
    "hr": RoleRecord(
        code="hr",
        label_uk="HR-Менеджер",
        rank=4,
        display_order=50,
        is_management=True,
        long_session=True,
        permissions=[
            Permission.VIEW_OWN_LOGS,
            Permission.VIEW_ALL_LOGS,
            Permission.OVERRIDE_ATTENDANCE,
            Permission.DOWNLOAD_EXCEL,
            Permission.EXPORT_SALARY,
            Permission.REGISTER_WORKERS,
            # «This person has left» lands on HR's desk first (the owner,
            # 28.08.2026). The right archives and restores, and nothing more:
            # deleting outright stays with DELETE_WORKERS, which she does not
            # hold, and the rank ladder still keeps management out of her
            # reach either way.
            Permission.ARCHIVE_WORKERS,
            Permission.MANAGE_POSTS,
            # `assign_roles` left this bundle on 18.12.2026 («Ж-13», P-239,
            # migration f5a2c8e1d473): she gives plain posts through
            # REGISTER_WORKERS, and the role route, the single-right switch
            # and «Повернути права посади» are the key holders'.
            # 07.10.2026, «Х-6»: she held VIEW_ALL_LOGS, so the seed gives her
            # the right that replaced it in the roster. It is inert here: she
            # holds neither SUBMIT_REPORTS nor PRINT_FOR_OTHERS, so there is no
            # roster or print screen for it to widen.
            Permission.LEAD_EVERYONE,
            # 06.12.2026, «ДЛ-2»: the merge of duplicate cards — the owner built
            # it to make HR's work easier. The ladder keeps it to cards below
            # rank 4, and her own card is merged by somebody else.
            Permission.MERGE_WORKERS,
            # «ЗК-1»: the workers' «Звернення» of the topic «Інше» — the
            # owner's «директор і HR».
            Permission.ANSWER_STAFF_REQUESTS,
            # «БХ-2a»: she held EXPORT_SALARY, so she keeps changing the rates
            # and the rules of «Оплати» that she changed before the split.
            Permission.MANAGE_PAY_RATES,
            # «Ж-14» (P-239, 18.12.2026): the journal of acts with people --
            # registration, post, data, archive, pay -- on «Люди › Журнал» and
            # in a card. Never the «Права» lines, which stay VIEW_ACTION_LOGS's.
            Permission.VIEW_PEOPLE_LOGS,
            # «Ж-16b»: the photograph on anybody's card, the hidden and the
            # ones above her included, and nothing else on those cards.
            Permission.EDIT_ANY_PHOTO,
        ],
    ),
    # «БХ-1» (the owner, 07.11.2026: the accountant has the list of all our
    # people, opens anybody's data, changes nothing; the one thing he does is
    # pay a wage or take it back). A
    # sibling of «HR-Менеджер»: rank 4, management, password + Telegram, the
    # post «Бухгалтер» points at this bundle. Three rights and two sections:
    # the door, the people list and every card (VIEW_ALL_LOGS, which «Люди»
    # opens on), and the payroll (EXPORT_SALARY, which «Оплати», a day's pay,
    # a premium and the payroll sheet open on). Nothing that writes a card:
    # no REGISTER_WORKERS, ARCHIVE_WORKERS, ASSIGN_ROLES, MANAGE_POSTS or
    # MANAGE_ACCESSES, so every edit control of the card is absent by the
    # right it checks, and every write route behind them refuses her.
    #
    # «БХ-2a» (10.12.2026) split `manage_pay_rates` off EXPORT_SALARY and
    # left it out of this bundle alone: she pays a day, voids it, pays and
    # voids a premium and downloads the sheets, but the rates list, a person's
    # own rate, the premium settings and «Виплати ведуться з» are drawn to her
    # disabled, with the reason beside them, and their routes refuse her.
    "accountant": RoleRecord(
        code="accountant",
        label_uk="Бухгалтер",
        rank=4,
        display_order=55,
        is_management=True,
        long_session=True,
        control_panel_sections=["people", "payments"],
        permissions=[
            Permission.VIEW_ALL_LOGS,
            Permission.EXPORT_SALARY,
            Permission.ACCESS_CONTROL_PANEL,
        ],
    ),
    # A senior's rights are a worker's rights plus three — the trainee series,
    # the foreman panel and printing for his own trade — and the bundle exists
    # to carry the password login (long_session). It is deliberately NOT
    # management: seniors stay line workers everywhere else — «авто-явка»
    # default rows, no elite. One section of the control panel since
    # 25.10.2026 («КЯ-4»): «Виробництво», where he marks a defect, sends a
    # pack for rework and credits a scan to the person who did the work — the
    # owner's «груп лидер, управляющий и выше» begins at him. The bundle lists
    # that one section (`control_panel_sections`), so the door does not also
    # open «Друк», which PRINT_LABELS would draw beside it.
    #
    # They ARE in the management announcement, and this line said «absent from
    # broadcasts» until 12.09.2026, which was two audits out of date: the M-7
    # finding (26.08.2026) replaced the hand-kept role pair in
    # `broadcast_service` with «whoever holds SUBMIT_REPORTS», and the right
    # below is exactly that. It is also why the announcement is the one
    # notification kind a senior may not switch off — see FOREMAN_RANK above
    # and `core/notification_kinds.py`.
    # They DO appear on «Статуси бригадирів» since 03.09.2026 (and did on the
    # /tv copy of it until that page was retired, 11.11.2026, «Р-27b»): the board asks «who may submit a shift», which SUBMIT_REPORTS
    # below answers yes to — the owner confirmed that is the point. The trainee
    # labels are here because the senior solderer is who a trainee is handed to
    # on day one.
    "senior": RoleRecord(
        code="senior",
        label_uk="Старший (вхід без QR)",
        rank=1,
        display_order=60,
        long_session=True,
        control_panel_sections=["production"],
        permissions=[
            Permission.PRINT_LABELS,
            Permission.PRINT_TRAINEE_LABELS,
            Permission.VIEW_OWN_LOGS,
            # Without this the bundle is a login and nothing else.
            # «Старший зварник» is a foreman of one trade: marking that
            # trade's attendance and closing its shift is the whole job.
            # /foreman-dashboard is behind SUBMIT_REPORTS, so a clean
            # «Старший» was bounced off the only screen the promotion
            # existed for (owner, 28.08.2026).
            Permission.SUBMIT_REPORTS,
            # Printing for the people on his own roster, and only them: the
            # bundle holds no LEAD_EVERYONE (VIEW_ALL_LOGS until «Х-6»,
            # 07.10.2026), so the print route narrows him to the trade he
            # marks. Before 11.09.2026 (owner item N4) he saw his welders in
            # the print picker and every print was refused.
            Permission.PRINT_FOR_OTHERS,
            # ASSIGN_TRADE_POSTS («Р-15», 20.09.2026) left this bundle on
            # 07.10.2026, «Х-7»: the owner's words are that a senior does not
            # change anybody's post. The right stays a per-person tick for the
            # day one senior should.
            #
            # 25.10.2026, «КЯ-4»: the door, the one section it opens, and the
            # corrections drawn in it. Never MANAGE_PRODUCTION — the tables,
            # their QR sheets and the current article stay the foreman's.
            Permission.ACCESS_CONTROL_PANEL,
            Permission.VIEW_PRODUCTION,
            Permission.CORRECT_PRODUCTION,
        ],
    ),
    "worker": RoleRecord(
        code="worker",
        label_uk="Працівник",
        rank=0,
        display_order=70,
        permissions=[Permission.PRINT_LABELS, Permission.VIEW_OWN_LOGS],
    ),
}

# The bundle a person falls back to. It must exist, must be builtin, and must
# be the least privileged thing in the system: the migration parks orphaned
# `workers.system_role` values here, and so does a role deletion racing a
# registration.
DEFAULT_ROLE_CODE = "worker"

# How long a cached snapshot is trusted without asking the database again.
# The API also refreshes after every write, so this only bounds how stale
# `auth_bot.py` — a separate process that never sees those writes — can be.
ROLE_CACHE_TTL_SECONDS = 60

# Empty means "never successfully loaded", and every lookup then reads
# BUILTIN_ROLES. That is the fallback the whole module exists to guarantee.
_ROLES: dict[str, RoleRecord] = {}
_LOADED_AT: float = 0.0


def roles_snapshot() -> dict[str, RoleRecord]:
    """The bundles in force right now, keyed by code. Never empty."""
    return _ROLES or BUILTIN_ROLES


def loaded_from_database() -> bool:
    """False while the process is still running on the shipped fallback map."""
    return bool(_ROLES)


def reset_roles() -> None:
    """Drop back to the fallback map. Tests only — nothing in the app calls it."""
    global _ROLES, _LOADED_AT
    _ROLES = {}
    _LOADED_AT = 0.0


async def _read_roles(db: AsyncSession) -> dict[str, RoleRecord]:
    # Imported here rather than at module scope: database.models is a heavy
    # import and this module is pulled in by core.security, which the Telegram
    # bot loads too.
    from database.models import Role, RolePermission

    granted: dict[str, list[Permission]] = {}
    for role_code, permission_code in (
        await db.execute(select(RolePermission.role_code, RolePermission.permission_code))
    ).all():
        try:
            permission = Permission(permission_code)
        except ValueError:
            # A right that was removed from the code but still has rows. Skipping
            # it is the safe direction: the holder loses a right that no longer
            # guards anything, instead of the whole registry failing to load.
            logger.warning(f"[РОЛІ] Невідоме право «{permission_code}» у наборі «{role_code}»")
            continue
        granted.setdefault(role_code, []).append(permission)

    # Columns, not the entity: this runs on every registry refresh and needs
    # nine fields, so there is no reason to build Role objects and no reason
    # for the identity map to hold them afterwards.
    rows = (
        await db.execute(
            select(
                Role.code,
                Role.label_uk,
                Role.rank,
                Role.display_order,
                Role.is_builtin,
                Role.is_management,
                Role.long_session,
                Role.is_post_base,
                Role.control_panel_sections,
                Role.is_external,
            )
        )
    ).all()
    return {
        row.code: RoleRecord(
            code=row.code,
            label_uk=row.label_uk,
            rank=row.rank,
            display_order=row.display_order,
            is_builtin=bool(row.is_builtin),
            is_management=bool(row.is_management),
            long_session=bool(row.long_session),
            is_post_base=bool(row.is_post_base),
            control_panel_sections=row.control_panel_sections,
            is_external=bool(row.is_external),
            # «ЗВ-4»: a `role_permissions` row of an external-only right on a
            # plant bundle (written past the service) loads as nothing.
            permissions=external_only_dropped(granted.get(row.code, []), bool(row.is_external)),
        )
        for row in rows
    }


async def refresh_roles(db: AsyncSession) -> dict[str, RoleRecord]:
    """Reload the cache from the database. Safe to call from anywhere.

    Two failure modes, both deliberate:

    - the query raises — keep the previous snapshot. A momentary database
      problem must not demote every logged-in manager to the fallback map for
      the length of one request.
    - the table comes back empty — fall back, and say so loudly. An empty
      `roles` table is a broken deploy, not "nobody has any rights".
    """
    global _ROLES, _LOADED_AT
    try:
        loaded = await _read_roles(db)
    except Exception as e:
        logger.error(f"[РОЛІ] Не вдалося прочитати набори прав: {e}", exc_info=True)
        return roles_snapshot()

    if not loaded:
        logger.error("[РОЛІ] Таблиця roles порожня - працюємо на зашитій карті прав")
        _ROLES = {}
    else:
        await _check_worn_codes(db, loaded)
        _ROLES = loaded
    _LOADED_AT = time.monotonic()
    return roles_snapshot()


async def _check_worn_codes(db: AsyncSession, loaded: dict[str, RoleRecord]) -> None:
    """CRITICAL when somebody wears a code the snapshot cannot name.

    Post bundles made this possible where it was not before: `roles` rows are
    now created and repointed by machinery, and a bug in that machinery — a
    post bundle deleted by hand, a restore of a partial dump — leaves its
    wearers with a code `permissions_for` resolves to nothing. The FK is
    RESTRICT, so reaching this line means the database itself was edited
    around the application; the person affected sees only «доступ заборонено»,
    which is why the log has to say the real sentence. CRITICAL, because
    invariant 22's Telegram alarm is watching that level.

    A failed check must not fail the refresh — the snapshot is still the best
    available map, and the alarm is the point.
    """
    from database.models import Worker

    try:
        worn = (await db.execute(select(Worker.system_role).distinct())).scalars().all()
    except Exception as e:
        logger.error(f"[РОЛІ] Не вдалося звірити коди, що носяться: {e}")
        return
    for code in worn:
        if code and code not in loaded:
            logger.critical(
                f"[РОЛІ] КРИТИЧНО: хтось носить набір «{code}», якого немає в таблиці roles - "
                "ці люди зараз без жодного права"
            )


async def ensure_roles_fresh(
    db: AsyncSession, ttl_seconds: float = ROLE_CACHE_TTL_SECONDS
) -> dict[str, RoleRecord]:
    """Reload only if the snapshot is older than `ttl_seconds`.

    For processes with no scheduler of their own — `auth_bot.py` asks this
    before deciding whether an account signs in with a password.
    """
    if _ROLES and (time.monotonic() - _LOADED_AT) < ttl_seconds:
        return _ROLES
    return await refresh_roles(db)


# --------------------------------------------------------------------------
# Lookups. Every one of these answers from the snapshot, so they are cheap and
# synchronous, and they all degrade to the shipped map rather than to nothing.
# --------------------------------------------------------------------------


def get_role(code: str | None) -> RoleRecord | None:
    """The bundle behind a code — with a floor under the post bundles.

    A post code the snapshot cannot name resolves to «Працівник» instead of
    to nothing. Two ways to get here, and the answer is right for both:
    the process is running on BUILTIN_ROLES (where no post bundle can ever
    be listed, yet most of the plant wears one — resolving to None would be
    a factory nobody can log into, the exact thing the fallback map exists
    to prevent), or the row was deleted around the application (which
    `_check_worn_codes` is already shouting about). Least privilege either
    way: rank 0, no password login, a line worker's rights.

    The record returned still says `code="worker"` — every caller reads the
    rank, the rights and the flags off it, never the identity.
    """
    snapshot = roles_snapshot()
    role = snapshot.get(code or "")
    if role is None and (code or "").startswith(POST_ROLE_PREFIX):
        return snapshot.get(DEFAULT_ROLE_CODE) or BUILTIN_ROLES[DEFAULT_ROLE_CODE]
    return role


def known_role(code: str | None) -> bool:
    return (code or "") in roles_snapshot()


def permissions_for_role(code: str | None) -> tuple[Permission, ...]:
    role = get_role(code)
    return role.permissions if role else ()


def role_rank(code: str | None) -> int:
    role = get_role(code)
    return role.rank if role else 0


# The control panel's sections, id -> name, in nav order («Р-16», 24.09.2026).
# A copy of `NAV` in Frontend/src/features/control-panel/nav.ts, kept here so a
# bundle's list is refused on an id that names no section and is journalled in
# words rather than codes. `test_panel_sections_edit.py` reads nav.ts wherever
# the checkout carries it and fails the day the two lists disagree.
PANEL_SECTIONS: dict[str, str] = {
    "main": "Огляд",
    # «КЯ-4»: «Виробництво» on its own, for a bundle that holds VIEW_PRODUCTION
    # but not VIEW_ALL_LOGS (whoever holds both reads it inside «Огляд»).
    "production": "Виробництво",
    "quality": "Якість",
    "warehouse": "Склад",
    "batteries": "Батареї",
    "orders": "Замовлення",
    "people": "Люди",
    # «И-6e»: opened by rank 5, not by a right, so no list (rank < 5) ever
    # opens it; here because the two copies must agree.
    "personnel": "Розподіл",
    # «ХК-6»: rank 5 and `view_all_logs`, as its route checks.
    "door": "Прохідна",
    "payments": "Оплати",
    "print": "Друк",
    "instructions": "Інструкції",
    "printers": "Принтери",
    "audio": "Звук",
    "system": "Система",
    # «Ю»: rank 6 (the director and the programmer), no right; here for the
    # same reason as «Розподіл».
    "changes": "Нововведення",
    "devices": "Пристрої",
    "audit": "Журнал",
}


def panel_sections_for_role(code: str | None) -> list[str] | None:
    """The control-panel sections a bundle opens, or None for «every one its
    rights allow» («Р-16», 24.09.2026). Never a widening: the client still
    draws a section only when the bundle holds that section's own right."""
    role = get_role(code)
    if role is None or role.control_panel_sections is None:
        return None
    return list(role.control_panel_sections)


def is_external_role(code: str | None) -> bool:
    """Whether this bundle is worn by an outside partner rather than staff.

    On the shipped fallback map a post bundle resolves to «Працівник» and so
    reads False here -- and so does every right its wearer holds, so the
    partner is a line worker with no panel for as long as the roles table is
    unreadable, not a partner anybody may edit into something else.
    """
    role = get_role(code)
    return bool(role and role.is_external)


def role_label(code: str | None) -> str:
    role = get_role(code)
    return role.label_uk if role else (code or "")


def role_display_order(code: str | None) -> int:
    role = get_role(code)
    return role.display_order if role else UNORDERED_ROLE


def ordered_roles() -> list[RoleRecord]:
    """Every bundle, in the order the panel lists them."""
    return sorted(roles_snapshot().values(), key=lambda r: (r.display_order, r.code))


def management_roles() -> tuple[str, ...]:
    """Bundles whose holders are management: no «авто-явка» row, no broadcasts
    aimed at the line, and off the foreman's worker list."""
    return tuple(r.code for r in ordered_roles() if r.is_management)


def password_2fa_roles() -> tuple[str, ...]:
    """Bundles that sign in with a password + Telegram instead of a QR scan.

    Gates three separate things: the password login, the mandatory Telegram
    link, and the exemption from the factory-LAN restriction. A superset of
    `management_roles()` — `senior` logs in this way and is not management.
    """
    return tuple(r.code for r in ordered_roles() if r.long_session)


def supervisor_roles() -> tuple[str, ...]:
    """Who hears about shift paperwork (see SUPERVISOR_RANK)."""
    return tuple(r.code for r in ordered_roles() if r.rank >= SUPERVISOR_RANK)


def roles_with(permission: Permission) -> tuple[str, ...]:
    """Every bundle holding a given right — used to pick notification targets
    by what a person may see rather than by a list somebody has to maintain."""
    return tuple(r.code for r in ordered_roles() if permission in r.permissions)
