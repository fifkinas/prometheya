"""Hik-Connect for Teams: the staff mirrored into the face-access portal

Revision ID: d7c3a9e5f182
Revises: c5e8a2f4d716
Create Date: 2026-10-17

Batch «ХК», item «ХК-1» (the owner on 17.10.2026: pull everybody who works
here into hik-connect.com automatically). The door's face
terminal is run from the Hikvision cloud portal, and until now every hire and
every leaver was typed into it by hand -- a dismissed worker kept the door until
somebody remembered. Two tables:

  * **`hik_persons`** -- one row per person the ERP knows in the portal: the
    platform's own person id (`hik_person_id`, `uq_hik_persons_person_id`) --
    the row's identity, since the API may not let the caller set the code
    (amendment B) -- and the portal's identifier beside it (`hik_code`,
    «Идентификатор»: `E0000123` for a person the ERP or the Excel bridge made,
    `Prs0000002` for one linked from the six typed in by hand; NULL when the
    portal keeps none, and UNIQUE where it is set -- Postgres lets many NULLs
    by), the worker it stands for (`worker_id`, NULL for a portal person nobody
    linked), the state of the mirror (`status`, `ck_hik_persons_status`:
    pending, active, revoked, failed, foreign, ignored, absent), what was last
    written (the name, the photo version, the access level), how the door was
    taken away (`revoked_via`, `ck_hik_persons_revoked_via`: the effective
    period, the move to «Архів», or the person's own level -- amendment D: the
    level sits on the department, so the restore must undo whichever way was
    used) and the retry ladder (`attempts`, `next_attempt_at`, `last_error`).
    An index on `status`: the reconciler and the card read it by state.
  * **`hik_settings`** -- one row (`ck_hik_settings_singleton`): the switch, the
    department and the access level everybody is given, and the department
    without access an archived person is moved to when the portal has no
    effective period (`archive_department_*`, picked on the card; the ERP never
    creates a department). Not seeded: until the director opens the card nothing
    is on, and the service reads a missing row as «вимкнено».

**No repair.** Both tables are new and nothing on the plant ever wrote either by
hand, so there is nothing to adopt (the design of 17.10.2026, §1). The worker
key has no cascade: people are archived, never deleted («Ш-3»), and an archived
person keeps their row -- the portal keeps their record too, only the access goes.

**The downgrade drops both tables** and counts what goes: the portal keeps its
own copy of every person, so one release back the plant is where it was before
this batch -- the portal run by hand.

Every value is spelled out rather than imported from `core.*`
(`f1b3c5e7a802:61-63`); no SQL here is built from anything but constants.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d7c3a9e5f182"
down_revision: str | None = "c5e8a2f4d716"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PERSONS = "hik_persons"
SETTINGS = "hik_settings"

# The seven states of a mirror row, frozen here as of 17.10.2026
# (`core/hik_codes.STATUSES` is the code's copy; a test keeps the two equal).
STATUS_CHECK = (
    "status IN ('pending', 'active', 'revoked', 'failed', 'foreign', 'ignored', 'absent')"
)
# The three ways a door is taken away (`services/hik_sync.VIA_*`), NULL while
# nothing was taken.
REVOKED_VIA_CHECK = "revoked_via IS NULL OR revoked_via IN ('validity', 'department', 'level')"

COUNT_PERSONS = "SELECT count(*) FROM hik_persons"
COUNT_ACTIVE = "SELECT count(*) FROM hik_persons WHERE status = 'active'"
SETTINGS_STATE = "SELECT enabled FROM hik_settings WHERE id = 1"


def upgrade() -> None:
    op.create_table(
        PERSONS,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "worker_id",
            sa.Integer(),
            sa.ForeignKey("workers.id", name="fk_hik_persons_worker"),
            nullable=True,
        ),
        sa.Column("hik_code", sa.String(32), nullable=True),
        sa.Column("hik_person_id", sa.String(64), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("synced_name", sa.String(200), nullable=True),
        sa.Column("face_version", sa.Integer(), nullable=True),
        sa.Column("face_seen", sa.Boolean(), nullable=True),
        sa.Column("access_level_id", sa.String(64), nullable=True),
        sa.Column("revoked_via", sa.String(16), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(300), nullable=True),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("worker_id", name="uq_hik_persons_worker"),
        sa.UniqueConstraint("hik_code", name="uq_hik_persons_code"),
        sa.UniqueConstraint("hik_person_id", name="uq_hik_persons_person_id"),
        sa.CheckConstraint(STATUS_CHECK, name="ck_hik_persons_status"),
        sa.CheckConstraint(REVOKED_VIA_CHECK, name="ck_hik_persons_revoked_via"),
    )
    op.create_index("ix_hik_persons_status", PERSONS, ["status"])

    op.create_table(
        SETTINGS,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("department_id", sa.String(64), nullable=True),
        sa.Column("department_name", sa.String(120), nullable=True),
        sa.Column("access_level_id", sa.String(64), nullable=True),
        sa.Column("access_level_name", sa.String(120), nullable=True),
        sa.Column("archive_department_id", sa.String(64), nullable=True),
        sa.Column("archive_department_name", sa.String(200), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=True,
            server_default=sa.func.now(),
        ),
        sa.Column("updated_by", sa.String(120), nullable=True),
        sa.CheckConstraint("id = 1", name="ck_hik_settings_singleton"),
    )
    print("[МІГРАЦІЯ] Таблиці Hik-Connect створено порожніми: синхронізацію вимкнено")


def downgrade() -> None:
    conn = op.get_bind()
    persons = conn.execute(sa.text(COUNT_PERSONS)).scalar_one()
    active = conn.execute(sa.text(COUNT_ACTIVE)).scalar_one()
    enabled = conn.execute(sa.text(SETTINGS_STATE)).scalar()
    if persons:
        print(
            f"[МІГРАЦІЯ] Буде втрачено записів Hik-Connect: {persons} (з доступом: {active}); "
            "у порталі люди залишаються"
        )
    else:
        print("[МІГРАЦІЯ] Записів Hik-Connect не було — втрачати нічого")
    if enabled:
        print("[МІГРАЦІЯ] Синхронізацію Hik-Connect було увімкнено — далі портал ведуть вручну")
    op.drop_index("ix_hik_persons_status", table_name=PERSONS)
    op.drop_table(PERSONS)
    op.drop_table(SETTINGS)
