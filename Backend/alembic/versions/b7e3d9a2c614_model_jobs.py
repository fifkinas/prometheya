"""A large 3D model on its way to a card: the jobs table, and `catalog_media.status` gone

Revision ID: b7e3d9a2c614
Revises: a8d3f1c6e529
Create Date: 2026-10-04

«Р-25», designed 03.10.2026 on Fable: an export up to 500 MB is uploaded from
the card, compressed on the server by `services.model_worker` with the seven
passes of `scripts/model-pipeline/prepare.sh`, and reaches the floor only when
a person presses «Підтвердити». The owner's answer of the same evening -- the
floor keeps the old model while a new one waits -- is kept by the shape:

  * `catalog_media_jobs` -- one row per pending model: its card (the three
    owners of `catalog_media` with the same CASCADE), its state (`queued`,
    `processing`, `ready`, `failed`), the size and the name of what was sent,
    who sent it, when it was claimed and finished, how many times, the report,
    and -- once `ready` -- the compressed result in the shape `catalog_media`
    keeps. Five CHECKs and three PLAIN uniques on the owner column alone (one
    job per card; NULLs are distinct, the reason `catalog_media` gives).
  * `catalog_media.status` and `ck_catalog_media_status` are dropped, and
    `ck_catalog_media_confirmed` loses its status arm. The column was
    c3f8b1d6e295's anticipation of a second row per card and holds
    `confirmed` on every row the plant has; nothing pending ever lands in
    `catalog_media` now, so a state there would only ever say one word.

**A loud stop, not a repair.** A row whose status is not `confirmed` cannot
exist by the code, and if one does somebody is mid-way through a flow this
revision removes -- the upgrade refuses with the count instead of deciding
whether that file should become visible to the floor.

**The scanner register rides here («СК-4», 05.10.2026, the owner's answer of
the same day: three nullable columns are not worth a 06:30 window of their own,
and this file has not left dev).** `station_tablets` gains `scanner_label`
(which scanner hangs on the tablet, typed on «Пристрої»), `battery_min_today`
and `beats_missed_today` (the pilot's two numbers that must outlive a Redis
restart), with a CHECK each on the two counters. A value a hand-added column
holds outside its range is cleared and counted before the CHECK goes on.

**The downgrade is honest.** A job has no shape below this revision: the jobs
are deleted with their table and the count printed (an upload in the queue is
re-sent after the upgrade). `status` comes back as `confirmed` on every row,
which is what every row is, with both CHECKs. The three tablet columns go
with what they hold; the count of typed scanners is printed first.

Every value is spelled out rather than imported from `core.*`
(`f1b3c5e7a802:61-63`).
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b7e3d9a2c614"
down_revision: str | None = "a8d3f1c6e529"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MEDIA = "catalog_media"
STATUS_COLUMN = "status"
CONFIRMED = "confirmed"
MEDIA_STATUSES = ("queued", "processing", "ready", "failed", "confirmed")
CK_MEDIA_STATUS = "ck_catalog_media_status"
CK_MEDIA_CONFIRMED = "ck_catalog_media_confirmed"

JOBS = "catalog_media_jobs"
JOB_STATUSES = ("queued", "processing", "ready", "failed")
# The three owners of `catalog_media`, spelled out once each: a migration's
# f-string SQL interpolates constants only («M2-20l», `test_sql_surface.py`).
OWNER_COLUMNS_DDL = "battery_id INTEGER, cell_id INTEGER, material_id INTEGER"
FK_BATTERY = "fk_catalog_media_jobs_battery"
FK_CELL = "fk_catalog_media_jobs_cell"
FK_MATERIAL = "fk_catalog_media_jobs_material"
UQ_BATTERY = "uq_catalog_media_jobs_battery"
UQ_CELL = "uq_catalog_media_jobs_cell"
UQ_MATERIAL = "uq_catalog_media_jobs_material"
CK_ONE_OWNER = "ck_catalog_media_jobs_one_owner"
CK_ONE_OWNER_SQL = "num_nonnulls(battery_id, cell_id, material_id) = 1"
CK_STATUS = "ck_catalog_media_jobs_status"
CK_SIZE_IN = "ck_catalog_media_jobs_size_in"
CK_SIZE_IN_SQL = "size_in > 0"
CK_RESULT = "ck_catalog_media_jobs_result"
CK_RESULT_SQL = (
    "(status = 'ready') = (content IS NOT NULL) "
    "AND (content IS NULL) = (sha256 IS NULL) "
    "AND (content IS NULL) = (byte_size IS NULL)"
)
CK_FINISHED = "ck_catalog_media_jobs_finished"
CK_FINISHED_SQL = "(status IN ('ready', 'failed')) = (finished_at IS NOT NULL)"
FK_UPLOADER = "fk_catalog_media_jobs_uploader"

TABLETS = "station_tablets"
CK_BATTERY_MIN = "ck_station_tablets_battery_min"
CK_BATTERY_MIN_SQL = "battery_min_today IS NULL OR battery_min_today BETWEEN 0 AND 100"
CK_BEATS_MISSED = "ck_station_tablets_beats_missed"
CK_BEATS_MISSED_SQL = "beats_missed_today IS NULL OR beats_missed_today >= 0"


def _column_type(conn, table: str, column: str) -> str | None:
    return conn.execute(
        sa.text(
            "SELECT data_type FROM information_schema.columns "
            "WHERE table_name = :t AND column_name = :c"
        ),
        {"t": table, "c": column},
    ).scalar()


def _count(conn, sql: str, params: dict | None = None) -> int:
    return int(conn.execute(sa.text(sql), params or {}).scalar_one())


def _changed(conn, sql: str) -> int:
    return int(conn.execute(sa.text(sql)).rowcount or 0)


def _quoted(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _table_exists(conn, table: str) -> bool:
    return bool(_count(conn, "SELECT count(*) FROM pg_tables WHERE tablename = :t", {"t": table}))


# ==============================================================================
# upgrade
# ==============================================================================


def upgrade() -> None:
    conn = op.get_bind()
    _upgrade_media(conn)
    _upgrade_jobs(conn)
    _upgrade_tablets(conn)


def _upgrade_media(conn) -> None:
    """`catalog_media` keeps only what the floor sees."""
    if _column_type(conn, MEDIA, STATUS_COLUMN) is not None:
        pending = _count(
            conn,
            f"SELECT count(*) FROM {MEDIA} WHERE {STATUS_COLUMN} IS DISTINCT FROM :confirmed",
            {"confirmed": CONFIRMED},
        )
        print(f"[МІГРАЦІЯ] Файлів каталогу не в стані «{CONFIRMED}»: {pending}")
        if pending:
            raise RuntimeError(
                f"[МІГРАЦІЯ] {pending} файл(ів) каталогу не підтверджено — ця версія прибирає "
                "стан файлу, і вирішувати, чи показати їх цеху, вона не береться. Підтвердьте "
                "або видаліть їх на попередній версії й запустіть міграцію знову."
            )

    op.execute(f"ALTER TABLE {MEDIA} DROP CONSTRAINT IF EXISTS {CK_MEDIA_CONFIRMED}")
    op.execute(f"ALTER TABLE {MEDIA} DROP CONSTRAINT IF EXISTS {CK_MEDIA_STATUS}")
    op.execute(f"ALTER TABLE {MEDIA} DROP COLUMN IF EXISTS {STATUS_COLUMN}")

    # The old CHECK held the pair together; a table that lost it by hand has
    # half a stamp cleared, because half a stamp names nobody.
    half = _changed(
        conn,
        f"UPDATE {MEDIA} SET confirmed_at = NULL, confirmed_by_name = NULL "
        "WHERE (confirmed_at IS NULL) <> (confirmed_by_name IS NULL)",
    )
    print(f"[МІГРАЦІЯ] Неповних відміток підтвердження очищено: {half}")
    op.execute(
        f"ALTER TABLE {MEDIA} ADD CONSTRAINT {CK_MEDIA_CONFIRMED} "
        "CHECK ((confirmed_at IS NULL) = (confirmed_by_name IS NULL))"
    )


def _upgrade_jobs(conn) -> None:
    """The pending model's own table."""
    op.execute(
        f"CREATE TABLE IF NOT EXISTS {JOBS} ("
        "id SERIAL PRIMARY KEY, "
        f"{OWNER_COLUMNS_DDL}, "
        "status VARCHAR(10) NOT NULL DEFAULT 'queued', "
        "size_in BIGINT NOT NULL, "
        "original_name VARCHAR(160) NOT NULL DEFAULT '', "
        "uploaded_by_id INTEGER, "
        "uploaded_by_name VARCHAR(120) NOT NULL DEFAULT '', "
        "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "started_at TIMESTAMPTZ, "
        "finished_at TIMESTAMPTZ, "
        "attempts SMALLINT NOT NULL DEFAULT 0, "
        "report JSONB, "
        "content BYTEA, "
        "byte_size INTEGER, "
        "sha256 VARCHAR(64), "
        "layers JSONB, "
        "frame_box JSONB)"
    )

    # A table started by hand. A job with no card, or with two, belongs to
    # nothing a screen can reach; of two jobs on one card the newest is the
    # upload a person meant; a word the CHECK does not know, a result missing
    # its parts, or a ready job with no result is a job that failed; and a
    # finished time on a job still running is a time with no event behind it.
    ownerless = _changed(conn, f"DELETE FROM {JOBS} WHERE NOT ({CK_ONE_OWNER_SQL})")
    empty = _changed(conn, f"DELETE FROM {JOBS} WHERE size_in IS NULL OR size_in <= 0")
    # Every job left has exactly one owner, so «the same card» is one of three
    # equalities, and a NULL never equals anything.
    twins = _changed(
        conn,
        f"DELETE FROM {JOBS} j WHERE EXISTS (SELECT 1 FROM {JOBS} n "
        "WHERE (n.battery_id = j.battery_id OR n.cell_id = j.cell_id "
        "OR n.material_id = j.material_id) "
        "AND (n.created_at, n.id) > (j.created_at, j.id))",
    )
    unknown = _changed(
        conn,
        f"UPDATE {JOBS} SET status = 'failed' WHERE status IS NULL "
        f"OR status NOT IN ({_quoted(JOB_STATUSES)}) "
        "OR (status = 'ready' AND (content IS NULL OR sha256 IS NULL OR byte_size IS NULL))",
    )
    op.execute(f"ALTER TABLE {JOBS} ALTER COLUMN status SET NOT NULL")
    stray = _changed(
        conn,
        f"UPDATE {JOBS} SET content = NULL, sha256 = NULL, byte_size = NULL "
        "WHERE status <> 'ready' "
        "AND (content IS NOT NULL OR sha256 IS NOT NULL OR byte_size IS NOT NULL)",
    )
    stamped = _changed(
        conn,
        f"UPDATE {JOBS} SET finished_at = coalesce(started_at, created_at) "
        "WHERE status IN ('ready', 'failed') AND finished_at IS NULL",
    )
    unfounded = _changed(
        conn,
        f"UPDATE {JOBS} SET finished_at = NULL "
        "WHERE status NOT IN ('ready', 'failed') AND finished_at IS NOT NULL",
    )
    orphans = _changed(
        conn,
        f"DELETE FROM {JOBS} j WHERE (j.battery_id IS NOT NULL AND NOT EXISTS "
        "(SELECT 1 FROM battery_configs t WHERE t.id = j.battery_id)) "
        "OR (j.cell_id IS NOT NULL AND NOT EXISTS "
        "(SELECT 1 FROM battery_cells t WHERE t.id = j.cell_id)) "
        "OR (j.material_id IS NOT NULL AND NOT EXISTS "
        "(SELECT 1 FROM materials t WHERE t.id = j.material_id))",
    )
    unnamed = _changed(
        conn,
        f"UPDATE {JOBS} j SET uploaded_by_id = NULL WHERE uploaded_by_id IS NOT NULL "
        "AND NOT EXISTS (SELECT 1 FROM workers w WHERE w.id = j.uploaded_by_id)",
    )
    print(
        f"[МІГРАЦІЯ] {JOBS}: без картки або з двома прибрано {ownerless}, порожніх прибрано "
        f"{empty}, зайвих завдань однієї картки прибрано {twins}, на неіснуючу картку прибрано "
        f"{orphans}; невідомих або неповних станів переведено в «failed» {unknown}, чужих "
        f"результатів очищено {stray}, часу завершення дописано {stamped}, прибрано "
        f"{unfounded}, посилань на неіснуючого автора прибрано {unnamed}"
    )

    op.execute(f"ALTER TABLE {JOBS} DROP CONSTRAINT IF EXISTS {FK_BATTERY}")
    op.execute(
        f"ALTER TABLE {JOBS} ADD CONSTRAINT {FK_BATTERY} FOREIGN KEY (battery_id) "
        "REFERENCES battery_configs(id) ON DELETE CASCADE"
    )
    op.execute(f"ALTER TABLE {JOBS} DROP CONSTRAINT IF EXISTS {FK_CELL}")
    op.execute(
        f"ALTER TABLE {JOBS} ADD CONSTRAINT {FK_CELL} FOREIGN KEY (cell_id) "
        "REFERENCES battery_cells(id) ON DELETE CASCADE"
    )
    op.execute(f"ALTER TABLE {JOBS} DROP CONSTRAINT IF EXISTS {FK_MATERIAL}")
    op.execute(
        f"ALTER TABLE {JOBS} ADD CONSTRAINT {FK_MATERIAL} FOREIGN KEY (material_id) "
        "REFERENCES materials(id) ON DELETE CASCADE"
    )
    op.execute(f"ALTER TABLE {JOBS} DROP CONSTRAINT IF EXISTS {UQ_BATTERY}")
    op.execute(f"ALTER TABLE {JOBS} ADD CONSTRAINT {UQ_BATTERY} UNIQUE (battery_id)")
    op.execute(f"ALTER TABLE {JOBS} DROP CONSTRAINT IF EXISTS {UQ_CELL}")
    op.execute(f"ALTER TABLE {JOBS} ADD CONSTRAINT {UQ_CELL} UNIQUE (cell_id)")
    op.execute(f"ALTER TABLE {JOBS} DROP CONSTRAINT IF EXISTS {UQ_MATERIAL}")
    op.execute(f"ALTER TABLE {JOBS} ADD CONSTRAINT {UQ_MATERIAL} UNIQUE (material_id)")
    op.execute(f"ALTER TABLE {JOBS} DROP CONSTRAINT IF EXISTS {FK_UPLOADER}")
    op.execute(
        f"ALTER TABLE {JOBS} ADD CONSTRAINT {FK_UPLOADER} FOREIGN KEY (uploaded_by_id) "
        "REFERENCES workers(id) ON DELETE SET NULL"
    )

    op.execute(f"ALTER TABLE {JOBS} DROP CONSTRAINT IF EXISTS {CK_ONE_OWNER}")
    op.execute(f"ALTER TABLE {JOBS} ADD CONSTRAINT {CK_ONE_OWNER} CHECK ({CK_ONE_OWNER_SQL})")
    op.execute(f"ALTER TABLE {JOBS} DROP CONSTRAINT IF EXISTS {CK_STATUS}")
    op.execute(
        f"ALTER TABLE {JOBS} ADD CONSTRAINT {CK_STATUS} CHECK (status IN ({_quoted(JOB_STATUSES)}))"
    )
    op.execute(f"ALTER TABLE {JOBS} DROP CONSTRAINT IF EXISTS {CK_SIZE_IN}")
    op.execute(f"ALTER TABLE {JOBS} ADD CONSTRAINT {CK_SIZE_IN} CHECK ({CK_SIZE_IN_SQL})")
    op.execute(f"ALTER TABLE {JOBS} DROP CONSTRAINT IF EXISTS {CK_RESULT}")
    op.execute(f"ALTER TABLE {JOBS} ADD CONSTRAINT {CK_RESULT} CHECK ({CK_RESULT_SQL})")
    op.execute(f"ALTER TABLE {JOBS} DROP CONSTRAINT IF EXISTS {CK_FINISHED}")
    op.execute(f"ALTER TABLE {JOBS} ADD CONSTRAINT {CK_FINISHED} CHECK ({CK_FINISHED_SQL})")
    print(
        f"[МІГРАЦІЯ] Завдань на стиснення моделей: {_count(conn, f'SELECT count(*) FROM {JOBS}')}"
    )


