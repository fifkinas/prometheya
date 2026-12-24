"""The atomic rights, and their Ukrainian names.

These stay in the code on purpose. A permission is the *name of a branch* in a
route guard — `RequirePermission(Permission.MANAGE_WAREHOUSE)` is a line of
Python, not a row anywhere — so a right invented from the control panel would
be a right nothing enforces. What became data in batch 10 is the level above:
which rights a named bundle holds (`core/role_registry.py`, table `roles`).

Split out of `core/security.py` for one reason: the registry needs the enum,
and `core.security` needs the registry. Two modules importing each other at
module level is an import cycle; one small leaf module both can import is not.
Everything here is re-exported from `core.security`, so existing call sites are
untouched.
"""

from collections.abc import Iterable
from enum import Enum
from typing import NamedTuple


class Permission(str, Enum):
    PRINT_LABELS = "print_labels"
    # Labels for a trainee who has no worker card yet — a trial day is not a
    # hire, so nobody registers them. Separate from PRINT_LABELS because that
    # one is held by every worker for their OWN labels, and a trainee series is
    # printed for nobody: the number is typed by hand.
    PRINT_TRAINEE_LABELS = "print_trainee_labels"
    VIEW_OWN_LOGS = "view_own_logs"
    VIEW_ALL_LOGS = "view_all_logs"
    # Rewriting somebody else's attendance, and erasing a person's day.
    # Split off VIEW_ALL_LOGS on 22.08.2026. Those three routes — the single-row
    # override, the whole-day override and «Скинути явку» — sat behind a READ
    # right that every foreman and the HR manager hold, so any foreman could
    # erase any worker's attendance for a day and the deletion went straight
    # into payroll. Same shape of mistake as MANAGE_WAREHOUSE before it: a write
    # protected by a read.
    #
    # It is NOT given to «Бригадир». A foreman marks his own shift through the
    # foreman panel, which has its own guard; these routes reach across every
    # foreman's shift at once, which is a supervisor's job.
    OVERRIDE_ATTENDANCE = "override_attendance"
    DOWNLOAD_EXCEL = "download_excel"
    # The payroll workbook, and only it. Split off VIEW_ALL_LOGS on 26.08.2026
    # (audit finding M-4): «Зарплата» was the least-gated export in its own
    # file — one notch below the attendance sheet beside it — so every foreman
    # could download what every colleague earns. DOWNLOAD_EXCEL would not have
    # helped: «Бригадир» holds that too, and the sheet is a different kind of
    # document from a day's attendance, not a heavier one.
    EXPORT_SALARY = "export_salary"
    REGISTER_WORKERS = "register_workers"
    # Opening nothing since «Ш-3» (the owner, 16.10.2026:
    # «ничего не удаляется»), the way DELETE_ACTION_LOGS opens nothing since «Р-9». It
    # gated `mode=delete` on `DELETE /admin/worker/{id}`, the hard delete that
    # cascaded a person's print journal, photographs and badges; that mode now
    # answers 422 and the service code is gone. The member and the seeded
    # bundle rows stay (no migration); the label says so on the «Права» tab.
    DELETE_WORKERS = "delete_workers"
    # Putting a person into the archive and bringing them back, split off
    # DELETE_WORKERS on 29.08.2026 for the HR manager. She registers everybody
    # and keeps their cards, so «this person has left» lands on her desk first
    # — but the only right that could archive also deleted outright, and
    # deleting erases the row, frees the payroll number and takes the person's
    # name off every report already printed. The archive is reversible and the
    # deletion is not, and a bundle should be able to hold the first without
    # the second. The rank ladder still applies on top: holding the right does
    # not reach management, exactly as with DELETE_WORKERS.
    ARCHIVE_WORKERS = "archive_workers"
    SUBMIT_REPORTS = "submit_reports"
    # Reading stock: the `/warehouse` screen and the two GET routes behind it.
    # Split off VIEW_ALL_LOGS on 20.08.2026, when the owner asked for an HR
    # manager who sees the attendance calendar and nothing else. HR needs
    # VIEW_ALL_LOGS — the calendar itself is built on it — so the only way to
    # shut the warehouse door was to give that door its own key. Re-gating the
    # reads on MANAGE_WAREHOUSE instead would have been the other mistake: it
    # would take the screen away from everyone who may look but not touch.
    VIEW_WAREHOUSE = "view_warehouse"
    # Changing warehouse stock and catalogues. Writing to the warehouse used to be
    # protected by a READ permission (VIEW_ALL_LOGS), so a shift supervisor could edit stock.
    MANAGE_WAREHOUSE = "manage_warehouse"
    # Writing an order down: the external `/orders` page, and editing one's own
    # order while it is still pending. The accountant's right — she is the one
    # the customer talks to — and the bundle the director builds for her holds
    # this and nothing else from this file.
    #
    # Split from APPROVE_ORDERS below rather than shipped as one «orders» right
    # for the reason every split in this file exists: an order is a request, and
    # a request whose author may also grant it is not a request. The person who
    # types what the plant will build is not the person who decides the plant
    # will build it.
    MANAGE_ORDERS = "manage_orders"
    # The plant's two acts on an order («У-2», 02.10.2026): «Відвантажено»
    # once every pack is through «ВТК», and a cancel after the first pack is
    # made (the placer cancels his own only while nothing is). Designed as the
    # approval of «Ж-5»; «У» has no approval step -- a placed order is in the
    # station's picker at once -- so the key went to the act that closes one.
    # A production decision, so it stays with management and never with the
    # partner who places the order.
    APPROVE_ORDERS = "approve_orders"
    # The «Довідник посад»: adding a post, retiring one, its pay tier, and the
    # drag-order every roster and report sorts by. Split off MANAGE_SYSTEM on
    # 21.08.2026, when the owner put the HR manager in charge of posts —
    # «когда бригадир добавит специальность hr». MANAGE_SYSTEM is the key to
    # the audit log, the printer registry and resetting a day's attendance;
    # handing all of that over so somebody may type «Фрезерувальник» is not a
    # trade anybody would make.
    #
    # It does NOT carry the rights matrix with it. What a post's own bundle
    # CONTAINS («Права посади») is still a MANAGE_SYSTEM question, and the
    # registration path re-checks the bundle's rank against the registrar's —
    # a post whose base outranks its author grants nothing through him.
    MANAGE_POSTS = "manage_posts"
    # Putting a named bundle on a person, and reading the list of bundles to
    # pick from. NOT editing what a bundle contains — that is MANAGE_SYSTEM and
    # stays there.
    #
    # Split off MANAGE_SYSTEM on 27.08.2026, when the HR manager was raised to
    # rank 4 so she could keep a foreman's card. «Keeping the card» includes
    # the bundle on it, and the only way to give her that was MANAGE_SYSTEM,
    # which is also the audit log, the printer registry and the button
    # «скинути явку за день» — the same mistake manage_posts was split off to
    # avoid.
    #
    # The right is a door, not a licence: everything behind it still goes
    # through the rank ladder in `services/admin_authority.py`, so HR may hand
    # out bundles strictly below rank 4 and no other. What she can do with it
    # that «Директор» could not is nothing at all.
    ASSIGN_ROLES = "assign_roles"
    MANAGE_SYSTEM = "manage_system"
    # Opens the Control Panel («Панель керування») route. Granted by bundle to
    # super_admin, programmer and — since «Ж-1b» (05.09.2026) — shift_lead, and
    # per-person as an ordinary row in workers.granted_permissions (which is
    # where the old is_elite switch retired to). Deliberately NOT bundled into
    # MANAGE_SYSTEM: a foreman given the panel may open it yet still cannot
    # touch the audit log or system settings, and that is also the whole shape
    # of «Керівник зміни» — the panel without the system behind it.
    ACCESS_CONTROL_PANEL = "access_control_panel"
    # Held by «Програміст» and by nobody else — and, since «Р-9» (the owner,
    # 20.09.2026), opening nothing.
    #
    # It used to gate `DELETE /director/action-logs/{id}`: one row of the audit
    # journal by hand, deliberately outside MANAGE_SYSTEM because the journal is
    # the record of what management did and a record its subjects can edit is
    # not a record. The owner's instruction is that no line leaves the journal
    # at all, so the route, the service function and the bin on every row went
    # together. Nothing shortens the journal since «Ш-1» (owner, 16.10.2026):
    # the monthly pass over the rows the database marks cosmetic left the code
    # too.
    #
    # The member stays because it is the one difference between «Програміст»
    # and «Директор», and two structural tests read it as exactly that marker
    # (test_view_as, test_hr_authority_and_programmer). Removing it would
    # rewrite the ladder those tests describe, which is not what «no line
    # leaves the journal» asked for. Its label says so on screen.
    DELETE_ACTION_LOGS = "delete_action_logs"
    # Printing labels under somebody else's payroll number. Split off
    # VIEW_ALL_LOGS on 11.09.2026 (owner item N4): the mobile print route asked
    # for that READ right before it printed for another person, so a write was
    # gated by a read once more — and a senior is a foreman of one trade, not a
    # reader of the whole plant's output. He held no VIEW_ALL_LOGS, saw his
    # welders in the foreman panel's print picker, and had every print refused.
    #
    # Held alone it reaches the holder's own roster and nothing more
    # (`foreman_service.get_allowed_workers`: his trade and its trainees —
    # management left that roster on 07.10.2026, «Х-5»), and only on a post that
    # leads a trade (since «Л-2a» the posts of its own group below its rank,
    # `core.post_groups.trade_of`) or beside LEAD_OUTSIDE_TRADES; on any other
    # post it reaches nobody, because there the roster is the whole visible
    # plant. Held beside LEAD_EVERYONE it reaches the whole plant — VIEW_ALL_LOGS
    # did that from the split until «Х-6» (07.10.2026), and the read right no
    # longer widens anything.
    # Appended rather than inserted: PERMISSION_ORDER is declaration order.
    PRINT_FOR_OTHERS = "print_for_others"
    # The shop floor as the scans see it (batch «З», 11.09.2026): the station
    # board, the work in progress, the defect shelf, the reconciliation
    # against the foreman's typed output. A read, and a new one — nothing
    # could see a scan before this — so it is seeded to the bundles that run
    # the floor rather than split off VIEW_ALL_LOGS and handed to every holder
    # of that. One person's scans and their norm stay behind VIEW_ALL_LOGS,
    # beside the rest of that person's output.
    VIEW_PRODUCTION = "view_production"
    # Running the shop floor: the tables and their QR codes, the article the
    # assembly station mints for, and the defect shelf — marking a pack
    # defective, reopening it for rework, scrapping it. Separate from the
    # read for the reason every write in this file is: the people who watch
    # the board are more than the people who may change what it counts.
    # MANAGE_SYSTEM does not imply it, as it did not imply MANAGE_POSTS: the
    # key to the audit log is not the key to the shop floor.
    MANAGE_PRODUCTION = "manage_production"
    # Seeing the site exactly as one other person sees it — their menu, their
    # screens, their refusals — for thirty read-only minutes, without their
    # password and without becoming them: the real session stays the actor's,
    # every write is refused, and the journal signs both lines with the actor's
    # own name. «К-N15» (owner, 11.09.2026, question 18a).
    #
    # Seeded to «Програміст» alone at first (f1b3c5e7a802), «Директор» joined
    # on 12.09.2026 («К-N15b»), and «Керівник зміни» on 07.10.2026 («Х-1»: the
    # shift lead holds every right the director holds, one rung lower). The
    # floor is `TOP_TIER_ONLY_PERMISSIONS` — no bundle below rank 5 — and the
    # service lets an actor wear only a screen strictly below his own rank.
    VIEW_AS_OTHER = "view_as_other"
    # Deleting the row of a label somebody threw away, together with the
    # reprint events that label carries: a fact about paper leaves the database
    # for good, and the line in `erased_labels` is all that stays behind.
    # «П-8» (owner, 19.09.2026): «нужно добавить и мягкое списание и твердое».
    #
    # Bounded to rank 5 and above by `TOP_TIER_ONLY_PERMISSIONS`, the
    # VIEW_AS_OTHER precedent above. The reversible half of the bin belongs to
    # the foreman under MANAGE_PRODUCTION — he bins a label and takes it back;
    # the one act no screen can undo belongs to the bundles that answer for the
    # plant (rank 6 until 07.10.2026, «Керівник зміни» since «Х-1»). Appended
    # rather than inserted: PERMISSION_ORDER is declaration order, and a matrix
    # whose columns move is one nobody can tick a box in.
    ERASE_LABELS = "erase_labels"
    # Assigning a post to somebody on one's own section of the floor: a senior
    # welder makes his welder a welder, and nothing else. «Р-15» (owner,
    # 20.09.2026: «старший повинен могти змінити посаду своїм»).
    #
    # Deliberately not REGISTER_WORKERS cut smaller. That right opens the
    # whole plant -- registering, the dossier, every post in the dictionary --
    # and a senior needs one route over the people he already leads. So the
    # route accepts either right, and under this one the service refuses a
    # target outside `foreman_service.reach_of` and a post outside the
    # caller's own trade. Held by somebody with no trade it reaches nobody,
    # the PRINT_FOR_OTHERS rule above.
    ASSIGN_TRADE_POSTS = "assign_trade_posts"
    # The printers: the ones in the server room, the ones that stand at a
    # table, their agents and their test prints. Split off MANAGE_SYSTEM on
    # 24.09.2026 («Р-16») so that a group leader can be given the machines
    # without the audit log, the kiosk password and the retention settings
    # that MANAGE_SYSTEM also opens. Seeded to every bundle that already held
    # MANAGE_SYSTEM, so nobody lost a screen on the morning of the split.
    # Appended rather than inserted: PERMISSION_ORDER is declaration order.
    MANAGE_PRINTERS = "manage_printers"
    # Reading the plant-wide action journal: the control panel's «Журнал», the
    # «Останні зміни» feed on the overview, and the «Журнал» tab of a person's
    # card. Split off MANAGE_SYSTEM on 24.09.2026 («Р-16») so the group leader
    # can read it without the settings MANAGE_SYSTEM also opens -- and
    # deliberately NOT moved onto VIEW_ALL_LOGS, which every foreman and the HR
    # manager hold: the journal carries temporary passwords, role changes,
    # stealth reasons and plain-text phone and e-mail edits, and the audit of
    # 26.08.2026 (L-1) keeps it off that key. Seeded to the three full-authority
    # builtins, every bundle that held MANAGE_SYSTEM, and the group leader's
    # base. Emptying the journal stays DELETE_ACTION_LOGS.
    VIEW_ACTION_LOGS = "view_action_logs"
    # «Пристрої»: every station PC, printer, scanner and monitor on one page,
    # renamed on the site, and the two acts a PC can be asked for -- restart
    # its screen, reboot it («С», 27.09.2026). Seeded to «Директор» and
    # «Програміст» (the owner's «только у элиты» of 27.09), and to «Керівник зміни» on 07.10.2026 («Х-1», the owner: the shift lead holds what the
    # director holds). Attaching a printer stays MANAGE_PRINTERS.
    MANAGE_DEVICES = "manage_devices"
    # Giving, editing and taking away the post of somebody who is not staff --
    # the order partner in Dnipro («У-1», 02.10.2026). «Програміст» only: the
    # owner's «посада, яку може призначати лише програміст». The director does
    # not hold it, for the reason DELETE_ACTION_LOGS is his exception: a
    # partner's door to the panel is opened by the person who answers for the
    # site, and by nobody the ladder happens to put above the partner.
    ASSIGN_EXTERNAL_POSTS = "assign_external_posts"
    # Leading every worker on the plant: the attendance roster and the print
    # roster hold everybody, management included. «Х-6» (owner, 07.10.2026):
    # the roster used to widen on VIEW_ALL_LOGS, which also opens the staff
    # list, the per-worker journal and «Огляд», so a senior ticked «see
    # everybody» would have read everybody's output too. This right widens the
    # roster and nothing else. Seeded to every bundle that held VIEW_ALL_LOGS
    # except the group leader's base, and to the rank 5 and 6 builtins.
    LEAD_EVERYONE = "lead_everyone"
    # Leading everybody whom no senior leads: handymen, feeders, preparators,
    # trainees without a trade, and any post the director creates tomorrow in
    # a group no senior post leads. «Х-6» (owner, 07.10.2026: «групп лидер отмечает … всех остальных»). Computed from `specializations.group_code`
    # each time, never from a list, so a «Старший різноробочий» created on the
    # card takes the handymen out of this reach without a deploy.
    LEAD_OUTSIDE_TRADES = "lead_outside_trades"
    # «Доступи та офбординг» («И-5b», 23.10.2026): the registry of the plant's
    # shared credentials -- which mailbox, cabinet, device or key exists, who
    # answers for it and who holds it -- and the checklist that archiving a
    # person leaves behind. Names, kinds, holders and dates only, never a
    # secret value. Seeded to «Директор» and «Програміст» and to nobody else:
    # the shift lead's equal-rights rule («Х-1») stops at the map of the
    # plant's keys (`OWNERS_ONLY_PERMISSIONS`).
    MANAGE_ACCESSES = "manage_accesses"
    # «КЯ-4» (owner, 25.10.2026: whoever is «груп лидер, управляющий и выше»
    # may change or add): putting the production book right by hand — marking
    # a pack defective, reopening it for rework, scrapping it, and crediting a
    # scan to the person who actually did the work («Зарахувати іншому»).
    # Its own right rather than MANAGE_PRODUCTION, because «Старший» holds
    # this one and must not hold the tables, the QR sheets and the current
    # article. Every correction is a journal line and, for a re-credit, a row
    # in `stage_event_corrections` — the scan itself is never deleted.
    CORRECT_PRODUCTION = "correct_production"
    # «Х-9» (owner, 29.10.2026: the programmer, the director and the shift lead
    # may change everything, but the consequences are written out and a
    # confirmation is asked): a mark rewritten on a day that has already gone to
    # Drive. One confirmed press unlocks the day, writes the mark and starts
    # the next numbered correction (services/exported_day.py). The unlock
    # route on its own moved here from MANAGE_SYSTEM the same day. Seeded to
    # «Програміст», «Директор» and «Керівник зміни»; never HR or a foreman.
    CORRECT_EXPORTED_DAY = "correct_exported_day"
    # «БХ-1» (owner, 07.11.2026: the shift lead and the group leader appoint
    # the HR manager, the accountant and whoever forms the orders): giving,
    # changing and taking away
    # a post of the group «Інше» -- the HR manager, the accountant, the plant's
    # order clerk -- minus the outside partner's post, which stays
    # ASSIGN_EXTERNAL_POSTS. Outside the rank ladder for those posts, up to the
    # holder's own rank and never above it, so the rank-4 group leader gives the
    # rank-4 «Бухгалтер»; asked at the four doors the external key is asked at
    # (`services/admin_authority.office_refusal`). Seeded to the three builtins
    # at rank 5 and up, the post bundles at rank 5 and up, and the group
    # leader's post bundle. «Ж-13» (P-239, 18.12.2026) widened it to every
    # post that is not plain -- outside the trade groups, or with a bundle
    # above the worker's set (`admin_authority.post_grant_refusal`) -- under
    # the label «Призначає посади з правами»; the code stays, so no grant moves.
    ASSIGN_OFFICE_POSTS = "assign_office_posts"
    # «ДЛ-1b» (P-159 D10): merging two cards of one person into the one that
    # stays, and removing a card typed by mistake that holds nothing a person
    # did (`services/worker_merge.py`). «Програміст» alone held it until «ДЛ-2»
    # (06.12.2026, P-184 «В-126»): seeded since to the director, the shift lead,
    # HR and the posts «Директор», «Керівник зміни», «Груп лідер» and
    # «HR-менеджер» — never the seniors, «Бригадир» or «Бухгалтер». A merge
    # moves pay rows and has no undo, so the actor stands above BOTH cards and
    # never merges his own (`worker_merge.own_card_refusal`).
    MERGE_WORKERS = "merge_workers"
    # «ЗК-1» (P-180 D4, 05.12.2026): reading and answering the workers'
    # «Звернення» of the topic «Інше». The owner: «директор і HR» — seeded to
    # «Директор», «HR-Менеджер» and the posts «Директор» and «HR-менеджер»;
    # «Програміст» holds every right by the «Х-3» rule. Not the shift lead:
    # it sits in `OWNERS_ONLY_PERMISSIONS`, the one written exception to «the
    # shift lead holds what the director holds». The pay questions stay with
    # EXPORT_SALARY, the bug reports with ANSWER_BUG_REPORTS.
    ANSWER_STAFF_REQUESTS = "answer_staff_requests"
    # «ЗК-1» (P-180 D4): reading and answering the bug reports
    # «Помилка в програмі». «Програміст» alone (`PROGRAMMER_ONLY_PERMISSIONS`): the
    # owner's «bugs by the programmer, each sees only their part», and the
    # plan's refusal of MANAGE_SYSTEM for them — the shift lead holds that one.
    ANSWER_BUG_REPORTS = "answer_bug_reports"
    # «ЗВ-4» (P-127, 12.11.2026): the order partner reads the floor -- the hall
    # with the seated people and each table's count today, the foremen's shift
    # states, who is on shift, and the shelf with what each order lacks. One
    # read, `GET /floor/live`, built by an allowlist (`services/floor_live.py`);
    # the plant's own reads are never opened by it. External bundles only
    # (`role_registry.EXTERNAL_ONLY_PERMISSIONS`): no plant bundle holds it, the
    # programmer and the director included -- they read the plant's parts.
    VIEW_FLOOR = "view_floor"
    # «ПМ-1a» (P-104a, 10.12.2026): the panel's section «Асистент» — a chat that
    # answers "how do I do X here" from the manual and reads a few production
    # numbers, each through the right that number already needs. Seeded to
    # management from «Груп лідер» up: the director, the programmer, the shift
    # lead and the posts «Директор», «Керівник зміни», «Груп лідер». Not HR,
    # the accountant, «Бригадир» or the seniors. No door: the section is drawn
    # without «Відкриває панель керування», since the group leader has none.
    USE_ASSISTANT = "use_assistant"
    # «ПМ-1a» S3 (10.12.2026): the assistant's money settings -- the model, the
    # questions per person per day, the plant's monthly token budget, the days
    # kept and the price -- on the «Система» card. They sat on MANAGE_SYSTEM,
    # which «Керівник зміни» holds, so he could raise his own daily limit and
    # the budget. Seeded to the builtin «Директор» and «Програміст» only; no
    # post bundle holds it, and it sits in `OWNERS_ONLY_PERMISSIONS`.
    MANAGE_ASSISTANT = "manage_assistant"
    # «БХ-2a» (10.12.2026): who changes HOW the plant pays, split off
    # EXPORT_SALARY, which keeps who pays. The rates list and its default, a
    # person's own rate, the premium settings and «Виплати ведуться з» moved
    # here; paying a day, voiding it, the premium receipt and its void, the
    # sheets and the workers' pay questions stayed. Seeded to every bundle
    # holding EXPORT_SALARY on the day except the builtin «Бухгалтер»: she pays
    # by the rules, she does not write them.
    MANAGE_PAY_RATES = "manage_pay_rates"
    # «Ж-14» (P-239, 18.12.2026; the owner asked for the HR officer to get a
    # journal of acts with people only: who added, changed, moved a post):
    # reading the per-person journal of acts with people -- registration,
    # post, data, archive and «Інше», the pay lines with EXPORT_SALARY and the
    # «Доступи» lines with MANAGE_ACCESSES -- on «Люди › Журнал» and in a
    # card's «Журнал» tab. Never the «Права» lines (roles, single rights,
    # passwords, Telegram): those stay VIEW_ACTION_LOGS's. Needs VIEW_ALL_LOGS
    # and NOT the panel's door: the plant's HR officer has none.
    # `worker_journal.journal_reach` is the one place that says which kinds
    # each right reads. Seeded to «HR-Менеджер», the post «HR-менеджер»'s
    # bundle and every bundle holding VIEW_ACTION_LOGS (migration
    # a7c4e2f9d318).
    VIEW_PEOPLE_LOGS = "view_people_logs"
    # «Ж-16b» (the owner, 19.12.2026: the HR officer reaches everybody, the
    # director and the programmer included, to change the avatar and nothing
    # else): the photo operations of `photo_service` on a card the rank ladder
    # or the stealth gate shuts, and the photo-only rows of «Люди»
    # (`services/photo_only.py`). No other route reads it. Held by
    # «HR-Менеджер» and the bundle of the post «HR-менеджер» alone (migration
    # b9d5f3a1c7e2): whoever outranks a person changes that photo already. Its
    # holder cannot pass it on -- it is given with the key to the posts with
    # rights (`role_registry.OFFICE_KEY_PERMISSIONS`).
    EDIT_ANY_PHOTO = "edit_any_photo"


