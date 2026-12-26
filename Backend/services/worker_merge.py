"""«ДЛ-1b» (P-159 D6, D7, D8, D11): two cards of one person become one; an empty card is removed.

The merge deletes the duplicate's `workers` row, so every row that points at
it has to be told where to go first. `MERGE_RULES["table.column"]` names one
rule per foreign key to `workers.id`, and `tests/test_worker_merge_rules.py`
refuses a key without one — a column added next month either gets its rule
or fails CI, never silently cascades a person's pay away. The kinds:

- `REPOINT` — actors and facts with no unique index on the column: output,
  money already recorded, journals, door events, every `*_by_id`. The rows
  are pointed at the card that stays.
- `MARKS` — `attendances.worker_id`, the timesheet itself. Per shift: a mark
  only the duplicate has moves; where both cards have one, a locked mark
  (`locked_at` set) beats an unlocked one, among equals a real mark
  (`edited_by_id` set) beats an untouched prefill, otherwise the kept card's
  stays. A duplicate's mark on a date the kept card was reset on never moves:
  a merge does not bring a mark back onto a day the director erased. The
  loser is copied to `voided_attendances` beside the kept card with reason
  `merge` and deleted — nothing a foreman wrote is lost. A mark that moves
  keeps its lock, its author and its time.
- `MOVE_KEEP_KEPT` — rows move; where the kept card already holds the same
  key of the named unique index, the duplicate's row is written into the
  tombstone's plan and deleted. An open trainee question moves only to a
  kept card that is still a trainee and has none open.
- `SET_ASIDE` — `attendance_resets`: the duplicate's rows are written into
  the tombstone and deleted, never moved — a moved reset would stop the
  kept card's prefill and drop its synced marks for that day.
- `DERIVED` — `presence_days`: computed from door events. The duplicate's
  days go into the tombstone, and after its door events are repointed the
  kept card's days are rebuilt by `presence.recompute_days`.
- `PAIRS` — «Це інша людина»: (duplicate, X) becomes (kept, X) in the
  table's normal form; where that pair already stands, the duplicate's row
  goes. The pair of the two merged cards themselves is a warning of the
  preview, and its row goes into the tombstone.
- `FILL_GAP` — the card's attachments (photo, settings, pay rate,
  «Оформлення»): taken over only when the kept card has none, so a merge
  never changes the kept card's pay or employment. The same for two of the
  card's own fields, phone and e-mail (`CARD_FATES`, `GAP`).
- `REFUSE_ON_CONFLICT` — money and identity a person must decide about:
  both cards paid for one day, both led a shift on one date, both have a
  door identity. A clash is a blocker with the repair; without one the rows
  move.
- `DROP` — every way the duplicate signs in: its sessions, home sessions,
  trusted phones and badges end with the card («В-131», P-159 amendment 2).
  The phones and badges are listed in the tombstone without a hash.
- `OFFBOARDINGS` — the one special case: an open checklist blocks, a
  finished one goes into the tombstone with its steps.

`preview()` builds the plan and its digest; `merge()` locks (below), builds
the plan again, refuses when the digest moved or a blocker stands, runs the
archive's own cleanup (sessions, the table seat), applies the rules in one
fixed order, writes the tombstone (`worker_removals`) and the journal lines,
and deletes the card — one transaction, committed by the caller.

`remove_empty()` is D11: a card typed by mistake, with no twin, removed only
while it holds nothing a person did. Its absence marks and untouched
prefills are copied to `voided_attendances` with reason `empty_card`.

**The locks.** Both acts take the cards' `workers` rows FOR UPDATE in id
order, then every `attendances` row of those cards FOR UPDATE in id order —
both NOWAIT, both before the plan is built. A foreman's autosave of a mark
that already exists is an `ON CONFLICT DO UPDATE` that changes no foreign
key, so the card's lock alone would not hold it back; the row lock does. A
lock that cannot be taken at once is a refusal with nothing written
(`BUSY`). Later statements of the act may still meet a row a save holds (a
reset the save deleted, a new mark the save put in the unique index before
its foreign-key check): every statement runs under `SET LOCAL lock_timeout`
(`ACT_LOCK_TIMEOUT`, below `deadlock_timeout`) and a 55P03 anywhere is the
same `BUSY` (`never_waits`) — the act withdraws before the deadlock detector
could pick the foreman's save as the victim. A save that arrives after the locks
waits; for the kept card it then applies, for the duplicate it meets a card
that is gone and is refused with `CONSTRAINT_MESSAGES`'s sentence.

**A way to sign in never moves** («В-131», P-159 amendment 2, E1). A merge
moves facts about a person and never a secret that proves who is at the
keyboard: the duplicate's password, legacy PIN, table PIN, home password,
Telegram chat with its anchor and stamp, the first-password window, every
session, trusted phone and badge are erased with it, never moved and never
copied into the tombstone. A duplicate made with somebody's own password and
chat, merged into a card without them, would otherwise sign that somebody in
as the kept card; and a moved phone row hashes the duplicate's id, so it
could never match again and would take the kept card's first-use slot.
`CARD_FATES` names the fate of every column of `workers`, and
`tests/test_worker_merge_rules.py` refuses a column without one.

**The number.** A removal claims its payroll number in `unique_code` only
when no `workers` row other than the removed card holds it; otherwise
`unique_code` is NULL. The number as it was is always in the plan JSON.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    ColumnElement,
    LargeBinary,
    Table,
    and_,
    case,
    delete,
    false,
    func,
    or_,
    select,
    true,
    update,
)
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from core.role_registry import permissions_for_role
from core.security import permissions_for
from core.sessions import revoke_all
from core.stealth import StealthMask, sees_hidden, stealth_mask
from database.models import (
    AdminActionLog,
    Attendance,
    AttendanceReset,
    Base,
    DoorEvent,
    HomeSession,
    Offboarding,
    OffboardingStep,
    PresenceDay,
    Shift,
    Specialization,
    Worker,
    WorkerBadge,
    WorkerDevice,
    WorkerDistinctPair,
    WorkerRemoval,
    WorkerSession,
)
from services import presence, worker_journal
from services.admin_archive import _close_open_promotion
from services.admin_authority import (
    assert_can_manage,
    employment_backdate_refusal,
    own_employment_refusal,
    plain_person_refusal,
    refresh_post_facts,
    wears_programmer,
)
from services.admin_rights import FIRST_CREATOR_ID
from services.director_attendance import void_marks_by_id
from services.production_service import release_for_worker


class Kind(StrEnum):
    REPOINT = "REPOINT"
    MARKS = "MARKS"
    MOVE_KEEP_KEPT = "MOVE_KEEP_KEPT"
    FILL_GAP = "FILL_GAP"
    REFUSE_ON_CONFLICT = "REFUSE_ON_CONFLICT"
    DROP = "DROP"
    OFFBOARDINGS = "OFFBOARDINGS"
    SET_ASIDE = "SET_ASIDE"
    DERIVED = "DERIVED"
    PAIRS = "PAIRS"


# Stands for the table's primary key in `Rule.uniques` (the PK of the three
# one-row-per-person tables has no name of its own in the models).
PRIMARY_KEY = "PRIMARY KEY"


@dataclass(frozen=True)
class Rule:
    """What happens to one foreign key's rows when its card is merged away.

    `uniques` names every unique index or constraint of the table that holds
    the column — the structural test compares them with the metadata both
    ways. `label` is the Ukrainian line of the preview and of the empty-card
    refusal. `refusal` is the blocker sentence of a REFUSE_ON_CONFLICT rule,
    `{dates}` filled with the clashing days. `released_by_cleanup` says the
    archive's cleanup ends the duplicate's open row before the rule runs (the
    table seat), so that row never conflicts. `open_to_trainee_only` says an
    open row (the first unique's predicate) moves only when the kept card is
    still a trainee; otherwise it goes aside.
    """

    kind: Kind
    label: str
    uniques: tuple[str, ...] = ()
    refusal: str = ""
    released_by_cleanup: bool = False
    open_to_trainee_only: bool = False


def _r(label: str) -> Rule:
    return Rule(Kind.REPOINT, label)


MERGE_RULES: dict[str, Rule] = {
    "admin_action_logs.subject_worker_id": _r("журнал дій (про кого запис)"),
    # «ПМ-1a»: one person's conversations, so they follow the card that stays.
    "assistant_threads.worker_id": _r("розмови з асистентом"),
    "attendance_audit.director_id": _r("правки явки (хто правив)"),
    "attendance_history.worker_id": _r("історія явки"),
    "attendance_resets.worker_id": Rule(
        Kind.SET_ASIDE, "скидання явки", ("uq_attendance_resets_worker_date",)
    ),
    "attendances.edited_by_id": _r("відмітки явки (хто ставив)"),
    "attendances.locked_by_id": _r("закріплені відмітки (хто закріпив)"),
    "attendances.worker_id": Rule(Kind.MARKS, "відмітки явки", ("uq_attendances_shift_worker",)),
    "battery_norms.set_by_id": _r("норми виробів (хто задав)"),
    "battery_renames.renamed_by_id": _r("перейменування виробів"),
    "battery_units.created_by_id": _r("одиниці виробів (хто створив)"),
    "catalog_media_jobs.uploaded_by_id": _r("завантаження фото і моделей"),
    "door_events.worker_id": _r("події дверей"),
    "erased_labels.printed_by_id": _r("стерті наліпки (хто друкував)"),
    "hik_persons.worker_id": Rule(
        Kind.REFUSE_ON_CONFLICT,
        "особа на дверях",
        ("uq_hik_persons_worker",),
        refusal=(
            "Обидві картки мають особу на дверях: спершу зніміть доступ на дверях "
            "з картки-дубля, потім об'єднуйте"
        ),
    ),
    "home_sessions.worker_id": Rule(Kind.DROP, "домашні входи"),
    "label_runs.actor_worker_id": _r("серії наліпок"),
    "material_transactions.actor_id": _r("складські операції (хто провів)"),
    "material_transactions.counterparty_id": _r("складські операції (кому видано)"),
    "norm_balance_resets.by_id": _r("скидання балансу норми (хто скинув)"),
    "norm_balance_resets.worker_id": _r("скидання балансу норми"),
    "offboarding_steps.assignee_worker_id": _r("кроки звільнення (кому доручено)"),
    "offboarding_steps.done_by_id": _r("кроки звільнення (хто виконав)"),
    "offboardings.worker_id": Rule(
        Kind.OFFBOARDINGS, "листи звільнення", ("uq_offboardings_open",)
    ),
    "paid_days.worker_id": Rule(
        Kind.REFUSE_ON_CONFLICT,
        "оплачені дні",
        ("uq_paid_days_worker_date_live",),
        refusal=(
            "Обидві картки мають виплату за {dates}: спершу скасуйте одну з цих виплат, "
            "потім об'єднуйте"
        ),
    ),
    "pay_rate_amounts.set_by_id": _r("суми ставок (хто задав)"),
    "pay_rates.created_by_id": _r("ставки (хто створив)"),
    "pay_rates.retired_by_id": _r("ставки (хто вивів)"),
    "payouts.paid_by_id": _r("виплати (хто виплатив)"),
    "payouts.voided_by_id": _r("виплати (хто скасував)"),
    "payouts.worker_id": _r("виплати"),
    "post_deletion_requests.requested_by_id": _r("запити на видалення посад"),
    "premium_paid_days.worker_id": Rule(
        Kind.REFUSE_ON_CONFLICT,
        "оплачені дні премії",
        ("uq_premium_paid_days_worker_day_live",),
        refusal=(
            "Обидві картки мають премію за {dates}: спершу скасуйте одну з цих виплат "
            "премії, потім об'єднуйте"
        ),
    ),
    "premium_payouts.paid_by_id": _r("виплати премії (хто виплатив)"),
    "premium_payouts.voided_by_id": _r("виплати премії (хто скасував)"),
    "premium_payouts.worker_id": _r("виплати премії"),
    "presence_days.worker_id": Rule(
        Kind.DERIVED, "дні присутності за дверима", ("uq_presence_days_worker_day",)
    ),
    "print_logs.printed_by_id": _r("друк (хто друкував)"),
    "print_logs.worker_id": _r("надрукований виробіток"),
    # «ЗВ-8»: unplaced orders of one person follow the card that stays.
    "production_order_drafts.owner_id": Rule(
        Kind.MOVE_KEEP_KEPT, "чернетки замовлень", ("uq_production_order_drafts_owner_token",)
    ),
    "production_order_revisions.changed_by_id": _r("зміни замовлень"),
    "production_order_shipments.shipped_by_id": _r("відвантаження (хто відвантажив)"),
    "production_order_shipments.voided_by_id": _r("відвантаження (хто скасував)"),
    "production_orders.archived_by_id": _r("замовлення (хто поклав в архів)"),
    "production_orders.placed_by_id": _r("замовлення (хто оформив)"),
    "quality_alerts.worker_id": _r("сигнали якості"),
    "retention_windows.changed_by_id": _r("терміни зберігання (хто змінив)"),
    "salary_report_runs.generated_by_id": _r("звіти зарплати (хто сформував)"),
    "salary_report_runs.worker_id": _r("звіти зарплати"),
    "scan_refusals.worker_id": _r("відмовлені скани"),
    "shared_access_holders.granted_by_id": _r("спільні доступи (хто видав)"),
    "shared_access_holders.worker_id": Rule(
        Kind.MOVE_KEEP_KEPT, "спільні доступи", ("uq_shared_access_holder_open",)
    ),
    "shared_accesses.last_rotated_by_id": _r("спільні паролі (хто змінив)"),
    "shared_accesses.owner_worker_id": _r("спільні паролі (власник)"),
    "shifts.foreman_id": Rule(
        Kind.REFUSE_ON_CONFLICT,
        "зміни бригадира",
        ("uq_shifts_foreman_date",),
        refusal=(
            "Обидві картки вели зміну бригадира за {dates}: спершу об'єднайте ці зміни "
            "в одну, потім об'єднуйте картки"
        ),
    ),
    "stage_event_corrections.corrected_by_id": _r("виправлення етапів (хто виправив)"),
    "stage_event_corrections.from_worker_id": _r("виправлення етапів (від кого)"),
    "stage_event_corrections.to_worker_id": _r("виправлення етапів (кому)"),
    "stage_events.worker_id": _r("виробіток за етапами"),
    "tablet_screen_settings.updated_by_id": _r("налаштування екранів планшетів"),
    "tablet_shell_settings.pin_set_by_id": _r("налаштування оболонки планшетів"),
    "trainee_promotions.resolved_by_id": _r("рішення про стажування (хто вирішив)"),
    "trainee_promotions.worker_id": Rule(
        Kind.MOVE_KEEP_KEPT,
        "стажування",
        ("uq_trainee_promotions_open",),
        open_to_trainee_only=True,
    ),
    "unit_corrections.corrected_by_id": _r("виправлення одиниць (хто виправив)"),
    "voided_attendances.voided_by_id": _r("скинуті відмітки (хто скинув)"),
    "voided_attendances.worker_id": _r("скинуті відмітки"),
    "warehouses.keeper_worker_id": _r("склади (комірник)"),
    "work_logs.worker_id": _r("виробіток бригадирської книги"),
    # «В-131» (P-159 amendment 2, E1): a way to sign in never moves. A trusted
    # phone's row hashes `<worker_id>:<cookie>` and could never match on the
    # kept card; a badge seats whoever holds the paper. Both are listed in the
    # tombstone without their hash (`_sign_in_record`) and deleted.
    "worker_badges.worker_id": Rule(Kind.DROP, "бейджі", ("uq_worker_badges_open",)),
    "worker_devices.worker_id": Rule(Kind.DROP, "пристрої", ("uq_worker_devices_one_first",)),
    "worker_distinct_pairs.created_by_id": _r("позначки «Це інша людина» (хто поставив)"),
    "worker_distinct_pairs.worker_a_id": Rule(
        Kind.PAIRS, "позначки «Це інша людина»", ("uq_worker_distinct_pairs",)
    ),
    "worker_distinct_pairs.worker_b_id": Rule(
        Kind.PAIRS, "позначки «Це інша людина»", ("uq_worker_distinct_pairs",)
    ),
    "worker_employment_kinds.set_by_id": _r("історія оформлення (хто змінив)"),
    "worker_employment_kinds.worker_id": Rule(
        Kind.FILL_GAP, "оформлення", ("uq_worker_employment_kinds_from",)
    ),
    "worker_journal.worker_id": _r("журнал картки"),
    "worker_notification_prefs.worker_id": Rule(
        Kind.FILL_GAP, "налаштування сповіщень", (PRIMARY_KEY,)
    ),
    "worker_pay_rates.set_by_id": _r("ставки людей (хто задав)"),
    "worker_pay_rates.worker_id": Rule(
        Kind.FILL_GAP, "ставка оплати", ("uq_worker_pay_rates_from",)
    ),
    "worker_photos.worker_id": Rule(Kind.FILL_GAP, "фото", (PRIMARY_KEY,)),
    "worker_removals.kept_worker_id": _r("об'єднані раніше картки"),
    "worker_removals.removed_by_id": _r("об'єднання карток (хто об'єднав)"),
    "worker_requests.worker_id": Rule(
        Kind.MOVE_KEEP_KEPT,
        "запити працівника",
        ("uq_worker_requests_open_dispute", "uq_worker_requests_open_kind"),
    ),
    "worker_sessions.worker_id": Rule(Kind.DROP, "сесії"),
    "worker_ui_settings.worker_id": Rule(Kind.FILL_GAP, "налаштування екрана", (PRIMARY_KEY,)),
    "workers.archived_by_id": _r("картки в архіві (хто архівував)"),
    "workers.stealth_set_by_id": _r("приховані картки (хто приховав)"),
    "workplace_bindings.bound_by_id": _r("місця за столами (хто посадив)"),
    "workplace_bindings.worker_id": Rule(
        Kind.MOVE_KEEP_KEPT,
        "місця за столами",
        ("uq_workplace_bindings_open_worker",),
        released_by_cleanup=True,
    ),
}

# The order the rules run in: the card's sessions end first, the special
# case next, the timesheet after it, then every other key alphabetically.
_FIRST = (
    "worker_sessions.worker_id",
    "home_sessions.worker_id",
    "worker_distinct_pairs.worker_a_id",
    "worker_distinct_pairs.worker_b_id",
    "offboardings.worker_id",
    "attendances.worker_id",
)
APPLY_ORDER: tuple[str, ...] = _FIRST + tuple(sorted(k for k in MERGE_RULES if k not in _FIRST))

# The empty card (D11): rows that go with the card — the database cascades or
# nulls them when the row is deleted, and none of them is something a person
# did. Every other key with a row refuses the removal, except the two special
# cases below.
EMPTY_GOES: frozenset[str] = frozenset(
    {
        "worker_sessions.worker_id",
        "home_sessions.worker_id",
        "worker_devices.worker_id",
        "worker_badges.worker_id",
        "worker_photos.worker_id",
        "worker_notification_prefs.worker_id",
        "worker_ui_settings.worker_id",
        "worker_pay_rates.worker_id",
        "worker_employment_kinds.worker_id",
        "worker_distinct_pairs.worker_a_id",
        "worker_distinct_pairs.worker_b_id",
        "worker_journal.worker_id",
        "admin_action_logs.subject_worker_id",
        "attendance_history.worker_id",
        "attendance_resets.worker_id",
        "voided_attendances.worker_id",
        "trainee_promotions.worker_id",
        "worker_requests.worker_id",
        "workplace_bindings.worker_id",
        # «ПМ-1a»: a help-desk conversation, purged by age anyway.
        "assistant_threads.worker_id",
    }
)
# Marks: absence marks and untouched prefills go (voided first); a present
# mark somebody saved is a worked hour and refuses. Door identity: a row never
# synced to the door goes; a synced one is a door identity and refuses.
EMPTY_MARKS = "attendances.worker_id"
EMPTY_DOOR = "hik_persons.worker_id"
WORKED_HOURS = "відпрацьовані години"

STALE_PLAN = "Дані змінилися - перегляньте ще раз"
NOT_FOUND = "Співробітника не знайдено"
SAME_CARD = "Картку не можна об'єднати саму з собою"
# «ДЛ-2» M3 (P-184 «В-126»): the actor's own card on either side. Without it a
# keeper could pour a subordinate's shifts, output and payouts onto his own
# card. The preview lists it as a blocker, so the press is never offered.
OWN_CARD = "Власну картку об'єднує інший керівник."
# «Програміст» is exempt from OWN_CARD (nobody stands above him), and keeps
# the «ДЛ-1b» refusal for his own card as the duplicate only.
PROGRAMMER_OWN_DUPLICATE = "Власну картку не об'єднують і не видаляють: це робить інший програміст"
# A lock the act could not take at once (NOWAIT): nothing was written.
BUSY = "Зараз хтось зберігає явку однієї з цих карток - повторіть за хвилину"
LOCK_NOT_AVAILABLE = "55P03"
# How long any one statement of an act may wait for a lock before the act
# gives up with `BUSY`. Below PostgreSQL's `deadlock_timeout` (1 s by default,
# pinned by a test): in a cycle with a foreman's save, the act's own timeout
# fires before the deadlock detector would pick a victim, so the act is the
# side that withdraws and the save goes on.
ACT_LOCK_TIMEOUT = "500ms"
# Unreachable while the allocator and the card form refuse a removed number;
# kept as the last guard before a tombstone would collide with another.
NUMBER_CLAIMED = (
    "Табельний номер {number} уже записано за видаленою карткою - змініть номер цієї "
    "картки й повторіть"
)
# The preview's warnings: true, worth reading, and no reason to refuse.
PAIR_WARNING = (
    "Ці дві картки позначено як різних людей: {who}, {when}. Об’єднання скасує цю позначку."
)
RESETS_ASIDE_WARNING = (
    "Картку-дубль скинуто за {dates}: ці скидання не переносяться - вони лишаються "
    "в записі про видалену картку"
)
KEPT_RESET_WARNING = (
    "Картку, що залишається, скинуто за {dates}: відмітки картки-дубля за ці дні "
    "буде скинуто, а не перенесено"
)

# Columns never copied into a tombstone's plan: credentials and binaries.
_SECRET_MARKERS = ("hash", "token", "secret", "password", "pin", "jti", "payload", "chat_id")


class Fate(StrEnum):
    """What a merge does with one column of `workers` (P-159 amendment 2, E7)."""

    # Fills an empty field of the kept card.
    GAP = "GAP"
    # The kept card's own value stays; the duplicate's goes into the tombstone.
    KEPT = "KEPT"
    # Never moved, never recorded: it proves who is at the keyboard.
    SECRET = "SECRET"  # noqa: S105 -- a fate's name, not a password
    # The id and the payroll number (A6).
    KEY = "KEY"


_KEPT = Fate.KEPT
_SECRET = Fate.SECRET

# Every column of `workers` and its fate in a merge. The structural test
# (`tests/test_worker_merge_rules.py`) walks `Worker.__table__.columns`: a
# column added without a fate fails CI, and so does a SECRET filled as a gap
# or found in a tombstone. A new credential is SECRET; a new fact is KEPT
# unless it is an identifier a person may type (GAP, like phone and e-mail).
CARD_FATES: dict[str, Fate] = {
    "id": Fate.KEY,
    "unique_code": Fate.KEY,
    "phone": Fate.GAP,
    "email": Fate.GAP,
    "full_name": _KEPT,
    # By the attribute, not the string: `tests/test_chat_bind_stamp.py` reads
    # the column's name written anywhere outside a comparison as a chat bind.
    Worker.tg_chat_id.key: _SECRET,
    "tg_bound_device_id": _SECRET,
    "tg_bound_at": _SECRET,
    "pin_code": _SECRET,
    "password_hash": _SECRET,
    "password_set_at": _SECRET,
    "must_change_password": _SECRET,
    "password_reset_required": _SECRET,
    "first_password_open_until": _SECRET,
    "station_pin_hash": _SECRET,
    "station_pin_set_at": _SECRET,
    "home_password_hash": _SECRET,
    "home_password_set_at": _SECRET,
    "home_password_chat_id": _SECRET,
    "token_version": _SECRET,
    "system_role": _KEPT,
    "specialization": _KEPT,
    "hourly_rate": _KEPT,
    "rate_solder": _KEPT,
    "rate_weld": _KEPT,
    "rate_assemble": _KEPT,
    "is_hidden": _KEPT,
    "is_hidden_from_status": _KEPT,
    "show_in_status_when_hidden": _KEPT,
    "can_mark_self": _KEPT,
    "is_hidden_from_rating": _KEPT,
    "stealth_until": _KEPT,
    "stealth_reason": _KEPT,
    "stealth_set_by_id": _KEPT,
    "stealth_set_at": _KEPT,
    "is_elite": _KEPT,
    "granted_permissions": _KEPT,
    "revoked_permissions": _KEPT,
    # A grant like the two arrays above («СК-48»): the kept card keeps its own.
    "entry_without_qr": _KEPT,
    "role_notice_from": _KEPT,
    "role_notice_at": _KEPT,
    "starts_on": _KEPT,
    "employment_kind": _KEPT,
    "employed_since": _KEPT,
    "employment_kind_since": _KEPT,
    "internship_started_on": _KEPT,
    "internship_ended_on": _KEPT,
    "archived_at": _KEPT,
    "archived_by_id": _KEPT,
    "archive_reason": _KEPT,
}

# The removed card's own fields the tombstone keeps: every column but a
# SECRET. Phone and e-mail are personal, not secret (A7); the record is read
# only behind MERGE_WORKERS (nothing else returns `worker_removals.plan`).
_CARD_FIELDS: tuple[str, ...] = tuple(
    name for name, fate in CARD_FATES.items() if fate != Fate.SECRET
)

# The card's own fields a merge fills when the kept card has none — the GAP
# columns, with the word the journal line uses.
_GAP_FIELDS: tuple[tuple[str, str], ...] = (
    ("phone", "Телефон"),
    ("email", "Пошта"),
)

# The four tables that hold a way to sign in: they end with the card (E1).
SIGN_IN_TABLES: tuple[str, ...] = (
    "worker_sessions.worker_id",
    "home_sessions.worker_id",
    "worker_devices.worker_id",
    "worker_badges.worker_id",
)

# E2: a phone or an e-mail that fills a gap is a door, and the preview says so:
# the floor login matches either (`auth_service._find_by_contact`).
PHONE_GAIN = (
    "Телефон {number} перейде на картку № {kept}: за цим номером людина входитиме з "
    "телефона. Перевірте, що це її номер."
)
EMAIL_GAIN = (
    "Пошта {email} перейде на картку № {kept}: з цією адресою людина входитиме з "
    "телефона. Перевірте, що це її адреса."
)
# E4: under the two columns, always.
SIGN_IN_NOTE = (
    "Вхід картки-дубля не переноситься: її пароль, Telegram і довірені телефони "
    "стираються, а її бейдж перестає діяти. Людині потрібен бейдж картки № {kept}."
)
# E5: the wrong card may be the one kept — a warning with its repair.
SIGN_IN_WARNING = (
    "Увага: на картці-дублі № {dup} налаштовано вхід ({what}), а на картці № {kept}, що "
    "залишається, - ні. Якщо людина користується карткою № {dup}, залиште її."
)
# E6: the journal line of the kept card ends with what was erased.
SIGN_IN_ERASED = "Вхід картки-дубля стерто: {what}."

# What the preview compares side by side.
_DIFF_FIELDS: tuple[tuple[str, str], ...] = (
    ("full_name", "ПІБ"),
    ("unique_code", "Табельний номер"),
    ("specialization", "Посада"),
    ("employment_kind", "Оформлення"),
    ("starts_on", "Перший робочий день"),
    ("employed_since", "Працює з"),
)


# --------------------------------------------------------------------------
# Metadata helpers
# --------------------------------------------------------------------------


def _split(key: str) -> tuple[Table, str]:
    table_name, column = key.split(".", 1)
    return Base.metadata.tables[table_name], column


def unique_parts(table: Table, name: str) -> tuple[list[str], ColumnElement[bool] | None] | None:
    """The columns and the predicate of a named unique index/constraint, or None."""
    if name == PRIMARY_KEY:
        return [c.name for c in table.primary_key.columns], None
    for index in table.indexes:
        if index.name == name and index.unique:
            where = index.dialect_options["postgresql"].get("where")
            return [c.name for c in index.columns], where
    for constraint in table.constraints:
        if constraint.name == name and constraint.__class__.__name__ == "UniqueConstraint":
            return [c.name for c in constraint.columns], None  # type: ignore[attr-defined]
    return None


def unique_names_on(table: Table, column: str) -> set[str]:
    """Every unique index/constraint of `table` that holds `column` — the test's other side."""
    names: set[str] = set()
    for index in table.indexes:
        if index.unique and column in [c.name for c in index.columns] and index.name:
            names.add(index.name)
    for constraint in table.constraints:
        cls = constraint.__class__.__name__
        cols = [c.name for c in constraint.columns]  # type: ignore[attr-defined]
        if column not in cols:
            continue
        if cls == "UniqueConstraint" and constraint.name:
            names.add(str(constraint.name))
        if cls == "PrimaryKeyConstraint":
            names.add(PRIMARY_KEY)
    return names


def _kyiv_date_of(moment: Any) -> Any:
    """The Kyiv calendar day of a timestamp column — `presence`'s own reading."""
    return func.date(func.timezone("Europe/Kyiv", moment))


def _pk_names(table: Table) -> list[str]:
    return [c.name for c in table.primary_key.columns]


def _ident_clause(table: Table, ident: tuple[Any, ...]) -> ColumnElement[bool]:
    return and_(
        *(table.c[name] == value for name, value in zip(_pk_names(table), ident, strict=True))
    )


def _idents_clause(table: Table, idents: list[tuple[Any, ...]]) -> ColumnElement[bool]:
    pk = _pk_names(table)
    if len(pk) == 1:
        return table.c[pk[0]].in_([i[0] for i in idents])
    return or_(*(_ident_clause(table, i) for i in idents))


def _safe(value: Any) -> Any:
    """A value as JSON can hold it."""
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, list | tuple):
        return [_safe(v) for v in value]
    return value


