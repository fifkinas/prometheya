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
  only the duplicate has moves; where both cards have one, a real mark
  (`edited_by_id` set) beats an untouched prefill, otherwise the kept card's
  stays. The loser is copied to `voided_attendances` beside the kept card
  with reason `merge` and deleted — nothing a foreman wrote is lost.
- `MOVE_KEEP_KEPT` — rows move; where the kept card already holds the same
  key of the named unique index, the duplicate's row is written into the
  tombstone's plan and deleted.
- `FILL_GAP` — the card's attachments (photo, badge, device, settings, pay
  rate, «Оформлення»): taken over only when the kept card has none, so a
  merge never changes the kept card's pay or employment. The same for the
  card's own unique fields: phone, e-mail, Telegram chat, password.
- `REFUSE_ON_CONFLICT` — money and identity a person must decide about:
  both cards paid for one day, both led a shift on one date, both have a
  door identity. A clash is a blocker with the repair; without one the rows
  move.
- `DROP` — sessions and the duplicate's own «different people» pairs: they
  end with the card.
- `OFFBOARDINGS` — the one special case: an open checklist blocks, a
  finished one goes into the tombstone with its steps.

`preview()` builds the plan and its digest; `merge()` locks both cards in id
order, rebuilds the plan, refuses when the digest moved or a blocker stands,
runs the archive's own cleanup (sessions, the table seat), applies the rules
in one fixed order, writes the tombstone (`worker_removals`) and the journal
lines, and deletes the card — one transaction, committed by the caller.