# The declaration order above is the order rights are listed in everywhere —
# the rights matrix in «Системні ролі», GET /admin/roles, the fallback map.
# Sets have no order, and a matrix whose columns move between two requests is
# a matrix a director cannot tick a box in.
PERMISSION_ORDER = {permission: index for index, permission in enumerate(Permission)}


def ordered_permissions(permissions: Iterable[Permission]) -> tuple[Permission, ...]:
    """Deduplicate and put rights back into declaration order."""
    return tuple(sorted(set(permissions), key=lambda p: PERMISSION_ORDER[p]))


# Ukrainian labels for the rights matrix («Системні ролі» in the control
# panel). Lives beside the enum so the structural test can catch a new
# Permission added without a label — an unlabeled right would render as its
# raw English code in the director's panel.
PERMISSION_LABELS = {
    Permission.PRINT_LABELS: "Друкує етикетки",
    Permission.PRINT_TRAINEE_LABELS: "Друкує етикетки для стажерів",
    Permission.VIEW_OWN_LOGS: "Бачить власний виробіток",
    Permission.VIEW_ALL_LOGS: "Бачить явку і виробіток усіх",
    Permission.OVERRIDE_ATTENDANCE: "Виправляє чужу явку, скидає день",
    Permission.DOWNLOAD_EXCEL: "Завантажує Excel-звіти",
    Permission.EXPORT_SALARY: "Завантажує зарплатну відомість",
    Permission.REGISTER_WORKERS: "Додає нових працівників",
    Permission.DELETE_WORKERS: (
        "Службовий ключ - нічого не відкриває. Видалення людей вимкнено правилом власника "
        "16.10.2026"
    ),
    Permission.ARCHIVE_WORKERS: "Архівує і повертає працівників",
    Permission.SUBMIT_REPORTS: "Здає звіти змін (панель бригадира)",
    Permission.VIEW_WAREHOUSE: "Бачить склад і залишки",
    Permission.MANAGE_WAREHOUSE: "Керує складом і матеріалами",
    Permission.MANAGE_ORDERS: "Подає замовлення",
    Permission.APPROVE_ORDERS: "Відвантажує та закриває замовлення",
    Permission.MANAGE_POSTS: "Керує довідником посад",
    Permission.ASSIGN_ROLES: "Призначає набори прав людям",
    Permission.MANAGE_SYSTEM: "Керує системою: налаштування, скидання явки за день",
    Permission.ACCESS_CONTROL_PANEL: "Відкриває панель керування",
    Permission.DELETE_ACTION_LOGS: "Службовий ключ «Програміста» - нічого не відкриває",
    Permission.PRINT_FOR_OTHERS: "Друкує етикетки за інших",
    Permission.VIEW_PRODUCTION: "Бачить виробництво за сканами",
    Permission.MANAGE_PRODUCTION: "Керує виробництвом: столи, поточний виріб, брак",
    Permission.VIEW_AS_OTHER: "Дивиться сайт очима іншого",
    Permission.ERASE_LABELS: "Стирає етикетки назавжди",
    Permission.ASSIGN_TRADE_POSTS: "Призначає посади своєї ділянки",
    Permission.MANAGE_PRINTERS: "Керує принтерами столів і сервера",
    Permission.VIEW_ACTION_LOGS: "Читає журнал дій",
    Permission.MANAGE_DEVICES: "Керує пристроями цеху: ПК столів, принтери, сканери",
    Permission.ASSIGN_EXTERNAL_POSTS: "Призначає посади зовнішніх партнерів",
    Permission.LEAD_EVERYONE: "Веде всіх працівників: явка і друк за всіх",
    Permission.LEAD_OUTSIDE_TRADES: (
        "Веде всіх поза ділянками старших: різноробочі, фідери й посади без старшого"
    ),
    Permission.MANAGE_ACCESSES: "Веде реєстр спільних доступів і офбординг",
    Permission.CORRECT_PRODUCTION: (
        "Виправляє облік виробництва: брак, переробка, списання, зарахування іншому"
    ),
    Permission.CORRECT_EXPORTED_DAY: (
        "Виправляє явку після зведення дня: розблоковує, переписує, формує корекцію"
    ),
    Permission.ASSIGN_OFFICE_POSTS: "Призначає посади з правами",
    Permission.MERGE_WORKERS: "Об'єднує дублі карток і видаляє порожні картки",
    Permission.ANSWER_STAFF_REQUESTS: "Звернення працівників",
    Permission.ANSWER_BUG_REPORTS: "Повідомлення про помилки",
    Permission.VIEW_FLOOR: "Бачить цех наживо",
    Permission.USE_ASSISTANT: "Питає асистента панелі",
    Permission.MANAGE_ASSISTANT: "Налаштовує асистента: модель, ліміти, бюджет",
    Permission.MANAGE_PAY_RATES: "Ставки та правила оплати",
    Permission.VIEW_PEOPLE_LOGS: "Читає журнал дій з людьми",
    Permission.EDIT_ANY_PHOTO: "Змінювати фото будь-кого",
}