def _plain_columns(table: Table) -> list[str]:
    """The columns a tombstone may keep: no credential, no binary."""
    return [
        c.name
        for c in table.columns
        if not isinstance(c.type, LargeBinary)
        and not any(marker in c.name for marker in _SECRET_MARKERS)
    ]


async def _rows_as_json(
    db: AsyncSession, table: Table, idents: list[tuple[Any, ...]]
) -> list[dict]:
    if not idents:
        return []
    cols = _plain_columns(table)
    rows = (
        await db.execute(
            select(*(table.c[c] for c in cols))
            .where(_idents_clause(table, idents))
            .order_by(*(table.c[n] for n in _pk_names(table)))
        )
    ).all()
    return [{c: _safe(getattr(r, c)) for c in cols} for r in rows]


# --------------------------------------------------------------------------
# The plan
# --------------------------------------------------------------------------


@dataclass
class RulePlan:
    """One key's share of the plan: which rows move, go aside, are voided or dropped."""

    key: str
    rule: Rule
    count: int = 0
    move: list[tuple[Any, ...]] = field(default_factory=list)
    aside: list[tuple[Any, ...]] = field(default_factory=list)
    void: list[int] = field(default_factory=list)
    drop: list[tuple[Any, ...]] = field(default_factory=list)
    clashes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    # PAIRS: (who, when) of the mark that says these two cards are two people.
    pair_marks: list[tuple[str, int | None, str]] = field(default_factory=list)
    # DERIVED: the days rebuilt for the kept card after the move.
    days: list[date] = field(default_factory=list)

    def digest_part(self) -> dict[str, Any]:
        part: dict[str, Any] = {"count": self.count}
        if self.rule.kind != Kind.REPOINT:
            part |= {
                "move": sorted(map(list, self.move)),
                "aside": sorted(map(list, self.aside)),
                "void": sorted(self.void),
                "drop": sorted(map(list, self.drop)),
                "clashes": sorted(self.clashes),
                "warnings": sorted(self.warnings),
                "days": sorted(d.isoformat() for d in self.days),
            }
        return part

    def line(self) -> dict[str, Any]:
        moved = self.count if self.rule.kind == Kind.REPOINT else len(self.move)
        return {
            "key": self.key,
            "kind": self.rule.kind.value,
            "label": self.rule.label,
            "moved": moved,
            "voided": len(self.void),
            "aside": len(self.aside),
            "dropped": len(self.drop),
        }