`remove_empty()` is D11: a card typed by mistake, with no twin, removed only
while it holds nothing a person did. Its absence marks and untouched
prefills are copied to `voided_attendances` with reason `empty_card`.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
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
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ConflictError, NotFoundError, ValidationError
from core.role_registry import permissions_for_role
from core.security import permissions_for
from core.sessions import revoke_all
from core.stealth import sees_hidden
from core.timeutils import now_kyiv
from database.models import (
    AdminActionLog,
    Attendance,
    Base,
    Offboarding,
    OffboardingStep,
    Worker,
    WorkerRemoval,
)
from services import worker_journal
from services.admin_archive import _close_open_promotion
from services.admin_authority import assert_can_manage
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
    table seat), so that row never conflicts.
    """

    kind: Kind
    label: str
    uniques: tuple[str, ...] = ()
    refusal: str = ""
    released_by_cleanup: bool = False


def _r(label: str) -> Rule:
    return Rule(Kind.REPOINT, label)


MERGE_RULES: dict[str, Rule] = {
    "attendance_audit.director_id": _r("правки явки (хто правив)"),
    "attendance_history.worker_id": _r("історія явки"),
    "attendance_resets.worker_id": Rule(
        Kind.MOVE_KEEP_KEPT, "скидання явки", ("uq_attendance_resets_worker_date",)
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
        Kind.MOVE_KEEP_KEPT, "дні присутності за дверима", ("uq_presence_days_worker_day",)
    ),
    "print_logs.printed_by_id": _r("друк (хто друкував)"),
    "print_logs.worker_id": _r("надрукований виробіток"),
    "production_order_revisions.changed_by_id": _r("зміни замовлень"),
    "production_order_shipments.shipped_by_id": _r("відвантаження (хто відвантажив)"),
    "production_order_shipments.voided_by_id": _r("відвантаження (хто скасував)"),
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
        Kind.MOVE_KEEP_KEPT, "стажування", ("uq_trainee_promotions_open",)
    ),
    "unit_corrections.corrected_by_id": _r("виправлення одиниць (хто виправив)"),
    "voided_attendances.voided_by_id": _r("скинуті відмітки (хто скинув)"),
    "voided_attendances.worker_id": _r("скинуті відмітки"),
    "warehouses.keeper_worker_id": _r("склади (комірник)"),
    "work_logs.worker_id": _r("виробіток бригадирської книги"),
    "worker_badges.worker_id": Rule(Kind.FILL_GAP, "бейджі", ("uq_worker_badges_open",)),
    "worker_devices.worker_id": Rule(Kind.FILL_GAP, "пристрої", ("uq_worker_devices_one_first",)),
    "worker_distinct_pairs.created_by_id": _r("позначки «Це інша людина» (хто поставив)"),
    "worker_distinct_pairs.worker_a_id": Rule(
        Kind.DROP, "позначки «Це інша людина»", ("uq_worker_distinct_pairs",)
    ),
    "worker_distinct_pairs.worker_b_id": Rule(
        Kind.DROP, "позначки «Це інша людина»", ("uq_worker_distinct_pairs",)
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
        "attendance_history.worker_id",
        "attendance_resets.worker_id",
        "voided_attendances.worker_id",
        "trainee_promotions.worker_id",
        "worker_requests.worker_id",
        "workplace_bindings.worker_id",
    }
)
# Marks: absence marks and untouched prefills go (voided first); a present
# mark somebody saved is a worked hour and refuses. Door identity: a row never
# synced to the door goes; a synced one is a door identity and refuses.
EMPTY_MARKS = "attendances.worker_id"
EMPTY_DOOR = "hik_persons.worker_id"
WORKED_HOURS = "відпрацьовані години"

STALE_PLAN = "Дані змінилися — перегляньте ще раз"
NOT_FOUND = "Співробітника не знайдено"
SAME_CARD = "Картку не можна об'єднати саму з собою"

# Columns never copied into a tombstone's plan: credentials and binaries.
_SECRET_MARKERS = ("hash", "token", "secret", "password", "pin", "jti", "payload", "chat_id")

# The removed card's own fields the tombstone keeps — no credential among them.
_CARD_FIELDS = (
    "id",
    "full_name",
    "unique_code",
    "system_role",
    "specialization",
    "employment_kind",
    "employed_since",
    "starts_on",
    "archived_at",
    "archive_reason",
)

# The card's own unique fields a merge fills when the kept card has none. The
# Telegram chat is the fourth, handled by name in `_fill_card_gaps`.
_GAP_FIELDS: tuple[tuple[str, str], ...] = (
    ("phone", "Телефон"),
    ("email", "Пошта"),
    ("password_hash", "Пароль"),
)
TELEGRAM = "Telegram"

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

    def digest_part(self) -> dict[str, Any]:
        part: dict[str, Any] = {"count": self.count}
        if self.rule.kind != Kind.REPOINT:
            part |= {
                "move": sorted(map(list, self.move)),
                "aside": sorted(map(list, self.aside)),
                "void": sorted(self.void),
                "drop": sorted(map(list, self.drop)),
                "clashes": sorted(self.clashes),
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

    @property
    def digest(self) -> str:
        body = {
            "removed": self.removed.id,
            "kept": self.kept.id,
            "rules": {p.key: p.digest_part() for p in self.rules},
            "gains": self.gains,
            "blockers": self.blockers,
            "marks": self.marks,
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


async def _plan_marks(
    db: AsyncSession, plan: RulePlan, removed_id: int, kept_id: int
) -> list[list[Any]]:
    """MARKS: per shift, the losing mark is voided; the rest of the duplicate's move."""
    rows = (
        await db.execute(
            select(
                Attendance.id,
                Attendance.worker_id,
                Attendance.shift_id,
                Attendance.is_present,
                Attendance.hours,
                Attendance.minutes,
                Attendance.absence_reason,
                Attendance.edited_by_id,
                Attendance.comment,
            )
            .where(Attendance.worker_id.in_([removed_id, kept_id]))
            .order_by(Attendance.id)
        )
    ).all()
    kept_by_shift = {
        r.shift_id: r for r in rows if r.worker_id == kept_id and r.shift_id is not None
    }
    for r in rows:
        if r.worker_id != removed_id:
            continue
        plan.count += 1
        twin = kept_by_shift.get(r.shift_id) if r.shift_id is not None else None
        if twin is None:
            plan.move.append((r.id,))
            continue
        # A real mark beats an untouched prefill; otherwise the kept card's stays.
        if r.edited_by_id is not None and twin.edited_by_id is None:
            plan.void.append(twin.id)
            plan.move.append((r.id,))
        else:
            plan.void.append(r.id)
    return [list(_safe(tuple(r))) for r in rows]


