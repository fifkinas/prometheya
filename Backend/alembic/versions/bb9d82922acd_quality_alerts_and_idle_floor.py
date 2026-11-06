"""Quality signals, their thresholds, and the idle floor at 15 («АВ-1», «АВ-2», P-78)

Revision ID: bb9d82922acd
Revises: e4a7c2f91d58
Create Date: 2026-11-06

Three thresholds on `production_settings`, edited on «Якість»:
`defect_alert_percent` (10, 1..50), `defect_alert_window_days` (7, 1..31) and
`refusal_streak` (3, 2..10). Each arrives with its default on the one row, and
the defaults satisfy their checks.

The table `quality_alerts`: one row per signal the floor was sent -- a person's
defect share, an article's, a table's streak of refused scans -- with the
figures it carried, the sentence and how many chats it reached. Every key is
SET NULL: a row about a signal never stops a card being archived or a table
retired. Nothing deletes from it («Ш»).

`ix_stage_events_workplace_scanned`: «the last scan at this table», which the
streak reads at every refused scan.

**The idle floor goes from 30 to 15 minutes** (`ck_production_settings_idle_after`
dropped and created again under its name). A widening, so a database that kept
the old check needs nothing; one whose check somebody dropped by hand may hold a
value outside 15..480, and that value is clamped into the range and counted
before the check comes back (invariant 10). The plant's own value is NOT
changed: 120 stays 120 until the owner sets another.

The downgrade forgets the signals and the three thresholds, and says how many;
an idle threshold under 30 goes up to 30, counted, so the old check can return.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "bb9d82922acd"
down_revision: str | None = "e4a7c2f91d58"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "production_settings"
ALERTS = "quality_alerts"
SCANS = "stage_events"

CK_PERCENT = "ck_production_settings_defect_alert_percent"
CK_WINDOW = "ck_production_settings_defect_alert_window"
CK_STREAK = "ck_production_settings_refusal_streak"
CK_IDLE = "ck_production_settings_idle_after"

IDLE_FLOOR = 15
IDLE_OLD_FLOOR = 30
IDLE_CEILING = 480

CK_KIND = "ck_quality_alerts_kind"
CK_RECIPIENTS = "ck_quality_alerts_recipients"
FK_WORKER = "fk_quality_alerts_worker"
FK_BATTERY = "fk_quality_alerts_battery"
FK_WORKPLACE = "fk_quality_alerts_workplace"
IX_AT = "ix_quality_alerts_at"
IX_SCANS = "ix_stage_events_workplace_scanned"


def upgrade() -> None:
    bind = op.get_bind()
    op.add_column(
        TABLE,
        sa.Column(
            "defect_alert_percent", sa.Integer(), server_default=sa.text("10"), nullable=False
        ),
    )
    op.add_column(
        TABLE,
        sa.Column(
            "defect_alert_window_days", sa.Integer(), server_default=sa.text("7"), nullable=False
        ),
    )
    op.add_column(
        TABLE,
        sa.Column("refusal_streak", sa.Integer(), server_default=sa.text("3"), nullable=False),
    )
    op.create_check_constraint(CK_PERCENT, TABLE, "defect_alert_percent BETWEEN 1 AND 50")
    op.create_check_constraint(CK_WINDOW, TABLE, "defect_alert_window_days BETWEEN 1 AND 31")
    op.create_check_constraint(CK_STREAK, TABLE, "refusal_streak BETWEEN 2 AND 10")

    # Repair, then constrain: only a hand-dropped check can have let a value
    # outside the new range in; it is clamped to the nearer end and counted.
    op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT IF EXISTS {CK_IDLE}")
    clamped = bind.execute(
        sa.text(
            f"UPDATE {TABLE} "
            "SET idle_after_minutes = LEAST(GREATEST(idle_after_minutes, :lo), :hi) "
            "WHERE idle_after_minutes NOT BETWEEN :lo AND :hi"
        ),
        {"lo": IDLE_FLOOR, "hi": IDLE_CEILING},
    ).rowcount
    op.create_check_constraint(
        CK_IDLE, TABLE, f"idle_after_minutes BETWEEN {IDLE_FLOOR} AND {IDLE_CEILING}"
    )

    op.create_table(
        ALERTS,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("kind", sa.String(length=8), nullable=False),
        sa.Column(
            "worker_id",
            sa.Integer(),
            sa.ForeignKey("workers.id", name=FK_WORKER, ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "battery_id",
            sa.Integer(),
            sa.ForeignKey("battery_configs.id", name=FK_BATTERY, ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "workplace_id",
            sa.Integer(),
            sa.ForeignKey("workplaces.id", name=FK_WORKPLACE, ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("window_days", sa.SmallInteger(), nullable=True),
        sa.Column("defects", sa.Integer(), nullable=False),
        sa.Column("total", sa.Integer(), nullable=True),
        sa.Column("percent", sa.Numeric(5, 1), nullable=True),
        sa.Column("threshold", sa.Integer(), nullable=False),
        sa.Column("text", sa.String(length=1000), nullable=False),
        sa.Column("recipients", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.CheckConstraint("kind IN ('person', 'article', 'streak')", name=CK_KIND),
        sa.CheckConstraint("recipients >= 0", name=CK_RECIPIENTS),
    )
    op.create_index(IX_AT, ALERTS, ["at"])
    op.create_index(IX_SCANS, SCANS, ["workplace_id", "scanned_at"])
    print(
        "[МІГРАЦІЯ] Сигнали якості: пороги 10 %, 7 дн., 3 відмови; таблицю сигналів створено; "
        f"поріг простою від {IDLE_FLOOR} хв, виправлено значень {clamped}"
    )


def downgrade() -> None:
    bind = op.get_bind()
    alerts = bind.execute(sa.text(f"SELECT count(*) FROM {ALERTS}")).scalar_one()
    row = bind.execute(
        sa.text(
            f"SELECT defect_alert_percent, defect_alert_window_days, refusal_streak FROM {TABLE}"
        )
    ).first()
    op.drop_index(IX_SCANS, table_name=SCANS)
    op.drop_index(IX_AT, table_name=ALERTS)
    op.drop_table(ALERTS)
    op.drop_constraint(CK_STREAK, TABLE, type_="check")
    op.drop_constraint(CK_WINDOW, TABLE, type_="check")
    op.drop_constraint(CK_PERCENT, TABLE, type_="check")
    op.drop_column(TABLE, "refusal_streak")
    op.drop_column(TABLE, "defect_alert_window_days")
    op.drop_column(TABLE, "defect_alert_percent")

    op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT IF EXISTS {CK_IDLE}")
    raised = bind.execute(
        sa.text(f"UPDATE {TABLE} SET idle_after_minutes = :lo WHERE idle_after_minutes < :lo"),
        {"lo": IDLE_OLD_FLOOR},
    ).rowcount
    op.create_check_constraint(
        CK_IDLE, TABLE, f"idle_after_minutes BETWEEN {IDLE_OLD_FLOOR} AND {IDLE_CEILING}"
    )
    thresholds = (
        f"пороги були {row[0]} %, {row[1]} дн., відмов поспіль {row[2]}"
        if row is not None
        else "рядка налаштувань не було"
    )
    print(
        f"[МІГРАЦІЯ] Сигнали якості: забуто сигналів {alerts}; {thresholds}; "
        f"поріг простою піднято до {IDLE_OLD_FLOOR} хв у рядках {raised}"
    )