@dataclass
class MergePlan:
    removed: Worker
    kept: Worker
    rules: list[RulePlan]
    gains: list[str]
    blockers: list[str]
    marks: list[list[Any]]
    warnings: list[str] = field(default_factory=list)
    # E4/E5: how each card signs in (shown), and the warning that the wrong
    # card may be the one kept.
    removed_sign_in: dict[str, Any] = field(default_factory=dict)
    kept_sign_in: dict[str, Any] = field(default_factory=dict)
    sign_in_warning: str | None = None
    # «Ж-15» D3: the «Ж-11b» sentence when the «Оформлення» rows this merge
    # would move start before the actor's floor; also one of `blockers`.
    employment_refusal: str | None = None

    def warnings_for(self, mask: StealthMask) -> list[str]:
        """The warnings as one reader may read them: who marked the pair, masked («Ж-15c»).

        On the way out and not in the plan: the removal's record keeps the name.
        """
        read_as = {
            PAIR_WARNING.format(who=who, when=when): PAIR_WARNING.format(
                who=mask.author(who, marker_id), when=when
            )
            for rule in self.rules
            for who, marker_id, when in rule.pair_marks
        }
        return [read_as.get(warning, warning) for warning in self.warnings]

    @property
    def digest(self) -> str:
        body = {
            "removed": self.removed.id,
            "kept": self.kept.id,
            "rules": {p.key: p.digest_part() for p in self.rules},
            "gains": self.gains,
            "blockers": self.blockers,
            "warnings": self.warnings,
            "marks": self.marks,
            "sign_in": [
                _sign_in_digest(self.removed_sign_in),
                _sign_in_digest(self.kept_sign_in),
            ],
        }
        raw = json.dumps(body, sort_keys=True, ensure_ascii=False, default=str)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()