class PermissionGroup(NamedTuple):
    """One heading of the «Права» tab, and the rights drawn under it.

    «Ч-2» (the owner's voice note of 15.10.2026: «сейчас всё вразброс»): the
    tab was every right in declaration order, so «Відкриває панель керування»
    sat between «Керує системою» and a programmer's maintenance key, and the
    sections it opens were scattered over the list. The groups are in the order
    a person meets them — their own day, the foreman's panel, the control
    panel, what they may do to other people, the programmer's pair — and the
    members inside a group follow the screen they open.

    `flags` are the worker-row switches the tab draws in the first group —
    one since «M2-31», «Може відмічати себе». They are columns on `workers`,
    not permissions — saved through the card's own form, gated by the card's
    own route — and they sit here only so one structure says where each switch
    is drawn. `notes` are information rows: a door the tab explains but no
    switch opens.
    """

    code: str
    label_uk: str
    opens_uk: str
    members: tuple[Permission, ...]
    flags: tuple[str, ...] = ()
    notes: tuple[tuple[str, str], ...] = ()


# The worker-row switch the first group draws, with where it acts:
# (label, the sentence under the switch). «Поза рейтингом» left with the
# shop-floor TV board it hid people from («M2-31»).
CARD_FLAGS: dict[str, tuple[str, str]] = {
    "can_mark_self": (
        "Може відмічати себе",
        "Діє в панелі бригадира («Здає звіти змін») або в «Огляді» панелі керування "
        "(«Відкриває панель керування» + «Бачить явку і виробіток усіх»); HR-менеджер "
        "і бухгалтер себе не відмічають.",
    ),
}

