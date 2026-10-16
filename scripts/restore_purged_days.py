"""Brings back the days the nightly purge deleted, from one old backup copy («Ш-2»).

    docker cp prometheya_db_backup_2026-09-16_04-00.sql.enc prometheya_backend:/tmp/
    docker compose cp scripts/restore_purged_days.py backend:/app/
    docker compose exec -T -w /app backend python restore_purged_days.py \\
        /tmp/prometheya_db_backup_2026-09-16_04-00.sql.enc
    docker compose exec -T -w /app backend python restore_purged_days.py \\
        /tmp/prometheya_db_backup_2026-09-16_04-00.sql.enc --apply

Until «Ш-1» (16.10.2026) the 03:00 job deleted every EXPORTED shift older than
sixty days together with its attendances and work logs (`attendance_audit`
went with the attendances by ON DELETE CASCADE; `material_transactions` only
lost the link, ON DELETE SET NULL), and the 03:35 job deleted
`attendance_history` and `worker_journal` rows older than sixty days. Every
Drive copy dated 16.09–26.09.2026 still holds those rows. This script decrypts
one such copy with the container's own BACKUP_ENCRYPTION_KEY, restores it into
the scratch database the nightly restore check uses (`prometheya_restore_check`,
dropped again in `finally` with the plaintext), and copies into the live
database exactly what the purge took -- nothing else:

  * `shifts` absent live whose status in the copy is `exported`. Any other
    absent shift (a draft, a closed one) is reported and never copied.
  * `attendances`, `work_logs` of those shifts, absent live. A row absent live
    whose shift IS live was removed by its author (the foreman's draft edits)
    and is reported, never copied.
  * `attendance_audit` of the attendances being restored, absent live.
  * `attendance_history`, `worker_journal` absent live AND older than the live
    table's oldest row -- the purge's edge. An absent row newer than that edge
    did not go to the purge; it is reported, never copied.
  * `material_transactions`: nothing is written. The run counts the live rows
    whose link is NULL while the copy's row of the same id points at a shift
    being restored -- the owner decides about them later.

Columns are copied by the intersection of the copy's and the live table's
names, so a copy older or newer than the live schema both work: a live column
the copy lacks takes its server default, and a live NOT NULL column without a
default that the copy lacks stops the run (values are not invented). Original
ids are kept and sequences are not touched. A row whose foreign key points at
a row absent live (a worker deleted before «Ш-3», a shift skipped for that
reason) is skipped and listed by id; a row that would collide with a live row
on a unique key is skipped and listed the same way. Nothing is updated and
nothing is deleted.

Before anything is planned the copy's foreign keys to `shifts.id` and
`attendances.id` are listed. A table there that this script does not know
stops the run: a table added later that also cascaded must not be skipped
silently.

Without `--apply` the run reads and prints what it would copy. With it, the
same rows are written in ONE transaction (shifts, attendances, work logs, the
audit, then the two journals) with one «Система» line in the action journal;
any database error rolls the whole of it back.

Exit 0 on success, including «nothing to restore»; 1 on a refusal. The
owner's steps around it are in docs/backups.md, in the section
«Restoring days a purge removed (Ш-2)».
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse
from zoneinfo import ZoneInfo

TAG = "[Ш-2]"
ACTOR = "Скрипт «Ш-2»"
JOURNAL = "Система"
KYIV = ZoneInfo("Europe/Kyiv")

# The order rows are written in: a child after its parent.
ORDER = (
    "shifts",
    "attendances",
    "work_logs",
    "attendance_audit",
    "attendance_history",
    "worker_journal",
)
SHIFT_CHILDREN = ("attendances", "work_logs")
JOURNAL_TABLES = ("attendance_history", "worker_journal")

# Every foreign key to shifts.id / attendances.id this script accounts for:
# the three it restores and the one whose lost link it counts.
KNOWN_REFERENCES = frozenset(
    {
        ("attendances", "shift_id", "shifts"),
        ("work_logs", "shift_id", "shifts"),
        ("material_transactions", "shift_id", "shifts"),
        ("attendance_audit", "attendance_id", "attendances"),
    }
)

TITLES = {
    "shifts": "Зміни",
    "attendances": "Відмітки явки",
    "work_logs": "Виробіток",
    "attendance_audit": "Аудит явки",
    "attendance_history": "Історія явки",
    "worker_journal": "Журнал працівника",
}
COUNTED = {
    "shifts": "змін",
    "attendances": "відміток явки",
    "work_logs": "рядків виробітку",
    "attendance_audit": "записів аудиту явки",
    "attendance_history": "записів історії явки",
    "worker_journal": "записів журналу працівника",
}
REPORTED = {
    "shifts": "відсутні в робочій базі, але не вивантажені (не з чистки)",
    "attendances": "відсутні в робочій базі, але їхня зміна там є (прибрав автор)",
    "work_logs": "відсутні в робочій базі, але їхня зміна там є (прибрав автор)",
    "attendance_audit": "відсутні в робочій базі, але їхньої відмітки немає серед відновлених",
    "attendance_history": "відсутні в робочій базі, але новіші за її найстаріший запис",
    "worker_journal": "відсутні в робочій базі, але новіші за її найстаріший запис",
}

INSERT_CHUNK = 500


def _backend_dir() -> Path:
    """Backend/ in a checkout, /app in the image — the check_backup_restore.py rule."""
    here = Path(__file__).resolve().parent
    for candidate in (here.parent / "Backend", here.parent, Path("/app")):
        if (candidate / "services" / "scheduler_service.py").is_file():
            return candidate
    sys.exit("Backend/ not found -- run this from the repo root or the backend container")


class RefusedError(Exception):
    """A reason to write nothing. The message is the Ukrainian line the owner reads."""


@dataclass
class Column:
    name: str
    not_null: bool
    has_default: bool
    generated: bool
    identity_always: bool


@dataclass
class TablePlan:
    table: str
    columns: list[str] = field(default_factory=list)
    rows: list[dict[str, Any]] = field(default_factory=list)
    days: list[date] = field(default_factory=list)
    # reason -> ids of copy rows that were purge victims but cannot be written
    skipped: dict[str, list[int]] = field(default_factory=dict)
    # ids absent live that did not go to the purge
    reported: list[int] = field(default_factory=list)
    defaulted: list[str] = field(default_factory=list)
    ignored: list[str] = field(default_factory=list)
    overriding: bool = False

    @property
    def ids(self) -> set[int]:
        return {row["id"] for row in self.rows}


@dataclass
class Plan:
    tables: dict[str, TablePlan]
    lost_links: int = 0
    edges: dict[str, datetime | None] = field(default_factory=dict)

    @property
    def total(self) -> int:
        return sum(len(t.rows) for t in self.tables.values())


# --------------------------------------------------------------------------- catalog


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


async def _scalar_rows(conn, sql: str, **params) -> list[Any]:
    from sqlalchemy import text

    return list((await conn.execute(text(sql), params)).scalars().all())


async def _columns(conn, table: str) -> dict[str, Column]:
    from sqlalchemy import text

    res = await conn.execute(
        text(
            "SELECT a.attname, a.attnotnull, a.atthasdef, a.attgenerated, a.attidentity "
            "FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relname = :t AND c.relkind = 'r' "
            "AND a.attnum > 0 AND NOT a.attisdropped ORDER BY a.attnum"
        ),
        {"t": table},
    )
    return {
        name: Column(
            name=name,
            not_null=bool(not_null),
            has_default=bool(has_default) or identity in ("a", "d"),
            generated=bool(generated),
            identity_always=identity == "a",
        )
        for name, not_null, has_default, generated, identity in res.all()
    }


async def _foreign_keys(conn, table: str) -> list[tuple[str, str, str]]:
    """(column, referenced table, referenced column) of every FK on `table`."""
    from sqlalchemy import text

    res = await conn.execute(
        text(
            "SELECT con.conname, array_length(con.conkey, 1), att.attname, ref.relname, "
            "ratt.attname FROM pg_constraint con "
            "JOIN pg_class c ON c.oid = con.conrelid "
            "JOIN pg_namespace ns ON ns.oid = c.relnamespace "
            "JOIN pg_class ref ON ref.oid = con.confrelid "
            "JOIN pg_attribute att ON att.attrelid = con.conrelid AND att.attnum = con.conkey[1] "
            "JOIN pg_attribute ratt ON ratt.attrelid = con.confrelid "
            "AND ratt.attnum = con.confkey[1] "
            "WHERE con.contype = 'f' AND ns.nspname = 'public' AND c.relname = :t"
        ),
        {"t": table},
    )
    keys = []
    for name, width, column, ref_table, ref_column in res.all():
        if width != 1:
            raise RefusedError(
                f"У робочій таблиці {table} складений зовнішній ключ {name} — скрипт "
                "перевіряє лише прості. Нічого не записано."
            )
        keys.append((column, ref_table, ref_column))
    return keys


async def _unique_keys(conn, table: str) -> list[list[str]]:
    """Column lists of the plain unique indexes on `table`, the primary key aside."""
    from sqlalchemy import text

    res = await conn.execute(
        text(
            "SELECT array_agg(a.attname ORDER BY k.ord) FROM pg_index i "
            "JOIN pg_class c ON c.oid = i.indrelid "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "CROSS JOIN LATERAL unnest(i.indkey) WITH ORDINALITY AS k(attnum, ord) "
            "JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = k.attnum "
            "WHERE n.nspname = 'public' AND c.relname = :t AND i.indisunique "
            "AND NOT i.indisprimary AND i.indpred IS NULL AND i.indexprs IS NULL "
            "GROUP BY i.indexrelid"
        ),
        {"t": table},
    )
    return [list(cols) for (cols,) in res.all()]


async def unknown_references(copy) -> list[str]:
    """FKs in the copy to shifts.id / attendances.id that KNOWN_REFERENCES does not cover.

    Read from pg_catalog rather than information_schema: the latter shows a
    constraint only to a role that owns its table, and a guard that can go
    blind is the failure this one exists to prevent.
    """
    from sqlalchemy import text

    res = await copy.execute(
        text(
            "SELECT c.relname, att.attname, ref.relname FROM pg_constraint con "
            "JOIN pg_class c ON c.oid = con.conrelid "
            "JOIN pg_namespace ns ON ns.oid = c.relnamespace "
            "JOIN pg_class ref ON ref.oid = con.confrelid "
            "JOIN pg_attribute att ON att.attrelid = con.conrelid "
            "AND att.attnum = ANY(con.conkey) "
            "WHERE con.contype = 'f' AND ns.nspname = 'public' "
            "AND ref.relname IN ('shifts', 'attendances') ORDER BY 1, 2"
        )
    )
    return [
        f"{table}.{column} → {ref}.id"
        for table, column, ref in res.all()
        if (table, column, ref) not in KNOWN_REFERENCES
    ]


async def _table_exists(conn, table: str) -> bool:
    return bool(
        await _scalar_rows(
            conn,
            "SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relname = :t AND c.relkind = 'r'",
            t=table,
        )
    )


# --------------------------------------------------------------------------- planning


async def _copy_rows(copy, table: str) -> list[dict[str, Any]]:
    sql = f"SELECT * FROM {_q(table)} ORDER BY id"  # noqa: S608 -- catalog names
    return [dict(row) for row in (await copy.execute(_text(sql))).mappings().all()]


async def _live_ids(live, table: str) -> set[int]:
    return set(await _scalar_rows(live, f"SELECT id FROM {_q(table)}"))  # noqa: S608


async def _shape(copy, live, plan: TablePlan) -> None:
    """The columns to write: the intersection, minus what the database computes."""
    copy_cols = await _columns(copy, plan.table)
    live_cols = await _columns(live, plan.table)
    for col in live_cols.values():
        if col.name in copy_cols or col.generated:
            continue
        if col.not_null and not col.has_default:
            raise RefusedError(
                f"У робочій таблиці {plan.table} є обов’язковий стовпець {col.name} без "
                "типового значення, а в копії його немає. Нічого не записано: значення "
                "не вигадуються."
            )
        plan.defaulted.append(col.name)
    plan.columns = [
        name for name, col in live_cols.items() if name in copy_cols and not col.generated
    ]
    plan.ignored = [name for name in copy_cols if name not in live_cols]
    plan.overriding = any(live_cols[name].identity_always for name in plan.columns)


async def _drop_unwritable(live, plan: TablePlan, pending: dict[str, set[int]]) -> None:
    """Skips a row whose FK points at nothing live, or whose unique key a live row holds.

    `pending` is what this run restores before the table at hand: a work log
    may point at a shift that comes back a moment earlier in the same
    transaction.
    """
    for column, ref_table, ref_column in await _foreign_keys(live, plan.table):
        if column not in plan.columns:
            continue
        values = {row[column] for row in plan.rows if row[column] is not None}
        if not values:
            continue
        sql = (
            f"SELECT {_q(ref_column)} FROM {_q(ref_table)} "  # noqa: S608 -- catalog names
            f"WHERE {_q(ref_column)} = ANY(:v)"
        )
        found = set(await _scalar_rows(live, sql, v=list(values)))
        if ref_column == "id":
            found |= pending.get(ref_table, set())
        missing = values - found
        if not missing:
            continue
        shown = ", ".join(f"#{v}" if isinstance(v, int) else str(v) for v in sorted(missing))
        reason = f"{column} вказує на {ref_table}.{ref_column} {shown}, якого немає в робочій базі"
        gone = [row["id"] for row in plan.rows if row[column] in missing]
        plan.skipped.setdefault(reason, []).extend(gone)
        plan.rows = [row for row in plan.rows if row[column] not in missing]

    for key in await _unique_keys(live, plan.table):
        if not plan.rows or any(col not in plan.columns for col in key):
            continue
        cols = ", ".join(_q(c) for c in key)
        live_res = await live.execute(_text(f"SELECT {cols} FROM {_q(plan.table)}"))  # noqa: S608
        taken = {tuple(r) for r in live_res.all()}
        clash = [
            row["id"]
            for row in plan.rows
            if all(row[c] is not None for c in key) and tuple(row[c] for c in key) in taken
        ]
        if clash:
            reason = f"у робочій базі вже є рядок з тими самими ({', '.join(key)})"
            plan.skipped.setdefault(reason, []).extend(clash)
            dropped = set(clash)
            plan.rows = [row for row in plan.rows if row["id"] not in dropped]


def _text(sql: str):
    from sqlalchemy import text

    return text(sql)


def _kyiv_day(value: Any) -> date | None:
    if isinstance(value, datetime):
        return (value.astimezone(KYIV) if value.tzinfo else value).date()
    if isinstance(value, date):
        return value
    return None


async def plan_restore(copy, live) -> Plan:
    """What would be copied from `copy` (the scratch database) into `live`. Reads only."""
    for table in ORDER:
        if not await _table_exists(copy, table):
            raise RefusedError(f"У копії немає таблиці {table}. Нічого не записано.")
        if not await _table_exists(live, table):
            raise RefusedError(f"У робочій базі немає таблиці {table}. Нічого не записано.")

    unknown = await unknown_references(copy)
    if unknown:
        raise RefusedError(
            "У копії є таблиці, що посилаються на зміни або відмітки явки, яких скрипт не "
            f"знає: {', '.join(unknown)}. Їхні рядки теж могли зникнути разом зі змінами. "
            "Нічого не записано: спершу їх треба додати до скрипта «Ш-2»."
        )

    plan = Plan(tables={table: TablePlan(table) for table in ORDER})
    pending: dict[str, set[int]] = {}
    shift_day: dict[int, date] = {}

    # Shifts: absent live and exported in the copy.
    shifts = plan.tables["shifts"]
    await _shape(copy, live, shifts)
    live_ids = await _live_ids(live, "shifts")
    for row in await _copy_rows(copy, "shifts"):
        if row["id"] in live_ids:
            continue
        if row.get("status") == "exported":
            shifts.rows.append(row)
        else:
            shifts.reported.append(row["id"])
    # A child of a purged shift is a purge victim even when its shift cannot be
    # written: it is then skipped (and listed), not reported as an author's removal.
    victims = {"shifts": shifts.ids}
    await _drop_unwritable(live, shifts, pending)
    pending["shifts"] = shifts.ids
    for row in shifts.rows:
        shift_day[row["id"]] = row["date"]
    shifts.days = [row["date"] for row in shifts.rows]

    # Attendances and work logs of those shifts.
    attendance_day: dict[int, date] = {}
    for table in SHIFT_CHILDREN:
        child = plan.tables[table]
        await _shape(copy, live, child)
        live_ids = await _live_ids(live, table)
        for row in await _copy_rows(copy, table):
            if row["id"] in live_ids:
                continue
            if row["shift_id"] in victims["shifts"]:
                child.rows.append(row)
            else:
                child.reported.append(row["id"])
        victims[table] = child.ids
        await _drop_unwritable(live, child, pending)
        pending[table] = child.ids
        child.days = [shift_day[row["shift_id"]] for row in child.rows]
        if table == "attendances":
            attendance_day = {row["id"]: shift_day[row["shift_id"]] for row in child.rows}

    # The audit of the attendances coming back.
    audit = plan.tables["attendance_audit"]
    await _shape(copy, live, audit)
    live_ids = await _live_ids(live, "attendance_audit")
    for row in await _copy_rows(copy, "attendance_audit"):
        if row["id"] in live_ids:
            continue
        if row["attendance_id"] in victims["attendances"]:
            audit.rows.append(row)
        else:
            audit.reported.append(row["id"])
    await _drop_unwritable(live, audit, pending)
    audit.days = [attendance_day[row["attendance_id"]] for row in audit.rows]

    # The two journals: absent live and older than the live table's oldest row.
    for table in JOURNAL_TABLES:
        journal = plan.tables[table]
        await _shape(copy, live, journal)
        edges = await _scalar_rows(live, f"SELECT min(created_at) FROM {_q(table)}")  # noqa: S608
        edge = edges[0] if edges else None
        plan.edges[table] = edge
        live_ids = await _live_ids(live, table)
        for row in await _copy_rows(copy, table):
            if row["id"] in live_ids:
                continue
            created = row.get("created_at")
            if edge is not None and created is not None and created < edge:
                journal.rows.append(row)
            else:
                journal.reported.append(row["id"])
        await _drop_unwritable(live, journal, pending)
        journal.days = [d for d in (_kyiv_day(r.get("created_at")) for r in journal.rows) if d]

    # The warehouse kept its rows and lost the link; count, never write.
    if pending["shifts"] and await _table_exists(copy, "material_transactions"):
        pointing = await _scalar_rows(
            copy,
            "SELECT id FROM material_transactions WHERE shift_id = ANY(:s)",
            s=list(pending["shifts"]),
        )
        if pointing and await _table_exists(live, "material_transactions"):
            unlinked = await _scalar_rows(
                live,
                "SELECT count(*) FROM material_transactions "
                "WHERE shift_id IS NULL AND id = ANY(:ids)",
                ids=pointing,
            )
            plan.lost_links = int(unlinked[0])
    return plan


# --------------------------------------------------------------------------- writing


def _bindable(value: Any) -> Any:
    if isinstance(value, dict):
        from psycopg.types.json import Jsonb

        return Jsonb(value)
    return value


async def apply_plan(plan: Plan, live, copy_label: str) -> None:
    """Writes the plan into `live` in one transaction with one journal line, or nothing."""
    from database.models import AdminActionLog

    if plan.total == 0:
        return
    try:
        for table in ORDER:
            tp = plan.tables[table]
            if not tp.rows:
                continue
            names = ", ".join(_q(c) for c in tp.columns)
            params = ", ".join(f":p{i}" for i in range(len(tp.columns)))
            overriding = " OVERRIDING SYSTEM VALUE" if tp.overriding else ""
            sql = _text(
                f"INSERT INTO {_q(table)} ({names}){overriding} VALUES ({params})"  # noqa: S608
            )
            for start in range(0, len(tp.rows), INSERT_CHUNK):
                chunk = tp.rows[start : start + INSERT_CHUNK]
                await live.execute(
                    sql,
                    [
                        {f"p{i}": _bindable(row[c]) for i, c in enumerate(tp.columns)}
                        for row in chunk
                    ],
                )
        live.add(
            AdminActionLog(
                admin_name=ACTOR, action_type=JOURNAL, description=journal_line(plan, copy_label)
            )
        )
        await live.commit()
    except Exception as exc:
        await live.rollback()
        first = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
        raise RefusedError(f"Запис не вдався, нічого не записано: {first[:300]}") from exc


# --------------------------------------------------------------------------- report


def _day(d: date) -> str:
    return d.strftime("%d.%m.%Y")


def _ids(ids: list[int], limit: int = 50) -> str:
    shown = ", ".join(f"#{i}" for i in sorted(ids)[:limit])
    return shown + (f" і ще {len(ids) - limit}" if len(ids) > limit else "")


def copy_date(path: str) -> str:
    """«16.09.2026» from the night job's file name, or the name itself."""
    name = Path(path).name
    found = re.search(r"(\d{4})-(\d{2})-(\d{2})", name)
    return f"{found[3]}.{found[2]}.{found[1]}" if found else name