async def _key_rows(
    db: AsyncSession,
    table: Table,
    column: str,
    worker_id: int,
    uniques: list[tuple[list[str], ColumnElement[bool] | None]],
) -> list[dict[str, Any]]:
    """The rows of one card in one table, with each unique's other columns and predicate."""
    pk = _pk_names(table)
    extra: set[str] = set()
    for cols, _where in uniques:
        extra |= {c for c in cols if c != column}
    selected: list[Any] = [table.c[n] for n in pk]
    selected += [table.c[c] for c in sorted(extra) if c not in pk]
    for i, (_cols, where) in enumerate(uniques):
        flag = case((where, true()), else_=false()) if where is not None else true()
        selected.append(flag.label(f"in_{i}"))
    rows = (await db.execute(select(*selected).where(table.c[column] == worker_id))).mappings()
    out = []
    for row in rows:
        item = dict(row)
        item["_ident"] = tuple(row[n] for n in pk)
        out.append(item)
    return out


def _clashes(
    removed_rows: list[dict[str, Any]],
    kept_rows: list[dict[str, Any]],
    uniques: list[tuple[list[str], ColumnElement[bool] | None]],
    column: str,
    *,
    removed_never_in_scope: bool = False,
) -> list[dict[str, Any]]:
    """The removed card's rows whose key a kept card's row already holds."""
    out = []
    for row in removed_rows:
        for i, (cols, _where) in enumerate(uniques):
            if removed_never_in_scope or not row[f"in_{i}"]:
                continue
            others = [c for c in cols if c != column]
            if any(row[c] is None for c in others):
                continue
            if any(k[f"in_{i}"] and all(k[c] == row[c] for c in others) for k in kept_rows):
                out.append(row)
                break
    return out


def _dates(rows: list[dict[str, Any]]) -> str:
    days: list[str] = []
    for row in rows:
        for key in ("work_date", "day", "date"):
            value = row.get(key)
            if isinstance(value, date):
                days.append(value.strftime("%d.%m.%Y"))
    return ", ".join(sorted(set(days))) or "той самий день"


def _weight(mark: Any) -> tuple[bool, bool]:
    """A3's order: a locked mark first, then a real mark over an untouched prefill."""
    return (mark.locked_at is not None, mark.edited_by_id is not None)


async def _reset_dates(db: AsyncSession, worker_id: int) -> list[date]:
    found = await db.execute(
        select(AttendanceReset.work_date)
        .where(AttendanceReset.worker_id == worker_id)
        .order_by(AttendanceReset.work_date)
    )
    return list(found.scalars().all())


def _day_list(days: list[date]) -> str:
    return ", ".join(d.strftime("%d.%m.%Y") for d in sorted(set(days)))


async def _plan_marks(
    db: AsyncSession, plan: RulePlan, removed_id: int, kept_id: int
) -> list[list[Any]]:
    """MARKS: per shift, the losing mark is voided; the rest of the duplicate's move.

    A duplicate's mark in a shift dated on a day the kept card was reset is
    voided, never moved (A4); otherwise, where both cards are marked in one
    shift, the heavier mark by `_weight` stays and a tie keeps the kept card's
    (A3). Called after the locks: every row read here is held until commit.
    """
    rows = (
        await db.execute(
            select(
                Attendance.id,
                Attendance.worker_id,
                Attendance.shift_id,
                Shift.date,
                Attendance.is_present,
                Attendance.hours,
                Attendance.minutes,
                Attendance.absence_reason,
                Attendance.edited_by_id,
                Attendance.locked_at,
                Attendance.comment,
            )
            .select_from(Attendance)
            .outerjoin(Shift, Shift.id == Attendance.shift_id)
            .where(Attendance.worker_id.in_([removed_id, kept_id]))
            .order_by(Attendance.id)
        )
    ).all()
    kept_reset = set(await _reset_dates(db, kept_id))
    kept_by_shift = {
        r.shift_id: r for r in rows if r.worker_id == kept_id and r.shift_id is not None
    }
    erased: list[date] = []
    for r in rows:
        if r.worker_id != removed_id:
            continue
        plan.count += 1
        if r.date is not None and r.date in kept_reset:
            plan.void.append(r.id)
            erased.append(r.date)
            continue
        twin = kept_by_shift.get(r.shift_id) if r.shift_id is not None else None
        if twin is None:
            plan.move.append((r.id,))
            continue
        if _weight(r) > _weight(twin):
            plan.void.append(twin.id)
            plan.move.append((r.id,))
        else:
            plan.void.append(r.id)
    if erased:
        plan.warnings.append(KEPT_RESET_WARNING.format(dates=_day_list(erased)))
    return [list(_safe(tuple(r))) for r in rows]


async def _plan_pairs(db: AsyncSession, plan: RulePlan, removed_id: int, kept_id: int) -> None:
    """PAIRS: (duplicate, X) becomes (kept, X); the pair of the two cards is a warning."""
    pairs = WorkerDistinctPair
    own = pairs.worker_a_id if plan.key.endswith("worker_a_id") else pairs.worker_b_id
    other = pairs.worker_b_id if own is pairs.worker_a_id else pairs.worker_a_id
    rows = (
        await db.execute(
            select(
                pairs.id,
                other.label("other"),
                pairs.created_by_id,
                pairs.created_by_name,
                pairs.created_at,
            )
            .where(own == removed_id)
            .order_by(pairs.id)
        )
    ).all()
    plan.count = len(rows)
    for row in rows:
        if row.other == kept_id:
            when = row.created_at.strftime("%d.%m.%Y") if row.created_at else "дата невідома"
            who = row.created_by_name or "хтось"
            plan.pair_marks.append((who, row.created_by_id, when))
            plan.warnings.append(PAIR_WARNING.format(who=who, when=when))
            plan.aside.append((row.id,))
            continue
        low, high = sorted((kept_id, int(row.other)))
        standing = (
            await db.execute(
                select(pairs.id).where(pairs.worker_a_id == low, pairs.worker_b_id == high)
            )
        ).scalar_one_or_none()
        (plan.drop if standing is not None else plan.move).append((row.id,))