PERMISSION_GROUPS: tuple[PermissionGroup, ...] = (
    PermissionGroup(
        code="attendance",
        label_uk="Явка і кабінет",
        opens_uk=(
            "Власна явка людини і її кабінет на телефоні: чи бачить вона себе у списку явки, "
            "за кого друкує і кого веде."
        ),
        flags=("can_mark_self",),
        members=(
            Permission.PRINT_FOR_OTHERS,
            Permission.ASSIGN_TRADE_POSTS,
            # «БХ-1»: the other post key, beside the trade one.
            Permission.ASSIGN_OFFICE_POSTS,
            Permission.LEAD_OUTSIDE_TRADES,
            Permission.LEAD_EVERYONE,
            # Not named by the owner: the person's own output read back in
            # the cabinet, which is what this group is about.
            Permission.VIEW_OWN_LOGS,
        ),
    ),
    PermissionGroup(
        code="foreman_panel",
        label_uk="Панель бригадира",
        opens_uk="Відкривають панель бригадира: явку і звіт зміни, друк етикеток.",
        members=(
            Permission.SUBMIT_REPORTS,
            Permission.PRINT_LABELS,
            # Not named by the owner: printed from the same «Друк» form the
            # panel carries, beside PRINT_LABELS.
            Permission.PRINT_TRAINEE_LABELS,
            # «ПМ-1a»: a section of the same panel that needs no door, which
            # is what this group's rights have in common.
            Permission.USE_ASSISTANT,
        ),
    ),
    PermissionGroup(
        code="control_panel",
        label_uk="Панель керування",
        opens_uk=(
            "Кожне право відкриває свій розділ; без «Відкриває панель керування» жодне не діє."
        ),
        # The door first, then the sections in the panel's own order
        # (`Frontend/src/features/control-panel/nav.ts`), each write right
        # beside the read it rides on.
        members=(
            Permission.ACCESS_CONTROL_PANEL,
            Permission.VIEW_ALL_LOGS,
            Permission.VIEW_PRODUCTION,
            Permission.MANAGE_PRODUCTION,
            # «КЯ-4»: the corrections of «Виробництво», beside its two rights.
            Permission.CORRECT_PRODUCTION,
            Permission.VIEW_WAREHOUSE,
            # Not named by the owner: the write of «Склад», beside its read.
            Permission.MANAGE_WAREHOUSE,
            Permission.MANAGE_ORDERS,
            # Not named by the owner: the plant's two acts on an order, drawn
            # in «Замовлення».
            Permission.APPROVE_ORDERS,
            # «ЗВ-4»: the partner's read of the floor, beside his orders.
            Permission.VIEW_FLOOR,
            Permission.EXPORT_SALARY,
            # «БХ-2a»: the rules of «Оплати», beside the right that pays by them.
            Permission.MANAGE_PAY_RATES,
            # «ЗК-1»: the workers' «Звернення» of the topic «Інше», read on the
            # same card as the pay questions («Оплати»).
            Permission.ANSWER_STAFF_REQUESTS,
            # Not named by the owner: the attendance workbooks, the reports
            # beside the payroll one.
            Permission.DOWNLOAD_EXCEL,
            Permission.MANAGE_SYSTEM,
            # «И-5b»: a card on «Система», so it follows the tab it is drawn on.
            Permission.MANAGE_ACCESSES,
            # «ПМ-1a» S3: the assistant's card on «Система», by the same rule.
            Permission.MANAGE_ASSISTANT,
            Permission.MANAGE_PRINTERS,
            Permission.MANAGE_DEVICES,
            Permission.VIEW_ACTION_LOGS,
        ),
        notes=(
            (
                "Розподіл",
                "Не перемикач: розділ відкривається за посадою, від «Керівник зміни» і вище.",
            ),
        ),
    ),
    PermissionGroup(
        code="people",
        label_uk="Дії над людьми",
        opens_uk=(
            "Що людина робить із картками інших: реєструє, призначає набори прав і посади, "
            "архівує, виправляє явку."
        ),
        members=(
            Permission.REGISTER_WORKERS,
            Permission.ASSIGN_ROLES,
            # Not named by the owner: the post dictionary every card picks from.
            Permission.MANAGE_POSTS,
            # Not named by the owner: the archive of a card.
            Permission.ARCHIVE_WORKERS,
            # «ДЛ-2»: out of «Лише програміст» — the other end of a card's life,
            # beside its archive.
            Permission.MERGE_WORKERS,
            # «Ж-14»: reading back what was done to people, beside the rights
            # that do it.
            Permission.VIEW_PEOPLE_LOGS,
            # «Ж-16b»: the one act on a card its holder may not open.
            Permission.EDIT_ANY_PHOTO,
            # Not named by the owner: rewriting somebody else's attendance.
            Permission.OVERRIDE_ATTENDANCE,
            # «Х-9»: the same correction on a day already on Drive.
            Permission.CORRECT_EXPORTED_DAY,
            Permission.VIEW_AS_OTHER,
            Permission.ERASE_LABELS,
        ),
    ),
    PermissionGroup(
        code="programmer",
        label_uk="Лише програміст",
        opens_uk=(
            "Права, які тримає лише «Програміст» і нікому іншому не видають, "
            "та службові ключі, що нічого не відкривають."
        ),
        members=(
            Permission.DELETE_ACTION_LOGS,
            Permission.ASSIGN_EXTERNAL_POSTS,
            # «ЗК-1»: the bug reports, read on «Система».
            Permission.ANSWER_BUG_REPORTS,
            # «Ш-3»: dormant beside DELETE_ACTION_LOGS. Still seeded in the
            # top-tier bundles, so it is not in PROGRAMMER_ONLY_PERMISSIONS —
            # the group is where the dormant keys sit, not who may hold them.
            Permission.DELETE_WORKERS,
        ),
    ),
)

