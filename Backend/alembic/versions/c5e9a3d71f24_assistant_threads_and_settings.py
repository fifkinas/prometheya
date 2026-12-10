"""The panel's assistant: conversations, the money guard, its settings and its right («ПМ-1a»)

Revision ID: c5e9a3d71f24
Revises: e4a7c9d2f816
Create Date: 2026-12-10

P-104a (10.12.2026): a chat in the panel that answers "how do I do X here"
from a manual and reads a few production numbers through tools.

  * **`assistant_threads`** -- one conversation, its owner's only; `hidden_at`
    is «Видалити розмову». **`assistant_messages`** -- the questions and the
    answers, with the token counts the API reported for each answer.
    Conversations are purged by age (`keep_days`) by a scheduler job: the
    owner's words of 11.11.2026, a named exception to batch «Ш».
  * **`assistant_usage_days`** -- the plant's questions and tokens per Kyiv
    day, no person and no text; the monthly budget is checked against it and
    the purge never touches it.
  * **`assistant_settings`** -- one row, not seeded: a database without it
    reads the defaults (model `claude-sonnet-5-5`, 40 questions a person a
    day, 2 000 000 tokens a month, 90 days kept, no price).
  * **`use_assistant`** is seeded to the builtin «Директор» (`super_admin`),
    «Програміст» (`programmer`) and «Керівник зміни» (`shift_lead`) by code,
    and to the bundles of the posts «Директор» (`director`), «Керівник зміни»
    (`shift_supervisor`) and «Груп лідер» (`group_leader`), found by the
    post's code. NOT granted: «HR-Менеджер», «Бухгалтер», «Бригадир»
    (`sub_admin`), «Старший».

New tables only, so there is nothing to repair before a constraint. Every
insert is `ON CONFLICT DO NOTHING` and each seed prints how many bundles it
reached as a «[МІГРАЦІЯ]» line.

**The downgrade** takes the right off every bundle and out of every person's
granted and revoked arrays, counted, and drops the four tables -- the
conversations go with them, which is what the purge would do anyway.

Every value is spelled out rather than imported from `core.*`
(`f1b3c5e7a802:61-63`); no SQL here is built from anything but constants.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c5e9a3d71f24"
down_revision: str | None = "e4a7c9d2f816"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

USE_ASSISTANT = "use_assistant"
BUILTIN_HOLDERS = ["super_admin", "programmer", "shift_lead"]
POST_HOLDERS = ["director", "shift_supervisor", "group_leader"]
MODEL_PATTERN = "^claude-[a-z0-9.-]{1,60}$"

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
    "DELETE FROM role_permissions WHERE permission_code = :right RETURNING role_code"
    ") SELECT count(*) FROM gone"
)
TAKE_FROM_PEOPLE = (
    "WITH stripped AS ("
    "UPDATE workers SET "
    "granted_permissions = array_remove(granted_permissions, CAST(:right AS varchar)), "
    "revoked_permissions = array_remove(revoked_permissions, CAST(:right AS varchar)) "
    "WHERE granted_permissions @> ARRAY[CAST(:right AS varchar)] "
    "OR revoked_permissions @> ARRAY[CAST(:right AS varchar)] "
    "RETURNING id"
    ") SELECT count(*) FROM stripped"
)


def _count(conn, sql: str, params: dict | None = None) -> int:
    return int(conn.execute(sa.text(sql), params or {}).scalar_one())


def upgrade() -> None:
    op.create_table(
        "assistant_threads",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "worker_id",
            sa.Integer(),
            sa.ForeignKey("workers.id", ondelete="CASCADE", name="fk_assistant_threads_worker_id"),
            nullable=False,
        ),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("hidden_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("length(btrim(title)) > 0", name="ck_assistant_threads_title"),
    )
    op.create_index(
        "ix_assistant_threads_worker_updated",
        "assistant_threads",
        ["worker_id", "updated_at"],
        postgresql_where=sa.text("hidden_at IS NULL"),
    )
    op.create_index("ix_assistant_threads_updated", "assistant_threads", ["updated_at"])

    op.create_table(
        "assistant_messages",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "thread_id",
            sa.Integer(),
            sa.ForeignKey(
                "assistant_threads.id",
                ondelete="CASCADE",
                name="fk_assistant_messages_thread_id",
            ),
            nullable=False,
        ),
        sa.Column("role", sa.String(10), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("text", sa.Text(), nullable=True),
        sa.Column("reading", sa.String(40), nullable=True),
        sa.Column("error_code", sa.String(20), nullable=True),
        sa.Column("model", sa.String(80), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("output_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cache_read_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cache_write_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("role IN ('user', 'assistant')", name="ck_assistant_messages_role"),
        sa.CheckConstraint(
            "status IN ('pending', 'done', 'failed')", name="ck_assistant_messages_status"
        ),
        sa.CheckConstraint(
            "role = 'assistant' OR (status = 'done' AND text IS NOT NULL "
            "AND length(btrim(text)) > 0 AND length(text) <= 2000)",
            name="ck_assistant_messages_question",
        ),
        sa.CheckConstraint(
            "role = 'user' "
            "OR (status = 'done' AND text IS NOT NULL AND error_code IS NULL "
            "    AND answered_at IS NOT NULL) "
            "OR (status = 'failed' AND error_code IS NOT NULL AND answered_at IS NOT NULL) "
            "OR (status = 'pending' AND error_code IS NULL AND answered_at IS NULL)",
            name="ck_assistant_messages_answer",
        ),
        sa.CheckConstraint(
            "error_code IS NULL OR error_code IN ('no_key', 'unavailable')",
            name="ck_assistant_messages_error",
        ),
        sa.CheckConstraint(
            "input_tokens >= 0 AND output_tokens >= 0 "
            "AND cache_read_tokens >= 0 AND cache_write_tokens >= 0",
            name="ck_assistant_messages_tokens",
        ),
    )
    op.create_index("ix_assistant_messages_thread", "assistant_messages", ["thread_id", "id"])
    op.create_index("ix_assistant_messages_created", "assistant_messages", ["created_at"])

    op.create_table(
        "assistant_usage_days",
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("questions", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("input_tokens", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("output_tokens", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("cache_read_tokens", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("cache_write_tokens", sa.BigInteger(), nullable=False, server_default="0"),
        sa.CheckConstraint(
            "questions >= 0 AND input_tokens >= 0 AND output_tokens >= 0 "
            "AND cache_read_tokens >= 0 AND cache_write_tokens >= 0",
            name="ck_assistant_usage_days_counts",
        ),
    )

    op.create_table(
        "assistant_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("model", sa.String(80), nullable=False, server_default="claude-sonnet-5-5"),
        sa.Column("questions_per_day", sa.Integer(), nullable=False, server_default="40"),
        sa.Column(
            "monthly_token_budget", sa.BigInteger(), nullable=False, server_default="2000000"
        ),
        sa.Column("keep_days", sa.Integer(), nullable=False, server_default="90"),
        sa.Column("price_per_million", sa.Numeric(12, 4), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_by", sa.String(120), nullable=True),
        sa.CheckConstraint("id = 1", name="ck_assistant_settings_singleton"),
        sa.CheckConstraint(f"model ~ '{MODEL_PATTERN}'", name="ck_assistant_settings_model"),
        sa.CheckConstraint(
            "questions_per_day BETWEEN 1 AND 1000", name="ck_assistant_settings_questions"
        ),
        sa.CheckConstraint(
            "monthly_token_budget BETWEEN 1000 AND 10000000000",
            name="ck_assistant_settings_budget",
        ),
        sa.CheckConstraint("keep_days BETWEEN 1 AND 3650", name="ck_assistant_settings_keep_days"),
        sa.CheckConstraint(
            "price_per_million IS NULL OR price_per_million > 0",
            name="ck_assistant_settings_price",
        ),
    )

    run_seed(op.get_bind())


def run_seed(conn) -> None:
    """The right, over a connection, so a test can rehearse it alone."""
    builtins = _count(conn, BUILTIN_ARM, {"right": USE_ASSISTANT, "codes": BUILTIN_HOLDERS})
    print(f"[МІГРАЦІЯ] Вбудованих наборів, що отримали «{USE_ASSISTANT}»: {builtins}")
    posts = _count(conn, POST_ARM, {"right": USE_ASSISTANT, "posts": POST_HOLDERS})
    print(
        f"[МІГРАЦІЯ] Наборів посад «Директор», «Керівник зміни», «Груп лідер», "
        f"що отримали «{USE_ASSISTANT}»: {posts}"
    )


def downgrade() -> None:
    conn = op.get_bind()
    bundles = _count(conn, TAKE_FROM_BUNDLES, {"right": USE_ASSISTANT})
    people = _count(conn, TAKE_FROM_PEOPLE, {"right": USE_ASSISTANT})
    print(
        f"[МІГРАЦІЯ] «{USE_ASSISTANT}» знято з наборів: {bundles}; з особистих прав людей: {people}"
    )

    op.drop_table("assistant_settings")
    op.drop_table("assistant_usage_days")
    op.drop_index("ix_assistant_messages_created", table_name="assistant_messages")
    op.drop_index("ix_assistant_messages_thread", table_name="assistant_messages")
    op.drop_table("assistant_messages")
    op.drop_index("ix_assistant_threads_updated", table_name="assistant_threads")
    op.drop_index("ix_assistant_threads_worker_updated", table_name="assistant_threads")
    op.drop_table("assistant_threads")