async def _plan_rule(
    db: AsyncSession,
    key: str,
    rule: Rule,
    removed_id: int,
    kept_id: int,
    *,
    kept_is_trainee: bool = False,
) -> RulePlan:
    table, column = _split(key)
    plan = RulePlan(key=key, rule=rule)
    col = table.c[column]
    if rule.kind == Kind.REPOINT:
        plan.count = int(
            (
                await db.execute(select(func.count()).select_from(table).where(col == removed_id))
            ).scalar_one()
        )
        return plan
    if rule.kind == Kind.MARKS:
        return plan  # built by _plan_marks
    if rule.kind == Kind.PAIRS:
        await _plan_pairs(db, plan, removed_id, kept_id)
        return plan
    if rule.kind == Kind.SET_ASIDE:
        idents = (
            await db.execute(
                select(*(table.c[n] for n in _pk_names(table))).where(col == removed_id)
            )
        ).all()
        plan.aside = [tuple(i) for i in idents]
        plan.count = len(plan.aside)
        if key == "attendance_resets.worker_id" and plan.aside:
            days = await _reset_dates(db, removed_id)
            plan.warnings.append(RESETS_ASIDE_WARNING.format(dates=_day_list(days)))
        return plan
    if rule.kind == Kind.DERIVED:
        rows = (
            await db.execute(
                select(PresenceDay.id, PresenceDay.day).where(PresenceDay.worker_id == removed_id)
            )
        ).all()
        plan.aside = [(r.id,) for r in rows]
        plan.count = len(rows)
        # The days the duplicate's door events fall on, computed or not yet:
        # each becomes the kept card's day once those events are its own.
        event_days = (
            await db.execute(
                select(func.distinct(_kyiv_date_of(DoorEvent.occurred_at))).where(
                    DoorEvent.worker_id == removed_id, DoorEvent.parsed.is_(True)
                )
            )
        ).scalars()
        plan.days = sorted({r.day for r in rows} | {d for d in event_days if d is not None})
        return plan
    uniques = []
    for name in rule.uniques:
        parts = unique_parts(table, name)
        if parts is not None:
            uniques.append(parts)
    removed_rows = await _key_rows(db, table, column, removed_id, uniques)
    plan.count = len(removed_rows)
    if not removed_rows:
        return plan
    if rule.kind == Kind.DROP:
        plan.drop = [r["_ident"] for r in removed_rows]
        return plan
    kept_rows = await _key_rows(db, table, column, kept_id, uniques)
    if rule.kind == Kind.MOVE_KEEP_KEPT:
        clash = _clashes(
            removed_rows,
            kept_rows,
            uniques,
            column,
            removed_never_in_scope=rule.released_by_cleanup,
        )
        clash_ids = {r["_ident"] for r in clash}
        if rule.open_to_trainee_only and not kept_is_trainee:
            # An open trainee question about somebody who is no longer a
            # trainee would ask the tablets about a trial that is over.
            clash_ids |= {r["_ident"] for r in removed_rows if r["in_0"]}
        plan.aside = [r["_ident"] for r in removed_rows if r["_ident"] in clash_ids]
        plan.move = [r["_ident"] for r in removed_rows if r["_ident"] not in clash_ids]
        return plan
    if rule.kind == Kind.FILL_GAP:
        # The scope of «has one» is the first unique's predicate, or the
        # whole table when it has none: one open badge, one first device,
        # any pay-rate row, any «Оформлення» row, the one settings row.
        kept_has = any(k["in_0"] for k in kept_rows) if uniques else bool(kept_rows)
        for r in removed_rows:
            in_scope = r["in_0"] if uniques else True
            (plan.aside if kept_has and in_scope else plan.move).append(r["_ident"])
        return plan
    if rule.kind == Kind.REFUSE_ON_CONFLICT:
        clash = _clashes(removed_rows, kept_rows, uniques, column)
        if clash:
            plan.clashes.append(rule.refusal.format(dates=_dates(clash)))
        plan.move = [r["_ident"] for r in removed_rows]
        return plan
    if rule.kind == Kind.OFFBOARDINGS:
        open_rows = (
            (
                await db.execute(
                    select(Offboarding.id).where(
                        Offboarding.worker_id == removed_id, Offboarding.status == "open"
                    )
                )
            )
            .scalars()
            .all()
        )
        if open_rows:
            plan.clashes.append(
                "Картка-дубль має відкритий лист звільнення: спершу закрийте або скасуйте "
                "його, потім об'єднуйте"
            )
        plan.aside = [r["_ident"] for r in removed_rows]
        return plan
    raise AssertionError(f"no planner for {rule.kind}")  # pragma: no cover


def _manager_rights_gap(removed: Worker, kept: Worker) -> set[str]:
    """Rights the duplicate carries beyond a worker's that the kept card lacks."""
    floor = set(permissions_for_role("worker"))
    return {str(p) for p in set(permissions_for(removed)) - set(permissions_for(kept)) - floor}


def own_card_refusal(actor: Worker, removed: Worker, kept: Worker) -> str | None:
    """«ДЛ-2» M3: the sentence that refuses a merge touching the actor's own card.

    Anybody but «Програміст»: his card on either side is merged by another
    manager (`OWN_CARD`). «Програміст» is exempt — nobody stands above him —
    except as the duplicate, the «ДЛ-1b» rule. The rank guard
    (`assert_can_manage` over both cards) is a separate check and stays.
    """
    if wears_programmer(actor):
        return PROGRAMMER_OWN_DUPLICATE if removed.id == actor.id else None
    if actor.id in (removed.id, kept.id):
        return OWN_CARD
    return None


def plain_people_refusal(actor: Worker, removed: Worker, kept: Worker) -> str | None:
    """«Ж-15» D5: below the office key a merge folds only plain people.

    A merge removes the duplicate's card, which is the archive «Ж-15» D2
    closed by another door, and a merge INTO a card rewrites that person's
    records. So both cards must be plain people (`is_plain_person`) for an
    actor without the key; a key holder is never refused. The facts are the
    caller's to refresh (`refresh_post_facts`) and the rows its to re-read.
    """
    return plain_person_refusal(actor, removed) or plain_person_refusal(actor, kept)


def _card_blockers(removed: Worker, kept: Worker, actor: Worker) -> list[str]:
    blockers: list[str] = []
    if removed.id == FIRST_CREATOR_ID:
        blockers.append("Картку Творця не об'єднують і не видаляють")
    own = own_card_refusal(actor, removed, kept)
    if own:
        blockers.append(own)
    if removed.is_hidden or kept.is_hidden:
        blockers.append("Прихована картка не об'єднується: спершу зніміть з неї приховування")
    if kept.archived_at is not None:
        blockers.append("Картка, що залишається, в архіві: спершу відновіть картку з архіву")
    gap = _manager_rights_gap(removed, kept)
    if gap:
        blockers.append(
            f"Картка-дубль має права керівника, яких немає в картки, що залишається ({len(gap)}): "
            "спершу дайте картці, що залишається, ту саму посаду - або об'єднуйте навпаки"
        )
    return blockers


def _gains(removed: Worker, kept: Worker) -> list[str]:
    """The GAP fields the kept card takes over — never a way to sign in (E1)."""
    return [
        label for name, label in _GAP_FIELDS if getattr(removed, name) and not getattr(kept, name)
    ]


def number_of(worker: Worker) -> str:
    """The number a sentence names a card by: its payroll number, or its id without one."""
    return (worker.unique_code or "").strip() or str(worker.id)


def _gain_lines(removed: Worker, kept: Worker) -> list[str]:
    """E2: what the kept card gains, in sentences; a phone says it becomes a door."""
    lines: list[str] = []
    if removed.phone and not kept.phone:
        lines.append(PHONE_GAIN.format(number=removed.phone, kept=number_of(kept)))
    if removed.email and not kept.email:
        lines.append(EMAIL_GAIN.format(email=removed.email, kept=number_of(kept)))
    return lines


async def sign_in_state(db: AsyncSession, worker: Worker) -> dict[str, Any]:
    """E4: how a card signs in, as booleans and counts — never a chat id, a hash or a cookie.

    `last_seen` is the newest `last_seen_at` among the card's floor sessions,
    home sessions and trusted phones. It moves with every request, so it is
    shown and never part of the digest (`_sign_in_digest`).
    """
    trusted = int(
        (
            await db.execute(
                select(func.count())
                .select_from(WorkerDevice)
                .where(
                    WorkerDevice.worker_id == worker.id,
                    WorkerDevice.trusted_at.isnot(None),
                    WorkerDevice.revoked_at.is_(None),
                )
            )
        ).scalar_one()
    )
    seen = [
        (
            await db.execute(
                select(func.max(WorkerSession.last_seen_at)).where(
                    WorkerSession.worker_id == worker.id
                )
            )
        ).scalar_one_or_none(),
        (
            await db.execute(
                select(func.max(HomeSession.last_seen_at)).where(HomeSession.worker_id == worker.id)
            )
        ).scalar_one_or_none(),
        (
            await db.execute(
                select(func.max(WorkerDevice.last_seen_at)).where(
                    WorkerDevice.worker_id == worker.id,
                    WorkerDevice.trusted_at.isnot(None),
                )
            )
        ).scalar_one_or_none(),
    ]
    moments = [m for m in seen if m is not None]
    return {
        "password": bool(worker.password_hash or worker.pin_code),
        "telegram": bool(worker.tg_chat_id),
        "trusted_phones": trusted,
        "last_seen": _safe(max(moments)) if moments else None,
    }


def _sign_in_words(state: dict[str, Any]) -> list[str]:
    """E5's `{what}`: the ways a card signs in that are set, in a fixed order."""
    words = []
    if state["password"]:
        words.append("пароль")
    if state["telegram"]:
        words.append("Telegram")
    if state["trusted_phones"]:
        words.append("довірений телефон")
    return words