# «Ч-3» (the owner's voice note of 15.10.2026: a switch turned on should say
# what else must be on before it shows anything): what else a right needs.
# A hint and never a guard — no route reads this, and a right held without its
# prerequisite stays a legal, saved state; the «Права» tab only says it does
# nothing yet. Every section right of the control panel needs the door,
# because the door is the route the sections are drawn on.
# The one exception is `HARD_REQUIRES` below: a pair there is also enforced.
PERMISSION_REQUIRES: dict[Permission, tuple[Permission, ...]] = {
    Permission.VIEW_ALL_LOGS: (Permission.ACCESS_CONTROL_PANEL,),
    Permission.VIEW_PRODUCTION: (Permission.ACCESS_CONTROL_PANEL,),
    # «КЯ-4»: the buttons are drawn on «Знайти виріб» and the defect shelf.
    Permission.CORRECT_PRODUCTION: (Permission.ACCESS_CONTROL_PANEL, Permission.VIEW_PRODUCTION),
    Permission.VIEW_WAREHOUSE: (Permission.ACCESS_CONTROL_PANEL,),
    Permission.MANAGE_WAREHOUSE: (Permission.VIEW_WAREHOUSE,),
    Permission.MANAGE_ORDERS: (Permission.ACCESS_CONTROL_PANEL,),
    Permission.APPROVE_ORDERS: (Permission.MANAGE_ORDERS,),
    # «ЗВ-4»: the three partner parts are drawn in the panel.
    Permission.VIEW_FLOOR: (Permission.ACCESS_CONTROL_PANEL,),
    Permission.EXPORT_SALARY: (Permission.ACCESS_CONTROL_PANEL,),
    # «БХ-2a»: the rules are edited on «Оплати», which EXPORT_SALARY opens.
    Permission.MANAGE_PAY_RATES: (Permission.ACCESS_CONTROL_PANEL, Permission.EXPORT_SALARY),
    Permission.MANAGE_SYSTEM: (Permission.ACCESS_CONTROL_PANEL,),
    Permission.MANAGE_PRINTERS: (Permission.ACCESS_CONTROL_PANEL,),
    Permission.MANAGE_DEVICES: (Permission.ACCESS_CONTROL_PANEL,),
    Permission.VIEW_ACTION_LOGS: (Permission.ACCESS_CONTROL_PANEL, Permission.VIEW_ALL_LOGS),
    # «Ж-14»: «Люди › Журнал» and the card's tab are the people list's, which
    # opens on VIEW_ALL_LOGS without the door.
    Permission.VIEW_PEOPLE_LOGS: (Permission.VIEW_ALL_LOGS,),
    # «Ж-16b»: the four photo routes stay behind REGISTER_WORKERS.
    Permission.EDIT_ANY_PHOTO: (Permission.REGISTER_WORKERS,),
    # The card «Доступи та офбординг» is drawn on «Система».
    Permission.MANAGE_ACCESSES: (Permission.ACCESS_CONTROL_PANEL, Permission.MANAGE_SYSTEM),
    # «ПМ-1a» S3: the card «Асистент» is drawn on «Система» too.
    Permission.MANAGE_ASSISTANT: (Permission.ACCESS_CONTROL_PANEL, Permission.MANAGE_SYSTEM),
    # «ЗК-1»: both cards of «Звернення» are drawn in the panel.
    Permission.ANSWER_STAFF_REQUESTS: (Permission.ACCESS_CONTROL_PANEL,),
    Permission.ANSWER_BUG_REPORTS: (Permission.ACCESS_CONTROL_PANEL,),
    # «Х-9»: the press is drawn in the person's card, on a mark the holder
    # could already rewrite on an ordinary day.
    Permission.CORRECT_EXPORTED_DAY: (
        Permission.ACCESS_CONTROL_PANEL,
        Permission.OVERRIDE_ATTENDANCE,
    ),
}

