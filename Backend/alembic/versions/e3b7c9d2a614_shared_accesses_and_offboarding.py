"""«Доступи та офбординг»: the registry of shared credentials and the leaver's checklist

Revision ID: e3b7c9d2a614
Revises: d6a2f8c4b519
Create Date: 2026-10-23

Batch «И», item «И-5b» (designed 23.10.2026 on Fable, decisions 5–8 and 10).
The owner's line of 03.09.2026: a person leaves, and the shared mailboxes and
services he knew must be closed to him. Nothing in the schema knew which shared
credentials exist or who holds them, and archiving a person left no record of
what was closed. Four tables, one widened CHECK and one right:

  * **`shared_accesses`** -- one row per shared credential: `name`
    (`uq_shared_accesses_name`, never blank), `kind`
    (`ck_shared_accesses_kind`: mailbox, service, device, key, site_account),
    `rotation` (`ck_shared_accesses_rotation`: api_google, manual, retrieve),
    `owner_worker_id` NOT NULL (the named holder -- the runbook's «-» refused
    by the schema), `vault_item_hint` (the vault item's NAME), `last_rotated_at`,
    `notes`, `is_active`, `created_at`. **No column holds a secret value.**
  * **`shared_access_holders`** -- who holds which, from `granted_at` until
    `revoked_at`; one open row per person per access
    (`uq_shared_access_holder_open`, partial on `revoked_at IS NULL`).
  * **`offboardings`** -- the checklist archiving a person leaves: `open`,
    `done` or `cancelled` (`ck_offboardings_status`), `closed_at` set exactly
    when it is not open (`ck_offboardings_closed`), at most one open per person
    (`uq_offboardings_open`).
  * **`offboarding_steps`** -- its lines: `kind` (`ck_offboarding_steps_kind`),
    `status` open / done / skipped (`ck_offboarding_steps_status`), a reason
    whenever skipped (`ck_offboarding_step_skip_note`), `done_at` exactly when
    not open (`ck_offboarding_steps_done`), an access exactly on an `access`
    line (`ck_offboarding_steps_access`), `due_at`, the assignee and who
    closed it.
  * **`ck_worker_journal_action`** gains `access`: the person's journal names
    what the registry and the checklist did to them, and the dossier's reader
    without MANAGE_ACCESSES never receives those lines
    (`worker_journal.worker_journal`).
  * **`manage_accesses`** is seeded to the builtin «Директор» and
    «Програміст» bundles only. The shift lead does not get it (decision 8).

**No repair.** The four tables are new and nothing on the plant ever wrote them;
the CHECK only widens, so every existing journal row already passes it. The
harness proves the upgrade on a database holding archived people anyway: an
archive older than this file produces no checklist retroactively.

**The downgrade** counts what goes and drops the four tables, takes the right
off every bundle and every per-person array, and folds any `access` journal
line into `other` before narrowing the CHECK -- the line stays, only its code
becomes the honest catch-all.

Every value is spelled out rather than imported from `core.*`
(`f1b3c5e7a802:61-63`); no SQL here is built from anything but constants.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e3b7c9d2a614"
down_revision: str | None = "d6a2f8c4b519"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ACCESSES = "shared_accesses"
HOLDERS = "shared_access_holders"
OFFBOARDINGS = "offboardings"
STEPS = "offboarding_steps"
JOURNAL = "worker_journal"

NAME_CHECK = "btrim(name) <> ''"
KIND_CHECK = "kind IN ('mailbox', 'service', 'device', 'key', 'site_account')"
ROTATION_CHECK = "rotation IN ('api_google', 'manual', 'retrieve')"
SPAN_CHECK = "revoked_at IS NULL OR revoked_at >= granted_at"
OFFBOARDING_STATUS_CHECK = "status IN ('open', 'done', 'cancelled')"
OFFBOARDING_CLOSED_CHECK = "(status = 'open') = (closed_at IS NULL)"
STEP_KIND_CHECK = "kind IN ('sessions', 'badge', 'seat', 'hik', 'access', 'vault', 'drive')"
STEP_STATUS_CHECK = "status IN ('open', 'done', 'skipped')"
SKIP_NOTE_CHECK = "status <> 'skipped' OR (note IS NOT NULL AND btrim(note) <> '')"
STEP_DONE_CHECK = "(status = 'open') = (done_at IS NULL)"
STEP_ACCESS_CHECK = "(kind = 'access') = (access_id IS NOT NULL)"

JOURNAL_CHECK_NAME = "ck_worker_journal_action"
JOURNAL_CODES_BEFORE = (
    "action_type IN ('registration', 'post', 'rights', 'archive', 'payout', 'profile', 'other')"
)
JOURNAL_CODES_AFTER = (
    "action_type IN ('registration', 'post', 'rights', 'archive', 'payout', 'profile', "
    "'access', 'other')"
)

MANAGE_ACCESSES = "manage_accesses"
RIGHTS = [MANAGE_ACCESSES]
BUILTIN_HOLDERS = ["super_admin", "programmer"]

BUILTIN_ARM = (
    "WITH added AS ("
    "INSERT INTO role_permissions (role_code, permission_code) "
    "SELECT r.code, p.code FROM roles r CROSS JOIN unnest(CAST(:rights AS text[])) AS p(code) "
    "WHERE r.code = ANY(CAST(:codes AS text[])) AND r.is_builtin "
    "ON CONFLICT DO NOTHING RETURNING role_code"
    ") SELECT count(DISTINCT role_code) FROM added"
)

COUNT_ARCHIVED = "SELECT count(*) FROM workers WHERE archived_at IS NOT NULL"
COUNT_ACCESSES = f"SELECT count(*) FROM {ACCESSES}"
COUNT_OPEN_HOLDERS = f"SELECT count(*) FROM {HOLDERS} WHERE revoked_at IS NULL"
COUNT_HOLDERS = f"SELECT count(*) FROM {HOLDERS}"
COUNT_OFFBOARDINGS = f"SELECT count(*) FROM {OFFBOARDINGS}"
COUNT_OPEN_OFFBOARDINGS = f"SELECT count(*) FROM {OFFBOARDINGS} WHERE status = 'open'"
COUNT_STEPS = f"SELECT count(*) FROM {STEPS}"
COUNT_ACCESS_LINES = f"SELECT count(*) FROM {JOURNAL} WHERE action_type = 'access'"
FOLD_ACCESS_LINES = f"UPDATE {JOURNAL} SET action_type = 'other' WHERE action_type = 'access'"


def upgrade() -> None:
    conn = op.get_bind()

    op.create_table(
        ACCESSES,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("rotation", sa.String(20), nullable=False),
        sa.Column(
            "owner_worker_id",
            sa.Integer(),
            sa.ForeignKey("workers.id", name="fk_shared_accesses_owner"),
            nullable=False,
        ),
        sa.Column("vault_item_hint", sa.String(200), nullable=True),
        sa.Column("last_rotated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("name", name="uq_shared_accesses_name"),
        sa.CheckConstraint(NAME_CHECK, name="ck_shared_accesses_name_not_blank"),
        sa.CheckConstraint(KIND_CHECK, name="ck_shared_accesses_kind"),
        sa.CheckConstraint(ROTATION_CHECK, name="ck_shared_accesses_rotation"),
    )

    op.create_table(
        HOLDERS,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "access_id",
            sa.Integer(),
            sa.ForeignKey(f"{ACCESSES}.id", name="fk_shared_access_holders_access"),
            nullable=False,
        ),
        sa.Column(
            "worker_id",
            sa.Integer(),
            sa.ForeignKey("workers.id", name="fk_shared_access_holders_worker"),
            nullable=False,
        ),
        sa.Column(
            "granted_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "granted_by_id",
            sa.Integer(),
            sa.ForeignKey("workers.id", name="fk_shared_access_holders_granted_by"),
            nullable=True,
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(SPAN_CHECK, name="ck_shared_access_holders_span"),
    )
    op.create_index(
        "uq_shared_access_holder_open",
        HOLDERS,
        ["access_id", "worker_id"],
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )
    op.create_index(
        "ix_shared_access_holders_worker_open",
        HOLDERS,
        ["worker_id"],
        postgresql_where=sa.text("revoked_at IS NULL"),
    )

    op.create_table(
        OFFBOARDINGS,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "worker_id",
            sa.Integer(),
            sa.ForeignKey("workers.id", name="fk_offboardings_worker"),
            nullable=False,
        ),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(12), nullable=False, server_default="open"),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(OFFBOARDING_STATUS_CHECK, name="ck_offboardings_status"),
        sa.CheckConstraint(OFFBOARDING_CLOSED_CHECK, name="ck_offboardings_closed"),
    )
    op.create_index(
        "uq_offboardings_open",
        OFFBOARDINGS,
        ["worker_id"],
        unique=True,
        postgresql_where=sa.text("status = 'open'"),
    )

    op.create_table(
        STEPS,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "offboarding_id",
            sa.Integer(),
            sa.ForeignKey(f"{OFFBOARDINGS}.id", name="fk_offboarding_steps_offboarding"),
            nullable=False,
        ),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column(
            "access_id",
            sa.Integer(),
            sa.ForeignKey(f"{ACCESSES}.id", name="fk_offboarding_steps_access"),
            nullable=True,
        ),
        sa.Column(
            "assignee_worker_id",
            sa.Integer(),
            sa.ForeignKey("workers.id", name="fk_offboarding_steps_assignee"),
            nullable=False,
        ),
        sa.Column("status", sa.String(12), nullable=False, server_default="open"),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "done_by_id",
            sa.Integer(),
            sa.ForeignKey("workers.id", name="fk_offboarding_steps_done_by"),
            nullable=True,
        ),
        sa.Column("done_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(STEP_KIND_CHECK, name="ck_offboarding_steps_kind"),
        sa.CheckConstraint(STEP_STATUS_CHECK, name="ck_offboarding_steps_status"),
        sa.CheckConstraint(SKIP_NOTE_CHECK, name="ck_offboarding_step_skip_note"),
        sa.CheckConstraint(STEP_DONE_CHECK, name="ck_offboarding_steps_done"),
        sa.CheckConstraint(STEP_ACCESS_CHECK, name="ck_offboarding_steps_access"),
    )
    op.create_index("ix_offboarding_steps_offboarding", STEPS, ["offboarding_id"])
    op.create_index(
        "ix_offboarding_steps_open_due",
        STEPS,
        ["due_at"],
        postgresql_where=sa.text("status = 'open'"),
    )

    op.drop_constraint(JOURNAL_CHECK_NAME, JOURNAL, type_="check")
    op.create_check_constraint(JOURNAL_CHECK_NAME, JOURNAL, JOURNAL_CODES_AFTER)

    seeded = conn.execute(
        sa.text(BUILTIN_ARM), {"rights": RIGHTS, "codes": BUILTIN_HOLDERS}
    ).scalar()
    archived = conn.execute(sa.text(COUNT_ARCHIVED)).scalar_one()
    print(
        "[МІГРАЦІЯ] Доступи та офбординг: чотири таблиці створено порожніми; "
        f"людей в архіві: {archived} — список офбордингу заднім числом не складається"
    )
    print(f"[МІГРАЦІЯ] Вбудованих наборів, що отримали «{MANAGE_ACCESSES}»: {seeded}")


def downgrade() -> None:
    conn = op.get_bind()
    accesses = conn.execute(sa.text(COUNT_ACCESSES)).scalar_one()
    holders = conn.execute(sa.text(COUNT_HOLDERS)).scalar_one()
    open_holders = conn.execute(sa.text(COUNT_OPEN_HOLDERS)).scalar_one()
    offboardings = conn.execute(sa.text(COUNT_OFFBOARDINGS)).scalar_one()
    open_offboardings = conn.execute(sa.text(COUNT_OPEN_OFFBOARDINGS)).scalar_one()
    steps = conn.execute(sa.text(COUNT_STEPS)).scalar_one()
    print(
        f"[МІГРАЦІЯ] Буде втрачено доступів: {accesses}, тримачів: {holders} "
        f"(відкритих: {open_holders}), списків офбордингу: {offboardings} "
        f"(відкритих: {open_offboardings}), кроків: {steps}"
    )

    lines = conn.execute(sa.text(COUNT_ACCESS_LINES)).scalar_one()
    conn.execute(sa.text(FOLD_ACCESS_LINES))
    print(f"[МІГРАЦІЯ] Рядків журналу людини «access» переведено в «other»: {lines}")
    op.drop_constraint(JOURNAL_CHECK_NAME, JOURNAL, type_="check")
    op.create_check_constraint(JOURNAL_CHECK_NAME, JOURNAL, JOURNAL_CODES_BEFORE)

    conn.execute(
        sa.text("DELETE FROM role_permissions WHERE permission_code = :right"),
        {"right": MANAGE_ACCESSES},
    )
    conn.execute(
        sa.text(
            "UPDATE workers SET "
            "granted_permissions = array_remove(granted_permissions, :right), "
            "revoked_permissions = array_remove(revoked_permissions, :right) "
            "WHERE granted_permissions && CAST(:rights AS varchar[]) "
            "OR revoked_permissions && CAST(:rights AS varchar[])"
        ),
        {"right": MANAGE_ACCESSES, "rights": RIGHTS},
    )

    op.drop_index("ix_offboarding_steps_open_due", table_name=STEPS)
    op.drop_index("ix_offboarding_steps_offboarding", table_name=STEPS)
    op.drop_table(STEPS)
    op.drop_index("uq_offboardings_open", table_name=OFFBOARDINGS)
    op.drop_table(OFFBOARDINGS)
    op.drop_index("ix_shared_access_holders_worker_open", table_name=HOLDERS)
    op.drop_index("uq_shared_access_holder_open", table_name=HOLDERS)
    op.drop_table(HOLDERS)
    op.drop_table(ACCESSES)