def _sign_in_warning(
    removed: Worker, kept: Worker, removed_state: dict[str, Any], kept_state: dict[str, Any]
) -> str | None:
    """E5: the duplicate signs in and the kept card does not — perhaps the wrong one stays."""
    what = _sign_in_words(removed_state)
    if not what or _sign_in_words(kept_state):
        return None
    return SIGN_IN_WARNING.format(
        dup=number_of(removed), kept=number_of(kept), what=", ".join(what)
    )


def _sign_in_digest(state: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in state.items() if k != "last_seen"}


async def _sign_in_record(db: AsyncSession, worker: Worker) -> dict[str, Any]:
    """E6: what the tombstone keeps of a removed card's sign-in — no hash, no chat id.

    The phones and badges are listed by their plain fields: a badge row «is
    never deleted» by its own docstring, and the tombstone is where that
    record lives once the card is gone.
    """
    phones = (
        await db.execute(
            select(
                WorkerDevice.label,
                WorkerDevice.place,
                WorkerDevice.trusted_by,
                WorkerDevice.created_at,
                WorkerDevice.last_seen_at,
                WorkerDevice.revoked_at,
            )
            .where(WorkerDevice.worker_id == worker.id)
            .order_by(WorkerDevice.id)
        )
    ).all()
    badges = (
        await db.execute(
            select(
                WorkerBadge.issued_at,
                WorkerBadge.issued_by_name,
                WorkerBadge.revoked_at,
                WorkerBadge.revoked_reason,
            )
            .where(WorkerBadge.worker_id == worker.id)
            .order_by(WorkerBadge.id)
        )
    ).all()
    state = await sign_in_state(db, worker)
    return {
        "sign_in": {
            "had_password": state["password"],
            "had_telegram": state["telegram"],
            "trusted_phones": state["trusted_phones"],
            "badges": sum(1 for b in badges if b.revoked_at is None),
        },
        "phones": [{k: _safe(v) for k, v in row._mapping.items()} for row in phones],
        "badges": [{k: _safe(v) for k, v in row._mapping.items()} for row in badges],
    }


def _erased_words(record: dict[str, Any]) -> list[str]:
    """E6: what of the duplicate's sign-in the merge erased, for the journal line."""
    sign_in = record["sign_in"]
    words = []
    if sign_in["had_password"]:
        words.append("пароль")
    if sign_in["had_telegram"]:
        words.append("Telegram")
    if sign_in["trusted_phones"]:
        words.append(f"довірені телефони ({sign_in['trusted_phones']})")
    if sign_in["badges"]:
        words.append("бейдж")
    return words


@asynccontextmanager
async def never_waits(db: AsyncSession) -> AsyncIterator[None]:
    """Run an act that refuses rather than waits, anywhere inside it (P-159 R1).

    `set_config('lock_timeout', …, true)` is `SET LOCAL` with a bound value
    (no raw SQL, `test_sql_surface`): it lasts until the caller's transaction
    ends — the route's commit or rollback — and never reaches the next request
    on a pooled connection. The act runs in a savepoint: a lock it could not
    take in time (55P03, from NOWAIT or from the timeout, in any statement)
    rolls the act back to the savepoint and becomes `BUSY`, nothing written;
    any other refusal unwinds the same way.
    """
    await db.execute(select(func.set_config("lock_timeout", ACT_LOCK_TIMEOUT, True)))
    try:
        async with db.begin_nested():
            yield
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) == LOCK_NOT_AVAILABLE:
            raise ConflictError(BUSY, code="merge_busy") from exc
        raise


async def lock_cards(db: AsyncSession, worker_ids: list[int]) -> list[Worker]:
    """The act's locks, taken at once or not at all (module docstring, «The locks»).

    1. The cards' `workers` rows FOR UPDATE NOWAIT, in id order. This holds
       back a NEW mark for either card — its foreign key takes KEY SHARE on
       the card's row — and a second act on the same card.
    2. Every `attendances` row of those cards FOR UPDATE NOWAIT, in id order.
       This holds back the save of a mark that already exists: an
       `ON CONFLICT DO UPDATE` changes no foreign key, takes no lock on the
       card, and step 1 alone would let it through between the plan and the
       apply.

    A lock that is held elsewhere — a foreman's save in flight — refuses with
    `BUSY`. Both statements run in a savepoint, so the refusal leaves the
    caller's transaction usable and nothing written.
    """
    ordered = sorted(set(worker_ids))
    try:
        async with db.begin_nested():
            cards = (
                (
                    await db.execute(
                        select(Worker)
                        .where(Worker.id.in_(ordered))
                        .order_by(Worker.id)
                        .with_for_update(nowait=True)
                        .execution_options(populate_existing=True)
                    )
                )
                .scalars()
                .all()
            )
            await db.execute(
                select(Attendance.id)
                .where(Attendance.worker_id.in_(ordered))
                .order_by(Attendance.id)
                .with_for_update(nowait=True)
            )
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) == LOCK_NOT_AVAILABLE:
            raise ConflictError(BUSY, code="merge_busy") from exc
        raise
    return list(cards)


async def _load_pair(
    db: AsyncSession, removed_id: int, kept_id: int, viewer: Worker, *, lock: bool
) -> tuple[Worker, Worker]:
    if removed_id == kept_id:
        raise ValidationError(SAME_CARD)
    if lock:
        found = {w.id: w for w in await lock_cards(db, [removed_id, kept_id])}
    else:
        stmt = select(Worker).where(Worker.id.in_([removed_id, kept_id])).order_by(Worker.id)
        found = {
            w.id: w
            for w in (await db.execute(stmt.execution_options(populate_existing=True))).scalars()
        }
    removed, kept = found.get(removed_id), found.get(kept_id)
    if removed is None or kept is None:
        raise NotFoundError(NOT_FOUND)
    # A hidden card is never named to somebody who may not see hidden people:
    # for them it does not exist.
    if (removed.is_hidden or kept.is_hidden) and not sees_hidden(viewer):
        raise NotFoundError(NOT_FOUND)
    return removed, kept


async def claimed_number(db: AsyncSession, worker: Worker) -> str | None:
    """The number this removal keeps out of circulation, or None (A6).

    Claimed only when no OTHER `workers` row holds it — the removed card holds
    it itself until it is deleted.
    """
    number = (worker.unique_code or "").strip()
    if not number:
        return None
    other = (
        await db.execute(
            select(Worker.id).where(Worker.unique_code == number, Worker.id != worker.id)
        )
    ).scalar_one_or_none()
    return None if other is not None else number


async def number_blocker(db: AsyncSession, worker: Worker) -> str | None:
    """A tombstone already claims this number: the refusal with its repair."""
    number = await claimed_number(db, worker)
    if number is None:
        return None
    taken = (
        await db.execute(select(WorkerRemoval.id).where(WorkerRemoval.unique_code == number))
    ).scalar_one_or_none()
    return NUMBER_CLAIMED.format(number=number) if taken is not None else None


async def _is_trainee(db: AsyncSession, worker: Worker) -> bool:
    if not worker.specialization:
        return False
    flag = (
        await db.execute(
            select(Specialization.is_trainee).where(Specialization.code == worker.specialization)
        )
    ).scalar_one_or_none()
    return bool(flag)


async def build_plan(db: AsyncSession, removed: Worker, kept: Worker, actor: Worker) -> MergePlan:
    rules: list[RulePlan] = []
    marks: list[list[Any]] = []
    kept_is_trainee = await _is_trainee(db, kept)
    for key in APPLY_ORDER:
        rule = MERGE_RULES[key]
        plan = await _plan_rule(db, key, rule, removed.id, kept.id, kept_is_trainee=kept_is_trainee)
        if rule.kind == Kind.MARKS:
            marks = await _plan_marks(db, plan, removed.id, kept.id)
        rules.append(plan)
    blockers = _card_blockers(removed, kept, actor)
    plain = plain_people_refusal(actor, removed, kept)
    if plain:
        blockers.append(plain)
    claimed = await number_blocker(db, removed)
    if claimed:
        blockers.append(claimed)
    warnings: list[str] = []
    for p in rules:
        blockers.extend(p.clashes)
        warnings.extend(w for w in p.warnings if w not in warnings)
    employment = await employment_refusal(db, rules, actor, kept.id)
    if employment:
        blockers.append(employment)
    removed_sign_in = await sign_in_state(db, removed)
    kept_sign_in = await sign_in_state(db, kept)
    return MergePlan(
        removed=removed,
        kept=kept,
        rules=rules,
        gains=_gains(removed, kept),
        blockers=blockers,
        marks=marks,
        warnings=warnings,
        removed_sign_in=removed_sign_in,
        kept_sign_in=kept_sign_in,
        sign_in_warning=_sign_in_warning(removed, kept, removed_sign_in, kept_sign_in),
        employment_refusal=employment,
    )


# «Ж-15» D3: the rule keys that carry rows of «Оформлення» history onto the kept
# card. A merge is then a writer of that history like any other, and asks the
# «Ж-11b» floor first; `tests/test_employment_backdate.py` holds this tuple to
# MERGE_RULES, so a new key on the table cannot slip past the floor.
EMPLOYMENT_HISTORY_KEYS: tuple[str, ...] = ("worker_employment_kinds.worker_id",)


async def employment_refusal(
    db: AsyncSession, rules: list[RulePlan], actor: Worker, kept_id: int
) -> str | None:
    """«Ж-15» D3: the «Ж-11b» floor for the «Оформлення» rows this merge would move.

    The rows of the duplicate land on the kept card from their own start dates
    on, so the earliest of them is the first day the merge changes; below full
    authority a day before the floor is refused with the rule's own sentence
    (the run's form: «Це оформлення діє з …»). No row to move, or every row
    inside the window, is never refused; full authority has no floor.

    «Ж-11c» rides along: rows moving onto the actor's OWN kept card change
    their own «Оформлення», which nobody does, full authority included. Only
    «Програміст» can reach this (the own-card refusal stops everybody else
    first), and only when there are rows to move.
    """
    for plan in rules:
        if plan.key not in EMPLOYMENT_HISTORY_KEYS or not plan.move:
            continue
        own = own_employment_refusal(actor, kept_id)
        if own:
            return own
        table, _column = _split(plan.key)
        earliest = (
            await db.execute(
                select(func.min(table.c["valid_from"])).where(_idents_clause(table, plan.move))
            )
        ).scalar_one_or_none()
        refusal = employment_backdate_refusal(actor, earliest, run_started=earliest)
        if refusal:
            return refusal
    return None