# «БХ-2c» (P-194, 11.12.2026): the one dependency the server enforces.
# `security.permissions_for` drops a right whose hard requirement is missing
# from the effective set (`role_registry.hard_requires_dropped`), so a personal
# revoke of «Завантажує зарплатну відомість» takes «Ставки та правила оплати»
# with it on every route, and giving the payroll back brings the rules back:
# nothing stored is rewritten.
#
# One pair and not the whole map above, by the census of 11.12.2026: the other
# edges say where a control is drawn, not what the API allows, and two live
# bundles hold rights without the door they name by design: the builtin `hr`,
# whose rights act on «Люди» and a person's card, and the post bundle
# «Груп лідер». Enforcing the map would strip them on the day it deployed.
#
# Adding a pair takes a census on the plant showing that nobody holds the right
# without the other (or the owner's word that losing it is meant), the same
# pair in PERMISSION_REQUIRES so the «Права» tab says it, and a test in
# `tests/test_manage_pay_rates.py` or its own area.
HARD_REQUIRES: dict[Permission, tuple[Permission, ...]] = {
    Permission.MANAGE_PAY_RATES: (Permission.EXPORT_SALARY,),
}

# A requirement that holds back one part of what a right opens, not all of it:
# the plant-wide «Журнал» opens on the door alone, the tab of the same name in
# a person's card needs «Люди» too. The text completes «для … потрібно ще».
PERMISSION_REQUIRES_FOR: dict[tuple[Permission, Permission], str] = {
    (Permission.VIEW_ACTION_LOGS, Permission.VIEW_ALL_LOGS): "вкладки «Журнал» у картці людини",
}

