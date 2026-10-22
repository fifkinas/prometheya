"""«Ш-2»: the days the purge deleted come back from an old copy (`scripts/restore_purged_days.py`).

The script is a production write the owner runs by hand, so what is pinned
here is exactly what it may copy: an exported shift absent live with its
attendances, work logs and audit rows; journal rows older than the live
table's oldest row. Everything else absent live — a draft, a line its author
removed, a journal row newer than the edge — is reported and never copied; a
row pointing at a worker who is gone is skipped and listed.

Two real databases: the suite's own, through the rolled-back `db` session (the
live side), and a «copy» database built from the same models in the same
server (`pmt_sh2_copy`, from a template created once per module). The copy is
seeded by mirroring live rows into it and then deleting the victims live —
which is precisely what the 03:00 and 03:35 jobs did. Its foreign keys
outside the restored tables are dropped, so mirroring a worker needs no
dictionaries and a pg_dump of it restores under ON_ERROR_STOP.

The end-to-end tests (pg_dump → encrypt → the script's whole run → the scratch
database and the plaintext gone) need the client tools of the server's major
version, as the backend image has; elsewhere they skip.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import unquote, urlparse
from zoneinfo import ZoneInfo

import pytest
import pytest_asyncio
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool
from stock_helpers import default_warehouse_id

from core.backup_crypto import encrypt_file
from core.timeutils import today_kyiv
from database.config import ASYNC_DB_URL, Base
from database.models import (
    AdminActionLog,
    Attendance,
    AttendanceAudit,
    AttendanceHistory,
    Material,
    MaterialTransaction,
    Shift,
    WorkerJournalEntry,
    WorkLog,
)

pytestmark = pytest.mark.asyncio

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "restore_purged_days.py"
COPY_DB = "pmt_sh2_copy"
TEMPLATE_DB = "pmt_sh2_template"
KEY = "sh2-test-passphrase-" + "0" * 16
KYIV = ZoneInfo("Europe/Kyiv")
KEPT_FKS = (
    "shifts",
    "attendances",
    "work_logs",
    "attendance_audit",
    "attendance_history",
    "worker_journal",
    "material_transactions",
)


def _script():
    if not SCRIPT.is_file():
        pytest.skip("scripts/ is not beside Backend/ here (the image carries Backend only)")
    spec = importlib.util.spec_from_file_location("restore_purged_days", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Registered before it runs: its dataclasses resolve their annotations
    # through sys.modules.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _url(database: str):
    return make_url(ASYNC_DB_URL).set(database=database)


def _admin_engine():
    return create_engine(_url(make_url(ASYNC_DB_URL).database), isolation_level="AUTOCOMMIT")


@pytest.fixture(scope="module")
def template_db():
    """The current models in an empty database, built once; FKs outside the restore dropped."""
    admin = _admin_engine()
    with admin.connect() as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS {COPY_DB}"))
        conn.execute(text(f"DROP DATABASE IF EXISTS {TEMPLATE_DB}"))
        conn.execute(text(f"CREATE DATABASE {TEMPLATE_DB}"))
    engine = create_engine(_url(TEMPLATE_DB), poolclass=NullPool)
    kept = ", ".join(f"'{t}'" for t in KEPT_FKS)
    with engine.begin() as conn:
        Base.metadata.create_all(conn)
        conn.execute(
            text(
                "DO $$ DECLARE r record; BEGIN "  # noqa: S608 — KEPT_FKS are this module's constants
                "FOR r IN SELECT con.conname, c.relname FROM pg_constraint con "
                "JOIN pg_class c ON c.oid = con.conrelid "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                f"WHERE con.contype = 'f' AND n.nspname = 'public' AND c.relname NOT IN ({kept}) "
                "LOOP EXECUTE format('ALTER TABLE %I DROP CONSTRAINT %I', r.relname, r.conname); "
                "END LOOP; END $$"
            )
        )
    engine.dispose()
    yield TEMPLATE_DB
    with admin.connect() as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS {COPY_DB}"))
        conn.execute(text(f"DROP DATABASE IF EXISTS {TEMPLATE_DB}"))
    admin.dispose()


@pytest.fixture
def copy_db(template_db):
    admin = _admin_engine()
    with admin.connect() as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS {COPY_DB}"))
        conn.execute(text(f"CREATE DATABASE {COPY_DB} TEMPLATE {template_db}"))
    yield COPY_DB
    with admin.connect() as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS {COPY_DB} WITH (FORCE)"))
    admin.dispose()


@pytest_asyncio.fixture
async def copy(copy_db):
    engine = create_async_engine(_url(copy_db), poolclass=NullPool)
    async with engine.connect() as conn:
        yield conn
    await engine.dispose()


async def _mirror(module, db, copy, table: str, ids) -> None:
    """Live rows into the copy, by the columns both have."""
    copy_cols = await module._columns(copy, table)
    rows = (
        await db.execute(
            text(f'SELECT * FROM "{table}" WHERE id = ANY(:ids)'),  # noqa: S608 — our tables
            {"ids": list(ids)},
        )
    ).mappings()
    for row in rows.all():
        cols = [c for c in row if c in copy_cols and not copy_cols[c].generated]
        names = ", ".join(f'"{c}"' for c in cols)
        params = ", ".join(f":{c}" for c in cols)
        await copy.execute(
            text(f'INSERT INTO "{table}" ({names}) VALUES ({params})'),  # noqa: S608
            {c: row[c] for c in cols},
        )


def _at(day: str) -> datetime:
    return datetime.fromisoformat(day).replace(tzinfo=KYIV)


async def _the_plant(module, db, copy, make_worker, *, tweak_copy=None):
    """A copy taken before the purge, and the live database after it.

    The copy holds: an exported shift the purge took (two marks, one by a
    worker deleted since; a work log; an audit row per mark), a draft absent
    live, a live shift whose work log its author removed, journal rows on both
    sides of the live edge, and one warehouse row that lost its link.
    """
    foreman = await make_worker("worker")
    worker = await make_worker("worker")
    gone = await make_worker("worker")
    day = today_kyiv() - timedelta(days=90)

    purged = Shift(foreman_id=foreman.id, date=day, status="exported")
    draft = Shift(foreman_id=foreman.id, date=day + timedelta(days=1), status="draft")
    kept = Shift(foreman_id=foreman.id, date=day + timedelta(days=2), status="exported")
    db.add_all([purged, draft, kept])
    await db.flush()

    mark = Attendance(shift_id=purged.id, worker_id=worker.id, hours=8, minutes=30)
    mark_gone = Attendance(shift_id=purged.id, worker_id=gone.id, hours=9)
    mark_draft = Attendance(shift_id=draft.id, worker_id=worker.id)
    mark_kept = Attendance(shift_id=kept.id, worker_id=worker.id)
    db.add_all([mark, mark_gone, mark_draft, mark_kept])
    await db.flush()

    log = WorkLog(shift_id=purged.id, worker_id=worker.id, task_type="solder", amount=12)
    log_removed = WorkLog(shift_id=kept.id, worker_id=worker.id, task_type="solder", amount=3)
    db.add_all([log, log_removed])
    await db.flush()

    audit = AttendanceAudit(attendance_id=mark.id, old_is_present=False, new_is_present=True)
    audit_gone = AttendanceAudit(attendance_id=mark_gone.id, old_hours=8, new_hours=9)
    db.add_all([audit, audit_gone])

    def history(worker_id, created):
        return AttendanceHistory(
            worker_id=worker_id,
            work_date=day,
            actor_name="Бригадир",
            action="override",
            details="9 год",
            created_at=_at(created),
        )

    def entry(worker_id, created):
        return WorkerJournalEntry(
            worker_id=worker_id,
            actor_name="Директор",
            action_type="other",
            details="запис",
            created_at=_at(created),
        )

    h_edge, h_old, h_new, h_gone = (
        history(worker.id, "2020-03-01T10:00"),
        history(worker.id, "2020-01-01T10:00"),
        history(worker.id, "2020-06-01T10:00"),
        history(gone.id, "2019-12-01T10:00"),
    )
    j_edge, j_old, j_new, j_gone = (
        entry(worker.id, "2020-03-01T10:00"),
        entry(worker.id, "2020-01-15T10:00"),
        entry(worker.id, "2020-06-01T10:00"),
        entry(gone.id, "2019-12-01T10:00"),
    )
    material = Material(name=f"Мідь {uuid.uuid4().hex[:6]}", unit="кг")
    db.add_all([h_edge, h_old, h_new, h_gone, j_edge, j_old, j_new, j_gone, material])
    await db.flush()
    spend = MaterialTransaction(
        material_id=material.id,
        warehouse_id=await default_warehouse_id(db),
        amount=Decimal("1"),
        tx_type="OUT",
        shift_id=purged.id,
        actor_name="Комірник",
    )
    db.add(spend)
    await db.flush()

    if tweak_copy is not None:
        await tweak_copy(copy)
    for table, ids in (
        ("workers", [foreman.id, worker.id, gone.id]),
        ("warehouses", [spend.warehouse_id]),
        ("materials", [material.id]),
        ("shifts", [purged.id, draft.id, kept.id]),
        ("attendances", [mark.id, mark_gone.id, mark_draft.id, mark_kept.id]),
        ("work_logs", [log.id, log_removed.id]),
        ("attendance_audit", [audit.id, audit_gone.id]),
        ("attendance_history", [h_edge.id, h_old.id, h_new.id, h_gone.id]),
        ("worker_journal", [j_edge.id, j_old.id, j_new.id, j_gone.id]),
        ("material_transactions", [spend.id]),
    ):
        await _mirror(module, db, copy, table, ids)
    await copy.commit()

    # The purge, and what the authors removed by hand.
    ids = {
        "purged": purged.id,
        "draft": draft.id,
        "kept": kept.id,
        "mark": mark.id,
        "mark_gone": mark_gone.id,
        "mark_draft": mark_draft.id,
        "log": log.id,
        "log_removed": log_removed.id,
        "audit": audit.id,
        "audit_gone": audit_gone.id,
        "h_old": h_old.id,
        "h_new": h_new.id,
        "h_gone": h_gone.id,
        "j_old": j_old.id,
        "j_new": j_new.id,
        "j_gone": j_gone.id,
        "spend": spend.id,
        "gone": gone.id,
    }
    for sql in (
        "DELETE FROM shifts WHERE id IN (:purged, :draft)",
        "DELETE FROM work_logs WHERE id = :log_removed",
        "DELETE FROM attendance_history WHERE id IN (:h_old, :h_new, :h_gone)",
        "DELETE FROM worker_journal WHERE id IN (:j_old, :j_new, :j_gone)",
        "DELETE FROM workers WHERE id = :gone",
    ):
        await db.execute(text(sql), ids)
    await db.commit()
    db.expunge_all()
    return ids


async def _count(db, model, ids) -> int:
    return (
        await db.execute(select(func.count()).select_from(model).where(model.id.in_(ids)))
    ).scalar_one()


async def _journal_lines(db) -> list[str]:
    res = await db.execute(
        select(AdminActionLog.description).where(AdminActionLog.admin_name == "Скрипт «Ш-2»")
    )
    return list(res.scalars().all())


async def test_an_exported_shift_comes_back_with_its_marks_logs_and_audit(db, copy, make_worker):
    module = _script()

    async def a_column_the_copy_never_had(conn):
        # The copy is older than the live schema: `minutes` came later and
        # takes its default; the copy also has a column the live one dropped.
        await conn.execute(text("ALTER TABLE attendances DROP COLUMN minutes"))
        await conn.execute(text("ALTER TABLE shifts ADD COLUMN legacy_note text"))

    ids = await _the_plant(module, db, copy, make_worker, tweak_copy=a_column_the_copy_never_had)

    plan = await module.plan_restore(copy, db)
    assert plan.tables["shifts"].ids == {ids["purged"]}
    assert plan.tables["shifts"].reported == [ids["draft"]]
    assert plan.tables["shifts"].ignored == ["legacy_note"]
    assert plan.tables["attendances"].ids == {ids["mark"]}
    assert "minutes" in plan.tables["attendances"].defaulted
    assert [ids["mark_gone"]] in plan.tables["attendances"].skipped.values()
    assert plan.tables["work_logs"].ids == {ids["log"]}
    assert plan.tables["work_logs"].reported == [ids["log_removed"]]
    assert plan.tables["attendance_audit"].ids == {ids["audit"]}
    assert [ids["audit_gone"]] in plan.tables["attendance_audit"].skipped.values()
    assert plan.lost_links == 1

    await module.apply_plan(plan, db, "16.09.2026")

    shift = await db.get(Shift, ids["purged"])
    assert shift is not None and shift.status == "exported"
    assert await db.get(Shift, ids["draft"]) is None
    restored = await db.get(Attendance, ids["mark"])
    assert restored is not None and restored.hours == 8 and restored.minutes == 0
    assert await db.get(Attendance, ids["mark_gone"]) is None
    assert await _count(db, WorkLog, [ids["log"]]) == 1
    assert await _count(db, WorkLog, [ids["log_removed"]]) == 0
    assert await _count(db, AttendanceAudit, [ids["audit"]]) == 1
    assert await _count(db, AttendanceAudit, [ids["audit_gone"]]) == 0
    # The warehouse row is reported, never written.
    spend = await db.get(MaterialTransaction, ids["spend"])
    assert spend is not None and spend.shift_id is None
    assert await _journal_lines(db) == [
        "Відновлено з копії від 16.09.2026: 1 змін, 1 відміток явки, 1 рядків виробітку, "
        "1 записів аудиту явки, 1 записів історії явки, 1 записів журналу працівника"
    ]


async def test_journal_rows_older_than_the_live_edge_come_back_newer_ones_are_reported(
    db, copy, make_worker
):
    module = _script()
    ids = await _the_plant(module, db, copy, make_worker)

    plan = await module.plan_restore(copy, db)
    for table, prefix in (("attendance_history", "h"), ("worker_journal", "j")):
        tp = plan.tables[table]
        assert tp.ids == {ids[f"{prefix}_old"]}, table
        assert tp.reported == [ids[f"{prefix}_new"]], table
        assert [ids[f"{prefix}_gone"]] in tp.skipped.values(), table
        assert plan.edges[table] == _at("2020-03-01T10:00")

    await module.apply_plan(plan, db, "16.09.2026")
    assert await _count(db, AttendanceHistory, [ids["h_old"]]) == 1
    assert await _count(db, AttendanceHistory, [ids["h_new"], ids["h_gone"]]) == 0
    assert await _count(db, WorkerJournalEntry, [ids["j_old"]]) == 1
    assert await _count(db, WorkerJournalEntry, [ids["j_new"], ids["j_gone"]]) == 0

    lines = module.report_lines(plan, apply=False)
    assert any(
        f"пропущено #{ids['mark_gone']}: worker_id вказує на workers.id #{ids['gone']}" in line
        for line in lines
    )
    assert all("<ПІБ>" not in line for line in lines)


async def test_the_plan_writes_nothing_and_a_second_apply_restores_nothing(db, copy, make_worker):
    module = _script()
    ids = await _the_plant(module, db, copy, make_worker)

    plan = await module.plan_restore(copy, db)
    assert plan.total == 6
    assert await db.get(Shift, ids["purged"]) is None
    assert await _count(db, AttendanceHistory, [ids["h_old"]]) == 0
    assert await _journal_lines(db) == []

    await module.apply_plan(plan, db, "16.09.2026")
    again = await module.plan_restore(copy, db)
    assert again.total == 0
    await module.apply_plan(again, db, "16.09.2026")
    assert len(await _journal_lines(db)) == 1


async def test_a_live_row_on_the_same_unique_key_makes_the_copy_row_skip(db, copy, make_worker):
    module = _script()
    ids = await _the_plant(module, db, copy, make_worker)
    purged = (
        await copy.execute(
            text("SELECT foreman_id, date FROM shifts WHERE id = :i"), {"i": ids["purged"]}
        )
    ).one()
    db.add(Shift(foreman_id=purged.foreman_id, date=purged.date, status="draft"))
    await db.commit()

    plan = await module.plan_restore(copy, db)
    assert plan.tables["shifts"].rows == []
    assert [ids["purged"]] in plan.tables["shifts"].skipped.values()
    # Its marks and logs follow it: the shift they point at does not come back.
    assert plan.tables["attendances"].rows == []
    assert plan.tables["work_logs"].rows == []


async def test_a_live_required_column_the_copy_lacks_stops_the_run(db, copy, make_worker):
    module = _script()

    async def no_task_type(conn):
        await conn.execute(text("ALTER TABLE work_logs DROP COLUMN task_type"))

    await _the_plant(module, db, copy, make_worker, tweak_copy=no_task_type)
    with pytest.raises(module.RefusedError, match="task_type"):
        await module.plan_restore(copy, db)


async def test_an_unknown_table_pointing_at_shifts_stops_the_run(db, copy, make_worker):
    module = _script()

    async def a_table_this_script_does_not_know(conn):
        await conn.execute(
            text(
                "CREATE TABLE shift_notes (id serial PRIMARY KEY, "
                "shift_id integer REFERENCES shifts(id) ON DELETE CASCADE)"
            )
        )

    await _the_plant(module, db, copy, make_worker, tweak_copy=a_table_this_script_does_not_know)
    with pytest.raises(module.RefusedError, match=r"shift_notes\.shift_id"):
        await module.plan_restore(copy, db)


# --------------------------------------------------------------------------- the whole run


async def test_a_missing_key_is_a_refusal(tmp_path, capsys):
    module = _script()
    enc = tmp_path / "prometheya_db_backup_2026-09-16_04-00.sql.enc"
    enc.write_bytes(b"x")
    assert await module.run(str(enc), apply=False, key="") == 1
    assert "BACKUP_ENCRYPTION_KEY не задано" in capsys.readouterr().out


async def test_a_wrong_key_refuses_and_leaves_no_plaintext(tmp_path, capsys):
    module = _script()
    plain = tmp_path / "dump.sql"
    plain.write_text("SELECT 1;\n")
    enc = tmp_path / "prometheya_db_backup_2026-09-16_04-00.sql.enc"
    encrypt_file(str(plain), str(enc), KEY)

    assert await module.run(str(enc), apply=False, key="another-passphrase-" + "1" * 16) == 1
    assert "не вдалося розшифрувати" in capsys.readouterr().out
    assert not module.plaintext_path().exists()
    assert not await _database_exists("prometheya_restore_check")


async def test_the_scratch_database_is_never_the_live_one(tmp_path, monkeypatch, capsys):
    module = _script()
    from services import backup_job

    monkeypatch.setattr(backup_job, "RESTORE_CHECK_DB", make_url(ASYNC_DB_URL).database)
    enc = tmp_path / "copy.sql.enc"
    enc.write_bytes(b"x")
    assert await module.run(str(enc), apply=False, key=KEY) == 1
    assert "не може збігатися" in capsys.readouterr().out


async def _database_exists(name: str) -> bool:
    engine = create_async_engine(ASYNC_DB_URL, poolclass=NullPool)
    async with engine.connect() as conn:
        found = (
            await conn.execute(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": name})
        ).first()
    await engine.dispose()
    return found is not None


def _client_tools_match_the_server() -> bool:
    if not (shutil.which("pg_dump") and shutil.which("psql") and shutil.which("createdb")):
        return False
    out = subprocess.run(
        ["pg_dump", "--version"],  # noqa: S607 — the client on PATH, as the job uses it
        capture_output=True,
        text=True,
    ).stdout
    engine = create_engine(_url(make_url(ASYNC_DB_URL).database), poolclass=NullPool)
    with engine.connect() as conn:
        server = int(conn.execute(text("SHOW server_version_num")).scalar_one()) // 10000
    engine.dispose()
    return f"PostgreSQL) {server}." in out


def _dump_and_encrypt(tmp_path: Path) -> Path:
    from services.backup_job import build_pg_dump_command

    if not _client_tools_match_the_server():
        pytest.skip("pg_dump / psql of the server's major version are not installed here")
    parsed = urlparse(
        str(_url(COPY_DB).render_as_string(hide_password=False)).replace("+psycopg", "")
    )
    env = {**os.environ}
    if parsed.password:
        env["PGPASSWORD"] = unquote(parsed.password)
    plain = tmp_path / "copy.sql"
    subprocess.run(build_pg_dump_command(parsed, str(plain)), env=env, check=True)  # noqa: S603
    enc = tmp_path / "prometheya_db_backup_2026-09-16_04-00.sql.enc"
    encrypt_file(str(plain), str(enc), KEY)
    plain.unlink()
    return enc


async def test_the_whole_run_restores_and_leaves_no_scratch_database(
    db, copy, make_worker, tmp_path, capsys
):
    module = _script()
    ids = await _the_plant(module, db, copy, make_worker)
    enc = _dump_and_encrypt(tmp_path)

    assert await module.run(str(enc), apply=False, key=KEY, live=db) == 0
    out = capsys.readouterr().out
    assert "Сухий прогін: нічого не записано. Для запису — --apply" in out
    assert "Зміни: до копіювання 1" in out
    assert await db.get(Shift, ids["purged"]) is None
    assert not module.plaintext_path().exists()
    assert not await _database_exists("prometheya_restore_check")

    assert await module.run(str(enc), apply=True, key=KEY, live=db) == 0
    out = capsys.readouterr().out
    assert "Зміни: скопійовано 1" in out and "Сухий прогін" not in out
    assert await db.get(Shift, ids["purged"]) is not None
    assert await _journal_lines(db) == [
        "Відновлено з копії від 16.09.2026: 1 змін, 1 відміток явки, 1 рядків виробітку, "
        "1 записів аудиту явки, 1 записів історії явки, 1 записів журналу працівника"
    ]
    assert not module.plaintext_path().exists()
    assert not await _database_exists("prometheya_restore_check")

    assert await module.run(str(enc), apply=True, key=KEY, live=db) == 0
    assert "Відновлювати нічого" in capsys.readouterr().out
    assert len(await _journal_lines(db)) == 1


async def test_a_refusal_after_the_restore_still_drops_the_scratch_database(
    db, copy, make_worker, tmp_path, capsys
):
    module = _script()

    async def a_table_this_script_does_not_know(conn):
        await conn.execute(
            text(
                "CREATE TABLE shift_notes (id serial PRIMARY KEY, shift_id integer REFERENCES shifts(id))"
            )
        )

    ids = await _the_plant(
        module, db, copy, make_worker, tweak_copy=a_table_this_script_does_not_know
    )
    enc = _dump_and_encrypt(tmp_path)

    assert await module.run(str(enc), apply=True, key=KEY, live=db) == 1
    assert "shift_notes.shift_id" in capsys.readouterr().out
    assert await db.get(Shift, ids["purged"]) is None
    assert not module.plaintext_path().exists()
    assert not await _database_exists("prometheya_restore_check")