def _card(worker: Worker) -> dict[str, Any]:
    return {
        "id": worker.id,
        "full_name": worker.full_name,
        "unique_code": worker.unique_code,
        "specialization": worker.specialization,
        "system_role": worker.system_role,
        "employment_kind": worker.employment_kind,
        "starts_on": _safe(worker.starts_on),
        "archived": worker.archived_at is not None,
        "archive_reason": worker.archive_reason,
    }


def _differs(removed: Worker, kept: Worker) -> list[dict[str, Any]]:
    return [
        {
            "field": name,
            "label": label,
            "removed": _safe(getattr(removed, name)),
            "kept": _safe(getattr(kept, name)),
        }
        for name, label in _DIFF_FIELDS
        if getattr(removed, name) != getattr(kept, name)
    ]


async def preview(db: AsyncSession, removed_id: int, kept_id: int, actor: Worker) -> dict[str, Any]:
    """D7: both cards side by side, a line per table, the blockers, the digest.

    Each card carries `sign_in` (E4: booleans and counts only). `gain_lines`
    are the gains in sentences (E2), `sign_in_note` the fixed sentence under
    the columns, `sign_in_warning` E5's warning or None.
    """
    removed, kept = await _load_pair(db, removed_id, kept_id, actor, lock=False)
    assert_can_manage(actor, removed)
    assert_can_manage(actor, kept)
    # «Ж-15» D5: the plain-person blocker is read from fresh facts, as the act's.
    await refresh_post_facts(db)
    plan = await build_plan(db, removed, kept, actor)
    return {
        "removed": _card(removed) | {"sign_in": plan.removed_sign_in},
        "kept": _card(kept) | {"sign_in": plan.kept_sign_in},
        "differs": _differs(removed, kept),
        "gains": plan.gains,
        "gain_lines": _gain_lines(removed, kept),
        "sign_in_note": SIGN_IN_NOTE.format(kept=number_of(kept)),
        "sign_in_warning": plan.sign_in_warning,
        "tables": [p.line() for p in plan.rules if p.count or p.void],
        "blockers": plan.blockers,
        "warnings": plan.warnings_for(await stealth_mask(db, actor)),
        "kept_archived": kept.archived_at is not None,
        "digest": plan.digest,
    }


# --------------------------------------------------------------------------
# Applying the plan
# --------------------------------------------------------------------------


async def _apply_rule(
    db: AsyncSession, plan: RulePlan, removed_id: int, kept_id: int, actor: Worker
) -> dict[str, Any]:
    """Run one key's share; return what the tombstone keeps of it."""
    table, column = _split(plan.key)
    col = table.c[column]
    kind = plan.rule.kind
    kept_aside: list[dict] = []
    if kind == Kind.REPOINT:
        await db.execute(
            update(table)
            .where(col == removed_id)
            .values({column: kept_id})
            .execution_options(synchronize_session=False)
        )
        return {"moved": plan.count} if plan.count else {}
    if kind == Kind.DROP:
        if plan.drop:
            await db.execute(delete(table).where(_idents_clause(table, plan.drop)))
        return {"dropped": len(plan.drop)} if plan.drop else {}
    if kind == Kind.PAIRS:
        pairs = WorkerDistinctPair
        if plan.aside:
            kept_aside = await _rows_as_json(db, table, plan.aside)
        gone = plan.aside + plan.drop
        if gone:
            await db.execute(delete(table).where(_idents_clause(table, gone)))
        if plan.move:
            other = pairs.worker_b_id if column == "worker_a_id" else pairs.worker_a_id
            # One statement sets both columns, in the normal form of the
            # table's CHECK: the smaller id first.
            await db.execute(
                update(pairs)
                .where(pairs.id.in_([i[0] for i in plan.move]))
                .values(
                    worker_a_id=func.least(kept_id, other),
                    worker_b_id=func.greatest(kept_id, other),
                )
                .execution_options(synchronize_session=False)
            )
        out_pairs: dict[str, Any] = {}
        if plan.move:
            out_pairs["moved"] = len(plan.move)
        if plan.drop:
            out_pairs["dropped"] = len(plan.drop)
        if kept_aside:
            out_pairs["aside"] = kept_aside
        return out_pairs
    if kind == Kind.MARKS:
        if plan.void:
            await void_marks_by_id(db, plan.void, actor, "merge", beside_worker_id=kept_id)
            await db.execute(delete(Attendance).where(Attendance.id.in_(plan.void)))
        if plan.move:
            await db.execute(
                update(Attendance)
                .where(Attendance.id.in_([i[0] for i in plan.move]))
                .values(worker_id=kept_id)
                .execution_options(synchronize_session=False)
            )
        out: dict[str, Any] = {}
        if plan.move:
            out["moved"] = len(plan.move)
        if plan.void:
            out["voided"] = sorted(plan.void)
        return out
    if kind == Kind.OFFBOARDINGS:
        if plan.aside:
            ids = [i[0] for i in plan.aside]
            steps = (
                (
                    await db.execute(
                        select(OffboardingStep.id).where(OffboardingStep.offboarding_id.in_(ids))
                    )
                )
                .scalars()
                .all()
            )
            step_table = Base.metadata.tables["offboarding_steps"]
            kept_aside = await _rows_as_json(db, table, plan.aside)
            step_rows = await _rows_as_json(db, step_table, [(s,) for s in steps])
            await db.execute(delete(OffboardingStep).where(OffboardingStep.offboarding_id.in_(ids)))
            await db.execute(delete(Offboarding).where(Offboarding.id.in_(ids)))
            return {"aside": kept_aside, "steps": step_rows}
        return {}
    # MOVE_KEEP_KEPT, FILL_GAP, REFUSE_ON_CONFLICT: aside rows first, then the move.
    if plan.aside:
        kept_aside = await _rows_as_json(db, table, plan.aside)
        await db.execute(delete(table).where(_idents_clause(table, plan.aside)))
    if plan.move:
        await db.execute(
            update(table)
            .where(col == removed_id, _idents_clause(table, plan.move))
            .values({column: kept_id})
            .execution_options(synchronize_session=False)
        )
    out = {}
    if plan.move:
        out["moved"] = len(plan.move)
    if kept_aside:
        out["aside"] = kept_aside
    return out


async def _fill_card_gaps(db: AsyncSession, removed: Worker, kept: Worker) -> list[str]:
    """The card's GAP fields, phone and e-mail: the kept card takes what it lacks.

    Nothing else of the card moves — above all no way to sign in
    («В-131», E1): the duplicate's password, chat and PINs are deleted with
    its row. The duplicate lets go first and is flushed, because phone and
    e-mail are unique and both rows exist until the end of the merge. Its
    chat anchor is cleared too: the phone row it names is about to be dropped.
    """
    taken: dict[str, Any] = {}
    for name, _label in _GAP_FIELDS:
        value = getattr(removed, name)
        if value and not getattr(kept, name):
            taken[name] = value
    removed.tg_bound_device_id = None
    for name in taken:
        setattr(removed, name, None)
    await db.flush()
    for name, value in taken.items():
        setattr(kept, name, value)
    await db.flush()
    return [label for name, label in _GAP_FIELDS if name in taken]


def _removed_card_record(worker: Worker) -> dict[str, Any]:
    return {name: _safe(getattr(worker, name)) for name in _CARD_FIELDS}


async def _delete_card(db: AsyncSession, worker: Worker) -> None:
    await db.flush()
    worker_id = worker.id
    db.expunge(worker)
    await db.execute(delete(Worker).where(Worker.id == worker_id))


async def merge(
    db: AsyncSession, removed_id: int, kept_id: int, digest: str, actor: Worker
) -> dict[str, Any]:
    """D7: one transaction — refuse, or move everything and delete the duplicate. No commit.

    The whole act runs under `never_waits`: a lock it cannot take within
    `ACT_LOCK_TIMEOUT` refuses with `BUSY` and leaves nothing written.
    """
    async with never_waits(db):
        return await _merge(db, removed_id, kept_id, digest, actor)


