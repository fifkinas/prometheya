"""«Звернення»: three written kinds, files on a volume, «Прочитано», two rights («ЗК-1», P-180)

Revision ID: e4a7c9d2f816
Revises: d6b3f9a2c847
Create Date: 2026-12-07

`worker_requests` grows from three phone buttons into the one channel from a
person to the office (P-180 D1-D12):

  * **kinds** `pay` («Питання про оплату», free words), `other` («Інше») and
    `bug` («Помилка в програмі») join `payout`, `raise`, `dispute`; `message`
    widens to 2 000 characters and is required for the three new kinds
    (`ck_worker_requests_message`); a closed new-kind row carries its answer in
    words (`ck_worker_requests_answer_words`).
  * `uq_worker_requests_open_kind` narrows to `payout` and `raise`: one open
    payout ask is a rule, one open bug report is not.
  * new columns: `worker_post` (the post they wrote from), `context` (what a bug
    report carried, D10), `seen_at` + `seen_by_name` (D8, a pair), `handed_at` +
    `handed_by_name` + `handed_from` (D4, the last hand-over, all or none).
  * **`worker_request_files`** — the row of a photo or a video whose bytes live
    on the `request_media` volume, not in the database (D5).
  * **rights** `answer_staff_requests` — builtins «Директор» (`super_admin`),
    «Програміст», «HR-Менеджер» (`hr`) and the bundles of the posts «Директор»
    (`director`) and «HR-менеджер» (`hr_manager`); `answer_bug_reports` —
    «Програміст» alone. Every insert `ON CONFLICT DO NOTHING`, each seed
    counted in a «[МІГРАЦІЯ]» line.

**Repair, then constrain.** The upgrade only widens what was allowed — every
existing row is one of the old kinds with at most 500 characters and no new
column set — so there is nothing to repair; `check_migration_repairs.py`
proves it on a database holding rows of every old kind and state.

**The downgrade** cannot keep a written request: the old CHECK knows none of
the three kinds. Their rows (and with them their file rows) are deleted and
counted; the files on the volume stay where they are, and the words exist
in the last dump before the downgrade. A message over 500 characters on an
old kind cannot exist (the form refused it) but is cut and counted all the
same, so the narrowing never fails. Then both rights come off every bundle
and out of every person's granted and revoked arrays, counted.

Every value is spelled out rather than imported from `core.*`
(`f1b3c5e7a802:61-63`); no SQL here is built from anything but constants.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "e4a7c9d2f816"
down_revision: str | None = "d6b3f9a2c847"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ANSWER_STAFF_REQUESTS = "answer_staff_requests"
ANSWER_BUG_REPORTS = "answer_bug_reports"
RIGHTS = [ANSWER_STAFF_REQUESTS, ANSWER_BUG_REPORTS]
STAFF_BUILTINS = ["super_admin", "programmer", "hr"]
STAFF_POSTS = ["director", "hr_manager"]
BUG_BUILTINS = ["programmer"]

NEW_KINDS_SQL = "('pay', 'other', 'bug')"

BUILTIN_ARM = (
    "WITH added AS ("
    "INSERT INTO role_permissions (role_code, permission_code) "
    "SELECT r.code, :right FROM roles r "
    "WHERE r.code = ANY(CAST(:codes AS text[])) AND r.is_builtin "
    "ON CONFLICT DO NOTHING RETURNING role_code"
    ") SELECT count(*) FROM added"
)
POST_ARM = (
    "WITH added AS ("
    "INSERT INTO role_permissions (role_code, permission_code) "
    "SELECT DISTINCT r.code, :right FROM roles r "
    "JOIN specializations s ON s.default_role_code = r.code "
    "WHERE r.is_post_base AND NOT r.is_external AND s.code = ANY(CAST(:posts AS text[])) "
    "ON CONFLICT DO NOTHING RETURNING role_code"
    ") SELECT count(*) FROM added"
)
TAKE_FROM_BUNDLES = (
    "WITH gone AS ("
    "DELETE FROM role_permissions WHERE permission_code = ANY(CAST(:rights AS text[])) "
    "RETURNING role_code"
    ") SELECT count(*) FROM gone"
)
TAKE_FROM_PEOPLE = (
    "WITH stripped AS ("
    "UPDATE workers SET "
    "granted_permissions = ARRAY(SELECT p FROM unnest(granted_permissions) p "
    "  WHERE p <> ALL(CAST(:rights AS varchar[]))), "
    "revoked_permissions = ARRAY(SELECT p FROM unnest(revoked_permissions) p "
    "  WHERE p <> ALL(CAST(:rights AS varchar[]))) "
    "WHERE granted_permissions && CAST(:rights AS varchar[]) "
    "OR revoked_permissions && CAST(:rights AS varchar[]) "
    "RETURNING id"
    ") SELECT count(*) FROM stripped"
)
FORGET_WRITTEN = (
    "WITH gone AS ("
    f"DELETE FROM worker_requests WHERE kind IN {NEW_KINDS_SQL} RETURNING id"
    ") SELECT count(*) FROM gone"
)
CUT_LONG_WORDS = (
    "WITH cut AS ("
    "UPDATE worker_requests SET message = left(message, 500) "
    "WHERE length(message) > 500 RETURNING id"
    ") SELECT count(*) FROM cut"
)


def _count(conn, sql: str, params: dict | None = None) -> int:
    return int(conn.execute(sa.text(sql), params or {}).scalar_one())


def upgrade() -> None:
    op.alter_column(
        "worker_requests",
        "message",
        existing_type=sa.String(500),
        type_=sa.String(2000),
        existing_nullable=True,
    )
    op.add_column("worker_requests", sa.Column("worker_post", sa.String(120), nullable=True))
    op.add_column("worker_requests", sa.Column("context", postgresql.JSONB(), nullable=True))
    op.add_column(
        "worker_requests", sa.Column("seen_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("worker_requests", sa.Column("seen_by_name", sa.String(120), nullable=True))
    op.add_column(
        "worker_requests", sa.Column("handed_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("worker_requests", sa.Column("handed_by_name", sa.String(120), nullable=True))
    op.add_column("worker_requests", sa.Column("handed_from", sa.String(10), nullable=True))

    op.drop_constraint("ck_worker_requests_kind", "worker_requests", type_="check")
    op.create_check_constraint(
        "ck_worker_requests_kind",
        "worker_requests",
        "kind IN ('payout', 'raise', 'dispute', 'pay', 'other', 'bug')",
    )
    op.create_check_constraint(
        "ck_worker_requests_message",
        "worker_requests",
        f"kind NOT IN {NEW_KINDS_SQL} OR message IS NOT NULL",
    )
    op.create_check_constraint(
        "ck_worker_requests_answer_words",
        "worker_requests",
        f"status = 'open' OR kind NOT IN {NEW_KINDS_SQL} OR resolution_comment IS NOT NULL",
    )
    op.create_check_constraint(
        "ck_worker_requests_seen",
        "worker_requests",
        "(seen_at IS NULL) = (seen_by_name IS NULL)",
    )
    op.create_check_constraint(
        "ck_worker_requests_handed",
        "worker_requests",
        "(handed_at IS NULL AND handed_by_name IS NULL AND handed_from IS NULL) "
        "OR (handed_at IS NOT NULL AND handed_by_name IS NOT NULL "
        f"    AND handed_from IN {NEW_KINDS_SQL} AND kind IN {NEW_KINDS_SQL})",
    )

    op.drop_index("uq_worker_requests_open_kind", table_name="worker_requests")
    op.create_index(
        "uq_worker_requests_open_kind",
        "worker_requests",
        ["worker_id", "kind"],
        unique=True,
        postgresql_where=sa.text("status = 'open' AND kind IN ('payout', 'raise')"),
    )

    op.create_table(
        "worker_request_files",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "request_id",
            sa.Integer(),
            sa.ForeignKey(
                "worker_requests.id",
                ondelete="CASCADE",
                name="fk_worker_request_files_request_id",
            ),
            nullable=False,
        ),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("content_type", sa.String(40), nullable=False),
        sa.Column("byte_count", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("storage_path", sa.String(200), nullable=False),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("uploaded_by_name", sa.String(120), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("kind IN ('photo', 'video')", name="ck_worker_request_files_kind"),
        sa.CheckConstraint(
            "(kind = 'photo' AND content_type = 'image/webp') "
            "OR (kind = 'video' AND content_type IN ('video/mp4', 'video/webm'))",
            name="ck_worker_request_files_type",
        ),
        sa.CheckConstraint("byte_count > 0", name="ck_worker_request_files_bytes"),
        sa.UniqueConstraint("storage_path", name="uq_worker_request_files_path"),
    )
    op.create_index("ix_worker_request_files_request", "worker_request_files", ["request_id"])

    run_seed(op.get_bind())


def run_seed(conn) -> None:
    """The two rights, over a connection, so a test can rehearse it alone."""
    staff = _count(conn, BUILTIN_ARM, {"right": ANSWER_STAFF_REQUESTS, "codes": STAFF_BUILTINS})
    print(f"[МІГРАЦІЯ] Вбудованих наборів, що отримали «{ANSWER_STAFF_REQUESTS}»: {staff}")
    posts = _count(conn, POST_ARM, {"right": ANSWER_STAFF_REQUESTS, "posts": STAFF_POSTS})
    print(
        f"[МІГРАЦІЯ] Наборів посад «Директор», «HR-менеджер», що отримали "
        f"«{ANSWER_STAFF_REQUESTS}»: {posts}"
    )
    bugs = _count(conn, BUILTIN_ARM, {"right": ANSWER_BUG_REPORTS, "codes": BUG_BUILTINS})
    print(f"[МІГРАЦІЯ] Вбудованих наборів, що отримали «{ANSWER_BUG_REPORTS}»: {bugs}")


def downgrade() -> None:
    conn = op.get_bind()
    bundles = _count(conn, TAKE_FROM_BUNDLES, {"rights": RIGHTS})
    people = _count(conn, TAKE_FROM_PEOPLE, {"rights": RIGHTS})
    print(
        f"[МІГРАЦІЯ] «{ANSWER_STAFF_REQUESTS}» і «{ANSWER_BUG_REPORTS}» знято з наборів: "
        f"{bundles}; з особистих прав людей: {people}"
    )

    op.drop_index("ix_worker_request_files_request", table_name="worker_request_files")
    op.drop_table("worker_request_files")

    written = _count(conn, FORGET_WRITTEN)
    cut = _count(conn, CUT_LONG_WORDS)
    print(
        f"[МІГРАЦІЯ] Звернень «питання про оплату», «інше», «помилка» видалено: {written}; "
        f"довгих текстів обрізано до 500 символів: {cut}"
    )

    op.drop_index("uq_worker_requests_open_kind", table_name="worker_requests")
    op.create_index(
        "uq_worker_requests_open_kind",
        "worker_requests",
        ["worker_id", "kind"],
        unique=True,
        postgresql_where=sa.text("status = 'open' AND kind <> 'dispute'"),
    )

    for name in (
        "ck_worker_requests_handed",
        "ck_worker_requests_seen",
        "ck_worker_requests_answer_words",
        "ck_worker_requests_message",
        "ck_worker_requests_kind",
    ):
        op.drop_constraint(name, "worker_requests", type_="check")
    op.create_check_constraint(
        "ck_worker_requests_kind",
        "worker_requests",
        "kind IN ('payout', 'raise', 'dispute')",
    )

    for column in (
        "handed_from",
        "handed_by_name",
        "handed_at",
        "seen_by_name",
        "seen_at",
        "context",
        "worker_post",
    ):
        op.drop_column("worker_requests", column)
    op.alter_column(
        "worker_requests",
        "message",
        existing_type=sa.String(2000),
        type_=sa.String(500),
        existing_nullable=True,
    )