async def _plan_rule(
    db: AsyncSession, key: str, rule: Rule, removed_id: int, kept_id: int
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


def _card_blockers(removed: Worker, kept: Worker, actor: Worker) -> list[str]:
    blockers: list[str] = []
    if removed.id == FIRST_CREATOR_ID:
        blockers.append("Картку Творця не об'єднують і не видаляють")
    if removed.id == actor.id:
        blockers.append("Власну картку не об'єднують і не видаляють: це робить інший програміст")
    if removed.is_hidden or kept.is_hidden:
        blockers.append("Прихована картка не об'єднується: спершу зніміть з неї приховування")
    if kept.archived_at is not None:
        blockers.append("Картка, що залишається, в архіві: спершу відновіть картку з архіву")
    gap = _manager_rights_gap(removed, kept)
    if gap:
        blockers.append(
            f"Картка-дубль має права керівника, яких немає в картки, що залишається ({len(gap)}): "
            "спершу дайте картці, що залишається, ту саму посаду — або об'єднуйте навпаки"
        )
    return blockers


def _gains(removed: Worker, kept: Worker) -> list[str]:
    gains = [
        label for name, label in _GAP_FIELDS if getattr(removed, name) and not getattr(kept, name)
    ]
    if removed.tg_chat_id and not kept.tg_chat_id:
        gains.append(TELEGRAM)
    return gains


async def _load_pair(
    db: AsyncSession, removed_id: int, kept_id: int, viewer: Worker, *, lock: bool
) -> tuple[Worker, Worker]:
    if removed_id == kept_id:
        raise ValidationError(SAME_CARD)
    stmt = select(Worker).where(Worker.id.in_([removed_id, kept_id])).order_by(Worker.id)
    if lock:
        # Both rows in id order, so two merges of the same pair queue instead
        # of deadlocking; FOR UPDATE also holds back a mark written for either
        # card (its foreign key takes KEY SHARE on the row) until we commit.
        stmt = stmt.with_for_update()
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


async def build_plan(db: AsyncSession, removed: Worker, kept: Worker, actor: Worker) -> MergePlan:
    rules: list[RulePlan] = []
    marks: list[list[Any]] = []
    for key in APPLY_ORDER:
        rule = MERGE_RULES[key]
        plan = await _plan_rule(db, key, rule, removed.id, kept.id)
        if rule.kind == Kind.MARKS:
            marks = await _plan_marks(db, plan, removed.id, kept.id)
        rules.append(plan)
    blockers = _card_blockers(removed, kept, actor)
    for p in rules:
        blockers.extend(p.clashes)
    return MergePlan(
        removed=removed,
        kept=kept,
        rules=rules,
        gains=_gains(removed, kept),
        blockers=blockers,
        marks=marks,
    )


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
    """D7: both cards side by side, a line per table, the blockers, the digest."""
    removed, kept = await _load_pair(db, removed_id, kept_id, actor, lock=False)
    assert_can_manage(actor, removed)
    assert_can_manage(actor, kept)
    plan = await build_plan(db, removed, kept, actor)
    return {
        "removed": _card(removed),
        "kept": _card(kept),
        "differs": _differs(removed, kept),
        "gains": plan.gains,
        "tables": [p.line() for p in plan.rules if p.count or p.void],
        "blockers": plan.blockers,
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
    """The card's own unique fields: the kept card takes what it lacks.

    The duplicate lets go first and is flushed, because phone and e-mail are
    unique and both rows exist until the end of the merge. The chat is read
    and written by attribute, not through the field table: a bind always
    stamps `tg_bound_at` beside it (`tests/test_chat_bind_stamp.py`).
    """
    taken: dict[str, Any] = {}
    for name, _label in _GAP_FIELDS:
        value = getattr(removed, name)
        if value and not getattr(kept, name):
            taken[name] = value
    chat = removed.tg_chat_id if removed.tg_chat_id and not kept.tg_chat_id else None
    # The duplicate's device is about to move or go: its chat binding stays
    # with neither card's device.
    removed.tg_bound_device_id = None
    for name in taken:
        setattr(removed, name, None)
    if chat is not None:
        removed.tg_chat_id = None
    removed.tg_bound_at = None
    await db.flush()
    if "phone" in taken:
        kept.phone = taken["phone"]
    if "email" in taken:
        kept.email = taken["email"]
    if "password_hash" in taken:
        kept.password_hash = taken["password_hash"]
    if chat is not None:
        kept.tg_chat_id = chat
        kept.tg_bound_at = now_kyiv()
    await db.flush()
    gained = [label for name, label in _GAP_FIELDS if name in taken]
    if chat is not None:
        gained.append(TELEGRAM)
    return gained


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
    """D7: one transaction — refuse, or move everything and delete the duplicate. No commit."""
    removed, kept = await _load_pair(db, removed_id, kept_id, actor, lock=True)
    assert_can_manage(actor, removed)
    assert_can_manage(actor, kept)
    plan = await build_plan(db, removed, kept, actor)
    if plan.digest != digest:
        raise ConflictError(STALE_PLAN, code="merge_stale")
    if plan.blockers:
        raise ConflictError(
            "Об'єднання неможливе: " + "; ".join(plan.blockers),
            code="merge_blocked",
            extra={"blockers": plan.blockers},
        )

    removed_code = str(removed.unique_code or f"id{removed.id}")
    removed_name = str(removed.full_name)
    card_record = _removed_card_record(removed)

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

    db.add(
        WorkerRemoval(
            kind="merged",
            removed_worker_id=removed.id,
            unique_code=removed_code,
            full_name=removed_name,
            kept_worker_id=kept.id,
            removed_by_id=actor.id,
            removed_by_name=str(actor.full_name or ""),
            plan={
                "card": card_record,
                "gained": gained,
                "seat": seat,
                "tables": tables,
            },
        )
    )
    sentence = (
        f"Об'єднано з карткою-дублем № {removed_code} ('{removed_name}'): перенесено записів — "
        f"{moved}, скинуто відміток — {voided}. Номер {removed_code} більше не видається."
    )
    if gained:
        sentence += " Картка отримала: " + ", ".join(gained).lower() + "."
    db.add(AdminActionLog(admin_name=actor.full_name, action_type="Профіль", description=sentence))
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
        "removed_code": removed_code,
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


async def remove_empty(db: AsyncSession, worker_id: int, actor: Worker) -> dict[str, Any]:
    """Remove a card typed by mistake that holds nothing a person did. No commit."""
    worker = (
        await db.execute(
            select(Worker)
            .where(Worker.id == worker_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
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
    holds = await empty_card_holds(db, worker.id)
    if holds:
        listed = ", ".join(f"{h['label']} ({h['count']})" for h in holds)
        raise ConflictError(
            f"Картку не видалено, бо вона не порожня: {listed}. Якщо це дубль — об'єднайте її "
            "з карткою, що залишається; якщо людина працювала — переведіть її в архів",
            code="empty_refused",
            extra={"holds": holds},
        )

    code = str(worker.unique_code or f"id{worker.id}")
    name = str(worker.full_name)
    card_record = _removed_card_record(worker)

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
            unique_code=code,
            full_name=name,
            kept_worker_id=None,
            removed_by_id=actor.id,
            removed_by_name=str(actor.full_name or ""),
            plan={"card": card_record, "voided": sorted(marks), "seat": seat},
        )
    )
    sentence = (
        f"Видалено порожню картку № {code} ('{name}'): скинуто відміток — {len(marks)}. "
        f"Номер {code} більше не видається."
    )
    db.add(AdminActionLog(admin_name=actor.full_name, action_type="Архів", description=sentence))
    worker_journal.record(
        db, worker_id=None, actor_name=str(actor.full_name), action_type="other", details=sentence
    )
    await _delete_card(db, worker)
    await db.flush()
    return {"removed_code": code, "voided": len(marks)}
