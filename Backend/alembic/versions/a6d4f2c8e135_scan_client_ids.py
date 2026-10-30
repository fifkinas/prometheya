"""The station's id for a beep on scans and refusals («СК-20»)

Revision ID: a6d4f2c8e135
Revises: c7e4a1f9d362
Create Date: 2026-10-30

The owner, 29.10.2026: the server dies or deploys, the scans are kept on the
station and sent by themselves when the server is back. A resend must be
answered with what the first send recorded, never with a second row:

  * **`stage_events.client_id`** UUID NULL, unique where not NULL
    (`uq_stage_events_client_id`, a partial unique index).
  * **`scan_refusals.client_id`** UUID NULL, unique where not NULL
    (`uq_scan_refusals_client_id`), and **`scan_refusals.http_status`**
    SMALLINT NULL, a 4xx when set (`ck_scan_refusals_http_status`) -- the
    status the station was answered, so a replay repeats it exactly.
  * **`ix_workplace_bindings_workplace_bound`** on `(workplace_id, bound_at)`:
    the first read of a table's closed bindings («who held it at time T»,
    `production_reads.binding_at`).

**No repair.** Every column arrives NULL, and NULL satisfies the CHECK and
both partial uniques.

**The downgrade** counts the scans and refusals whose id it forgets, then
drops the index, the constraint and the columns. The rows themselves stay.

Every value is spelled out rather than imported from `core.*`; no SQL here is
built from anything but constants.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a6d4f2c8e135"
down_revision: str | None = "c7e4a1f9d362"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EVENTS = "stage_events"
REFUSALS = "scan_refusals"
BINDINGS = "workplace_bindings"
EVENTS_UNIQUE = "uq_stage_events_client_id"
REFUSALS_UNIQUE = "uq_scan_refusals_client_id"
STATUS_CHECK_NAME = "ck_scan_refusals_http_status"
STATUS_CHECK = "http_status IS NULL OR http_status BETWEEN 400 AND 499"
BOUND_INDEX = "ix_workplace_bindings_workplace_bound"
HAS_ID = "client_id IS NOT NULL"


def upgrade() -> None:
    op.add_column(EVENTS, sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_index(
        EVENTS_UNIQUE, EVENTS, ["client_id"], unique=True, postgresql_where=sa.text(HAS_ID)
    )
    op.add_column(REFUSALS, sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column(REFUSALS, sa.Column("http_status", sa.SmallInteger(), nullable=True))
    op.create_check_constraint(STATUS_CHECK_NAME, REFUSALS, STATUS_CHECK)
    op.create_index(
        REFUSALS_UNIQUE, REFUSALS, ["client_id"], unique=True, postgresql_where=sa.text(HAS_ID)
    )
    op.create_index(BOUND_INDEX, BINDINGS, ["workplace_id", "bound_at"])
    print("[МІГРАЦІЯ] Сканування та відмови отримали ідентифікатор пристрою; ремонт не потрібен")


def downgrade() -> None:
    bind = op.get_bind()
    events = bind.execute(sa.text(f"SELECT count(*) FROM {EVENTS} WHERE {HAS_ID}")).scalar_one()
    refusals = bind.execute(sa.text(f"SELECT count(*) FROM {REFUSALS} WHERE {HAS_ID}")).scalar_one()
    print(f"[МІГРАЦІЯ] Буде забуто ідентифікаторів пристрою у скануваннях: {events}")
    print(f"[МІГРАЦІЯ] Буде забуто ідентифікаторів пристрою у відмовах: {refusals}")
    op.drop_index(BOUND_INDEX, table_name=BINDINGS)
    op.drop_index(REFUSALS_UNIQUE, table_name=REFUSALS)
    op.drop_constraint(STATUS_CHECK_NAME, REFUSALS, type_="check")
    op.drop_column(REFUSALS, "http_status")
    op.drop_column(REFUSALS, "client_id")
    op.drop_index(EVENTS_UNIQUE, table_name=EVENTS)
    op.drop_column(EVENTS, "client_id")
