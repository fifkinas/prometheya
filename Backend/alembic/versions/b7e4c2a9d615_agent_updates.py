"""«ПГ-6b»: the table PC's agent updates itself -- the attempts, the hold, the switch.

Revision ID: b7e4c2a9d615
Revises: 8fce5dea8225
Create Date: 2026-11-28

Plan P-175 D10/D11 (28.11.2026). Three things, all new:

* `agent_updates` -- one row per attempt to move a PC's agent to a newer
  version (`offered` → `staged` → `done` | `failed` | `refused` | `deferred`),
  CHECKs on `by` and `state`, the history index `(agent_id, offered_at)` and
  the partial unique index «one open attempt per PC». CASCADE from
  `print_agents`, like `station_devices`: a PC is forgotten only when revoked
  or never enrolled, and its updates go with its devices.
* `print_agents.update_hold` -- «Не оновлювати цей ПК», false.
* `production_settings.agent_auto_update` (true: an offer can reach only an
  agent of 1.3 or newer, and those exist only after the hand install) and
  `agent_canary_id` (NULL: the lowest id among the PCs that update
  themselves), on the plant's settings row beside its other switches.

**Nothing to repair** (invariant 10): a new table, and two columns with
defaults that satisfy every new constraint on every existing row. No row is
read or rewritten. Every named key has its sentence in `CONSTRAINT_MESSAGES`.
The downgrade drops all of it, and with it the record of every attempt.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b7e4c2a9d615"
down_revision: str | Sequence[str] | None = "8fce5dea8225"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "agent_updates"
AGENTS = "print_agents"
SETTINGS = "production_settings"
FK_AGENT = "fk_agent_updates_agent"
CK_BY = "ck_agent_updates_by"
CK_STATE = "ck_agent_updates_state"
IX_HISTORY = "ix_agent_updates_agent_offered"
UQ_OPEN = "uq_agent_updates_one_open"
FK_CANARY = "fk_production_settings_agent_canary"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("agent_id", sa.Integer(), nullable=False),
        sa.Column("from_version", sa.String(20), nullable=False),
        sa.Column("to_version", sa.String(20), nullable=False),
        sa.Column("by", sa.String(8), nullable=False),
        sa.Column("actor_name", sa.String(), nullable=True),
        sa.Column(
            "offered_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("staged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("state", sa.String(10), nullable=False),
        sa.Column("reason", sa.String(16), nullable=True),
        sa.ForeignKeyConstraint(["agent_id"], [f"{AGENTS}.id"], name=FK_AGENT, ondelete="CASCADE"),
        sa.CheckConstraint("by IN ('auto', 'button')", name=CK_BY),
        sa.CheckConstraint(
            "state IN ('offered', 'staged', 'done', 'failed', 'refused', 'deferred')",
            name=CK_STATE,
        ),
    )
    op.create_index(IX_HISTORY, TABLE, ["agent_id", "offered_at"])
    op.create_index(
        UQ_OPEN,
        TABLE,
        ["agent_id"],
        unique=True,
        postgresql_where=sa.text("state IN ('offered', 'staged')"),
    )
    op.add_column(
        AGENTS,
        sa.Column("update_hold", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column(
        SETTINGS,
        sa.Column(
            "agent_auto_update", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
    )
    op.add_column(SETTINGS, sa.Column("agent_canary_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        FK_CANARY, SETTINGS, AGENTS, ["agent_canary_id"], ["id"], ondelete="SET NULL"
    )


def downgrade() -> None:
    op.drop_constraint(FK_CANARY, SETTINGS, type_="foreignkey")
    op.drop_column(SETTINGS, "agent_canary_id")
    op.drop_column(SETTINGS, "agent_auto_update")
    op.drop_column(AGENTS, "update_hold")
    op.drop_index(UQ_OPEN, table_name=TABLE)
    op.drop_index(IX_HISTORY, table_name=TABLE)
    op.drop_table(TABLE)