def journal_line(plan: Plan, copy_label: str) -> str:
    parts = [f"{len(plan.tables[t].rows)} {COUNTED[t]}" for t in ORDER]
    return f"Відновлено з копії від {copy_label}: " + ", ".join(parts)


def report_lines(plan: Plan, apply: bool) -> list[str]:
    verb = "скопійовано" if apply else "до копіювання"
    lines = []
    for table in ORDER:
        tp = plan.tables[table]
        span = ""
        if tp.days:
            first, last = min(tp.days), max(tp.days)
            span = (
                f" (день {_day(first)})"
                if first == last
                else f" (дні {_day(first)} – {_day(last)})"
            )
        skipped = sum(len(v) for v in tp.skipped.values())
        lines.append(
            f"{TAG} {TITLES[table]}: {verb} {len(tp.rows)}{span}; пропущено {skipped}; "
            f"{REPORTED[table]}: {len(tp.reported)} — не копіюються."
        )
        for reason, ids in tp.skipped.items():
            lines.append(f"{TAG}   пропущено {_ids(ids)}: {reason}")
        if table == "shifts" and tp.reported:
            lines.append(f"{TAG}   не з чистки: {_ids(tp.reported)}")
        if tp.defaulted:
            lines.append(
                f"{TAG}   стовпці, яких немає в копії, беруть типове значення: "
                f"{', '.join(tp.defaulted)}"
            )
        if tp.ignored:
            lines.append(
                f"{TAG}   стовпці копії, яких немає в робочій базі, не переносяться: "
                f"{', '.join(tp.ignored)}"
            )
        if table in JOURNAL_TABLES:
            edge = plan.edges.get(table)
            if edge is None:
                lines.append(
                    f"{TAG}   у робочій базі ця таблиця порожня — межу чистки не видно, "
                    "тому нічого з неї не копіюється."
                )
            else:
                lines.append(f"{TAG}   межа чистки: найстаріший запис від {_day(_kyiv_day(edge))}")
    lines.append(
        f"{TAG} Склад: рядків руху матеріалів, що втратили зв’язок із відновленою зміною: "
        f"{plan.lost_links} — не змінюються, рішення за власником."
    )
    return lines