# The rights whose reach depends on the holder's post rather than on another
# right — a condition the server already applies (`foreman_service.reach_of`),
# said under the switch in words.
PERMISSION_CONDITIONS: dict[Permission, str] = {
    Permission.PRINT_FOR_OTHERS: (
        "Діє лише на посаді, що веде ділянку, або разом із «Веде всіх працівників» чи "
        "«Веде всіх поза ділянками старших»: інакше в списку друку нікого немає."
    ),
    Permission.ASSIGN_TRADE_POSTS: (
        "Діє лише на посаді, що веде ділянку, і лише для людей цієї ділянки; хто має "
        "«Додає нових працівників», змінює посаду в картці людини."
    ),
    # «Ж-13» (P-239, 18.12.2026): the key widened from the posts of «Інше» to
    # every post that is not plain (`admin_authority.is_plain_post`).
    Permission.ASSIGN_OFFICE_POSTS: (
        "Усі посади поза цехом і ті, чий набір прав більший за робітничий; "
        "не вище за власний рівень."
    ),
    # «Ш-5» (16.10.2026): the one card in «Система» behind a rank, not this right.
    Permission.MANAGE_SYSTEM: "Вікна зберігання даних - з рівня керівника зміни.",
    # «ДЛ-2»: the ladder and the own-card refusal of `worker_merge`, in words.
    Permission.MERGE_WORKERS: (
        "Діє лише на картки, які людина може редагувати за посадою, - обидві. "
        "Власну картку об'єднує інший керівник."
    ),
    # «Ж-16b»: what the right opens and what it does not.
    Permission.EDIT_ANY_PHOTO: (
        "Фото в картці будь-якої людини, також прихованих і вищих за посадою. "
        "Більше нічого в цих картках не відкриває."
    ),
    # «ЗВ-4»: the refusal `role_registry.EXTERNAL_ONLY_REFUSAL` says, in advance.
    Permission.VIEW_FLOOR: (
        "Лише на посаді зовнішнього партнера: зал, явка бригадирів і полиця без годин, "
        "причин, телефонів і ставок."
    ),
}

# The rights the control panel's sections are behind (`nav.ts`, plus the
# production panel inside «Огляд»). Each requires the door; the structural
# test reads this, so a section right added without that requirement fails CI.
PANEL_SECTION_RIGHTS: tuple[Permission, ...] = (
    Permission.VIEW_ALL_LOGS,
    Permission.VIEW_PRODUCTION,
    Permission.VIEW_WAREHOUSE,
    Permission.MANAGE_ORDERS,
    Permission.VIEW_FLOOR,
    Permission.EXPORT_SALARY,
    Permission.MANAGE_SYSTEM,
    Permission.MANAGE_PRINTERS,
    Permission.MANAGE_DEVICES,
    Permission.VIEW_ACTION_LOGS,
)