async def _merge(
    db: AsyncSession, removed_id: int, kept_id: int, digest: str, actor: Worker
) -> dict[str, Any]:
    removed, kept = await _load_pair(db, removed_id, kept_id, actor, lock=True)
    assert_can_manage(actor, removed)
    assert_can_manage(actor, kept)
    # «ДЛ-2» M3: the sentence itself, before the digest — a stale plan must not
    # hide it behind «Дані змінилися».
    own = own_card_refusal(actor, removed, kept)
    if own:
        raise ConflictError(own, code="merge_own_card")
    # «Ж-15» D5: below the office key only plain people are merged, asked on
    # the rows `_load_pair` re-read under the lock, before the digest.
    await refresh_post_facts(db)
    plain = plain_people_refusal(actor, removed, kept)
    if plain:
        raise ForbiddenError(plain)
    plan = await build_plan(db, removed, kept, actor)
    # «Ж-15» D3: the «Ж-11b» floor in its own words and before the digest, as
    # the own-card sentence above; asked before the first row is written.
    if plan.employment_refusal:
        raise ForbiddenError(plan.employment_refusal)
    if plan.digest != digest:
        raise ConflictError(STALE_PLAN, code="merge_stale")
    if plan.blockers:
        raise ConflictError(
            "Об'єднання неможливе: " + "; ".join(plan.blockers),
            code="merge_blocked",
            extra={"blockers": plan.blockers},
        )

    number = (removed.unique_code or "").strip() or None
    claimed = await claimed_number(db, removed)
    removed_name = str(removed.full_name)
    card_record = _removed_card_record(removed)
    # E6: read before anything ends — the sessions, phones and badges of the
    # card that goes, without a hash.
    sign_in = await _sign_in_record(db, removed)
    shown = f"№ {number}" if number else "без табельного номера"

    # The archive's own cleanup for the card that goes, reused: the live
    # sessions end and the table seat is released (the seat's row then moves
    # as history under `workplace_bindings.worker_id`).
    await revoke_all(db, removed.id, "Картку об'єднано з іншою")
    seat = await release_for_worker(db, removed.id, reason="left")

    gained = await _fill_card_gaps(db, removed, kept)

    tables: dict[str, Any] = {}
    voided = 0
    moved = 0
    for rule_plan in plan.rules:
        result = await _apply_rule(db, rule_plan, removed.id, kept.id, actor)
        if result:
            tables[rule_plan.key] = result
        voided += len(rule_plan.void)
        moved += int(result.get("moved", 0) or 0)

    # A8: the door events are the kept card's now; its days are rebuilt from
    # them by the function that builds them, as a target.
    rebuilt: list[str] = []
    for rule_plan in plan.rules:
        if rule_plan.rule.kind == Kind.DERIVED and rule_plan.days:
            await presence.recompute_days(db, [(kept.id, d) for d in rule_plan.days])
            rebuilt = [d.isoformat() for d in rule_plan.days]

    db.add(
        WorkerRemoval(
            kind="merged",
            removed_worker_id=removed.id,
            unique_code=claimed,
            full_name=removed_name,
            kept_worker_id=kept.id,
            removed_by_id=actor.id,
            removed_by_name=str(actor.full_name or ""),
            plan={
                "number": number,
                "card": card_record,
                "gained": gained,
                "seat": seat,
                "tables": tables,
                "warnings": plan.warnings,
                "presence_days_rebuilt": rebuilt,
            }
            | sign_in,
        )
    )
    sentence = (
        f"Об'єднано з карткою-дублем {shown} ('{removed_name}'): перенесено записів - "
        f"{moved}, скинуто відміток - {voided}."
    )
    if claimed:
        sentence += f" Номер {claimed} більше не видається."
    if gained:
        sentence += " Картка отримала: " + ", ".join(gained).lower() + "."
    erased = _erased_words(sign_in)
    if erased:
        sentence += " " + SIGN_IN_ERASED.format(what=", ".join(erased))
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type="Профіль",
            description=sentence,
            # The kept card: the other one is deleted in this transaction.
            subject_worker_id=kept.id,
        )
    )
    worker_journal.record(
        db,
        worker_id=kept.id,
        actor_name=str(actor.full_name),
        action_type="other",
        details=sentence,
    )
    await _delete_card(db, removed)
    await db.flush()
    return {
        "kept_id": kept.id,
        "removed_code": number,
        "claimed": claimed,
        "moved": moved,
        "voided": voided,
        "gained": gained,
    }


# --------------------------------------------------------------------------
# The empty card (D11)
# --------------------------------------------------------------------------


async def empty_card_holds(db: AsyncSession, worker_id: int) -> list[dict[str, Any]]:
    """What a card holds that a person did — empty means it may be removed."""
    holds: dict[str, int] = defaultdict(int)
    worked = int(
        (
            await db.execute(
                select(func.count())
                .select_from(Attendance)
                .where(
                    Attendance.worker_id == worker_id,
                    Attendance.is_present.is_(True),
                    or_(Attendance.edited_by_id.isnot(None), Attendance.is_auto_self.is_(True)),
                )
            )
        ).scalar_one()
    )
    if worked:
        holds[WORKED_HOURS] += worked
    for key in APPLY_ORDER:
        if key in EMPTY_GOES or key == EMPTY_MARKS:
            continue
        table, column = _split(key)
        where: list[ColumnElement[bool]] = [table.c[column] == worker_id]
        if key == EMPTY_DOOR:
            where.append(table.c["hik_person_id"].isnot(None))
        count = int(
            (await db.execute(select(func.count()).select_from(table).where(*where))).scalar_one()
        )
        if count:
            holds[MERGE_RULES[key].label] += count
    return [{"label": label, "count": count} for label, count in holds.items()]


EMPTY_SAYS = (
    "На картці немає відпрацьованих годин, виробітку, виплат і проходів. "
    "Позначок відсутності: {n} - їх буде скасовано разом із карткою."
)
NOT_EMPTY_SAYS = "Видалити не можна - на картці є: {listed}."


async def empty_preview(db: AsyncSession, worker_id: int, actor: Worker) -> dict[str, Any]:
    """S3's dry run of `remove_empty`: what the card holds, read before the button.

    Reads only, no lock: the act itself locks and checks again. `refusal` is
    the sentence the act would refuse with for a reason other than what the
    card holds (the creator's card, one's own, a hidden one, a number another
    card claims) — then the button is not offered.
    """
    worker = await db.get(Worker, worker_id)
    if worker is None or (worker.is_hidden and not sees_hidden(actor)):
        raise NotFoundError(NOT_FOUND)
    assert_can_manage(actor, worker)
    await refresh_post_facts(db)
    holds = await empty_card_holds(db, worker.id)
    absences = int(
        (
            await db.execute(
                select(func.count())
                .select_from(Attendance)
                .where(Attendance.worker_id == worker.id)
            )
        ).scalar_one()
    )
    refusal: str | None = None
    if worker.id == FIRST_CREATOR_ID:
        refusal = "Картку Творця не видаляють"
    elif worker.id == actor.id:
        refusal = "Власну картку не видаляють"
    elif worker.is_hidden:
        refusal = "Прихована картка не видаляється: спершу зніміть з неї приховування"
    elif plain_person_refusal(actor, worker):
        # «Ж-15» D5: removing a card is the archive by another door.
        refusal = plain_person_refusal(actor, worker)
    elif not holds:
        refusal = await number_blocker(db, worker)
    listed = ", ".join(f"{h['label']} ({h['count']})" for h in holds)
    return {
        "id": worker.id,
        "number": number_of(worker),
        "full_name": str(worker.full_name or ""),
        "archived": worker.archived_at is not None,
        "empty": not holds,
        "holds": holds,
        "absences": absences,
        "says": NOT_EMPTY_SAYS.format(listed=listed) if holds else EMPTY_SAYS.format(n=absences),
        "refusal": refusal,
    }


async def remove_empty(db: AsyncSession, worker_id: int, actor: Worker) -> dict[str, Any]:
    """Remove a card typed by mistake that holds nothing a person did. No commit.

    The card and every mark of it are locked first (`lock_cards`), so a worked
    hour cannot be saved between `empty_card_holds` and the delete; the whole
    act runs under `never_waits`, like the merge.
    """
    async with never_waits(db):
        return await _remove_empty(db, worker_id, actor)


async def _remove_empty(db: AsyncSession, worker_id: int, actor: Worker) -> dict[str, Any]:
    locked = await lock_cards(db, [worker_id])
    worker = locked[0] if locked else None
    if worker is None or (worker.is_hidden and not sees_hidden(actor)):
        raise NotFoundError(NOT_FOUND)
    assert_can_manage(actor, worker)
    if worker.id == FIRST_CREATOR_ID:
        raise ConflictError("Картку Творця не видаляють", code="empty_refused")
    if worker.id == actor.id:
        raise ConflictError("Власну картку не видаляють", code="empty_refused")
    if worker.is_hidden:
        raise ConflictError(
            "Прихована картка не видаляється: спершу зніміть з неї приховування",
            code="empty_refused",
        )
    # «Ж-15» D5: removing a card is the archive by another door; below the
    # office key only a plain person's card goes, read on the locked row.
    await refresh_post_facts(db)
    plain = plain_person_refusal(actor, worker)
    if plain:
        raise ForbiddenError(plain)
    holds = await empty_card_holds(db, worker.id)
    if holds:
        listed = ", ".join(f"{h['label']} ({h['count']})" for h in holds)
        raise ConflictError(
            f"Картку не видалено, бо вона не порожня: {listed}. Якщо це дубль - об'єднайте її "
            "з карткою, що залишається; якщо людина працювала - переведіть її в архів",
            code="empty_refused",
            extra={"holds": holds},
        )
    taken = await number_blocker(db, worker)
    if taken:
        raise ConflictError(taken, code="empty_refused")

    number = (worker.unique_code or "").strip() or None
    claimed = await claimed_number(db, worker)
    shown = f"№ {number}" if number else "без табельного номера"
    name = str(worker.full_name)
    card_record = _removed_card_record(worker)
    sign_in = await _sign_in_record(db, worker)

    marks = (
        (await db.execute(select(Attendance.id).where(Attendance.worker_id == worker.id)))
        .scalars()
        .all()
    )
    if marks:
        await void_marks_by_id(db, list(marks), actor, "empty_card")
        await db.execute(delete(Attendance).where(Attendance.id.in_(marks)))
    door_table, _ = _split(EMPTY_DOOR)
    await db.execute(
        delete(door_table).where(
            door_table.c["worker_id"] == worker.id, door_table.c["hik_person_id"].is_(None)
        )
    )
    await revoke_all(db, worker.id, "Порожню картку видалено")
    seat = await release_for_worker(db, worker.id, reason="left")
    await _close_open_promotion(db, worker, actor)

    db.add(
        WorkerRemoval(
            kind="empty",
            removed_worker_id=worker.id,
            unique_code=claimed,
            full_name=name,
            kept_worker_id=None,
            removed_by_id=actor.id,
            removed_by_name=str(actor.full_name or ""),
            plan={
                "number": number,
                "card": card_record,
                "voided": sorted(marks),
                "seat": seat,
            }
            | sign_in,
        )
    )
    sentence = f"Видалено порожню картку {shown} ('{name}'): скинуто відміток - {len(marks)}."
    if claimed:
        sentence += f" Номер {claimed} більше не видається."
    db.add(AdminActionLog(admin_name=actor.full_name, action_type="Архів", description=sentence))
    worker_journal.record(
        db, worker_id=None, actor_name=str(actor.full_name), action_type="other", details=sentence
    )
    await _delete_card(db, worker)
    await db.flush()
    return {"removed_code": number, "claimed": claimed, "voided": len(marks)}