# --------------------------------------------------------------------------- the run


def _db_name(url: str) -> str:
    return (urlparse(url).path or "/").lstrip("/")


def plaintext_path() -> Path:
    """Where the decrypted dump lives for the length of a run. Not the night job's path."""
    from services.backup_job import RESTORE_CHECK_DB

    return Path(tempfile.gettempdir()) / f"{RESTORE_CHECK_DB}_sh2.sql"


@asynccontextmanager
async def scratch_copy(
    enc_path: str, key: str, backup_url: str, live_url: str
) -> AsyncIterator[str]:
    """Restores the copy into the scratch database as the night check does; yields its URL.

    The helpers are the night job's own. Unlike the job it never drops a
    scratch database it did not create: one that already exists means the
    04:00 / 18:10 job may be checking its copy right now.
    """
    from sqlalchemy.engine import make_url

    from core.backup_crypto import BackupCryptoError, decrypt_file
    from services.backup_job import RESTORE_CHECK_DB, _pg_conn_args, _pg_dbname, _run

    parsed = urlparse(backup_url.replace("+psycopg", "").replace("+asyncpg", ""))
    if RESTORE_CHECK_DB in (_pg_dbname(parsed), _db_name(live_url)):
        raise RefusedError(
            f"Перевірочна база не може збігатися з робочою ({RESTORE_CHECK_DB}). "
            "Відновлення скасовано."
        )
    env = {**os.environ}
    if parsed.password:
        env["PGPASSWORD"] = unquote(parsed.password)

    plain = plaintext_path()
    created = False
    try:
        try:
            await asyncio.to_thread(decrypt_file, enc_path, str(plain), key)
        except (BackupCryptoError, OSError) as exc:
            raise RefusedError(
                f"Копію не вдалося розшифрувати ключем цього сервера: {exc}. Нічого не записано."
            ) from exc

        code, _, err = await _run(["createdb", *_pg_conn_args(parsed), RESTORE_CHECK_DB], env)
        if code != 0:
            raise RefusedError(
                f"Не вдалося створити перевірочну базу: {err.strip()[:200]}. Якщо вона вже є — "
                "можливо, саме йде нічний бекап; запустіть пізніше."
            )
        created = True
        code, _, err = await _run(
            [
                "psql",
                *_pg_conn_args(parsed),
                "-d",
                RESTORE_CHECK_DB,
                "-q",
                "-v",
                "ON_ERROR_STOP=1",
                "-f",
                str(plain),
            ],
            env,
        )
        if code != 0:
            last = err.strip().splitlines()[-1] if err.strip() else "?"
            raise RefusedError(f"Копія не відновлюється: {last[:300]}")

        url = make_url(backup_url).set(database=RESTORE_CHECK_DB)
        if url.drivername in ("postgresql", "postgresql+psycopg2"):
            url = url.set(drivername="postgresql+psycopg")
        yield url.render_as_string(hide_password=False)
    finally:
        if created:
            code, _, err = await _run(
                ["dropdb", *_pg_conn_args(parsed), "--if-exists", RESTORE_CHECK_DB], env
            )
            if code != 0:
                print(
                    f"{TAG} Перевірочну базу не вдалося видалити: {err.strip()[:200]}. "
                    "Її прибере наступний нічний бекап."
                )
        plain.unlink(missing_ok=True)