def _upgrade_tablets(conn) -> None:
    """The scanner register and the pilot's two counters («СК-4»)."""
    op.execute(f"ALTER TABLE {TABLETS} ADD COLUMN IF NOT EXISTS scanner_label VARCHAR(80)")
    op.execute(f"ALTER TABLE {TABLETS} ADD COLUMN IF NOT EXISTS battery_min_today SMALLINT")
    op.execute(f"ALTER TABLE {TABLETS} ADD COLUMN IF NOT EXISTS beats_missed_today SMALLINT")
    # A column added by hand may already hold a number the CHECK refuses; a
    # charge past 100 % or a negative count is no reading, so it is cleared.
    cleared = _changed(
        conn,
        f"UPDATE {TABLETS} SET battery_min_today = NULL WHERE NOT ({CK_BATTERY_MIN_SQL})",
    ) + _changed(
        conn,
        f"UPDATE {TABLETS} SET beats_missed_today = NULL WHERE NOT ({CK_BEATS_MISSED_SQL})",
    )
    op.execute(f"ALTER TABLE {TABLETS} DROP CONSTRAINT IF EXISTS {CK_BATTERY_MIN}")
    op.execute(
        f"ALTER TABLE {TABLETS} ADD CONSTRAINT {CK_BATTERY_MIN} CHECK ({CK_BATTERY_MIN_SQL})"
    )
    op.execute(f"ALTER TABLE {TABLETS} DROP CONSTRAINT IF EXISTS {CK_BEATS_MISSED}")
    op.execute(
        f"ALTER TABLE {TABLETS} ADD CONSTRAINT {CK_BEATS_MISSED} CHECK ({CK_BEATS_MISSED_SQL})"
    )
    tablets = _count(conn, f"SELECT count(*) FROM {TABLETS}")
    print(
        f"[МІГРАЦІЯ] {TABLETS}: сканер і лічильники пілота додано на {tablets} планшет(ів), "
        f"значень поза межами очищено {cleared}"
    )