async def run(enc_path: str, apply: bool, *, key: str | None = None, live=None) -> int:
    """The whole run. `live` is a session to write through; by default the app's own."""
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from services.backup_job import BACKUP_ENCRYPTION_KEY, backup_database_url

    key = key if key is not None else BACKUP_ENCRYPTION_KEY
    try:
        if not key:
            raise RefusedError(
                "BACKUP_ENCRYPTION_KEY не задано. Відновлення скасовано: без ключа копію "
                "не розшифрувати."
            )
        if not Path(enc_path).is_file():
            raise RefusedError(f"Файл копії не знайдено: {enc_path}")
        live_url = os.getenv("DATABASE_URL") or ""
        backup_url = backup_database_url() or live_url
        label = copy_date(enc_path)

        async with scratch_copy(enc_path, key, backup_url, live_url) as copy_url:
            print(f"{TAG} Копію від {label} відновлено в перевірочну базу.")
            engine = create_async_engine(copy_url, poolclass=NullPool)
            try:
                async with engine.connect() as copy:
                    if live is not None:
                        plan = await _plan_and_write(copy, live, apply, label)
                    else:
                        from database.config import AsyncSessionLocal

                        async with AsyncSessionLocal() as session:
                            plan = await _plan_and_write(copy, session, apply, label)
            finally:
                await engine.dispose()
    except RefusedError as refusal:
        print(f"{TAG} {refusal}")
        return 1

    for line in report_lines(plan, apply):
        print(line)
    if plan.total == 0:
        print(f"{TAG} Відновлювати нічого: усе, що забрала чистка, уже в робочій базі.")
    elif apply:
        print(f"{TAG} Записано одним проходом; у журналі дій: «{journal_line(plan, label)}».")
    if not apply:
        print("Сухий прогін: нічого не записано. Для запису — --apply")
    return 0


async def _plan_and_write(copy, live, apply: bool, label: str) -> Plan:
    plan = await plan_restore(copy, live)
    if apply:
        await apply_plan(plan, live, label)
    return plan


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("copy", help="the .sql.enc file inside the container, e.g. /tmp/...enc")
    parser.add_argument("--apply", action="store_true", help="write; without it the run only reads")
    args = parser.parse_args()
    sys.path.insert(0, str(_backend_dir()))
    sys.exit(asyncio.run(run(args.copy, args.apply)))


if __name__ == "__main__":
    main()