# ==============================================================================
# downgrade
# ==============================================================================


def downgrade() -> None:
    conn = op.get_bind()

    if _column_type(conn, TABLETS, "scanner_label") is not None:
        typed = _count(conn, f"SELECT count(*) FROM {TABLETS} WHERE scanner_label IS NOT NULL")
        print(f"[МІГРАЦІЯ] Записаних сканерів планшетів видалено: {typed}")
    op.execute(f"ALTER TABLE {TABLETS} DROP CONSTRAINT IF EXISTS {CK_BEATS_MISSED}")
    op.execute(f"ALTER TABLE {TABLETS} DROP CONSTRAINT IF EXISTS {CK_BATTERY_MIN}")
    op.execute(f"ALTER TABLE {TABLETS} DROP COLUMN IF EXISTS beats_missed_today")
    op.execute(f"ALTER TABLE {TABLETS} DROP COLUMN IF EXISTS battery_min_today")
    op.execute(f"ALTER TABLE {TABLETS} DROP COLUMN IF EXISTS scanner_label")

    if _table_exists(conn, JOBS):
        jobs = _count(conn, f"SELECT count(*) FROM {JOBS}")
        print(f"[МІГРАЦІЯ] Завдань на стиснення видалено: {jobs}")
    op.execute(f"DROP TABLE IF EXISTS {JOBS}")

    op.execute(f"ALTER TABLE {MEDIA} DROP CONSTRAINT IF EXISTS {CK_MEDIA_CONFIRMED}")
    op.execute(f"ALTER TABLE {MEDIA} DROP CONSTRAINT IF EXISTS {CK_MEDIA_STATUS}")
    op.execute(
        f"ALTER TABLE {MEDIA} ADD COLUMN IF NOT EXISTS {STATUS_COLUMN} VARCHAR(12) "
        f"NOT NULL DEFAULT '{CONFIRMED}'"
    )
    restored = _count(conn, f"SELECT count(*) FROM {MEDIA}")
    print(f"[МІГРАЦІЯ] Файлів каталогу зі станом «{CONFIRMED}»: {restored}")
    op.execute(
        f"ALTER TABLE {MEDIA} ADD CONSTRAINT {CK_MEDIA_STATUS} "
        f"CHECK ({STATUS_COLUMN} IN ({_quoted(MEDIA_STATUSES)}))"
    )
    op.execute(
        f"ALTER TABLE {MEDIA} ADD CONSTRAINT {CK_MEDIA_CONFIRMED} "
        "CHECK ((confirmed_at IS NULL) = (confirmed_by_name IS NULL) "
        f"AND (confirmed_at IS NULL OR {STATUS_COLUMN} = '{CONFIRMED}'))"
    )
