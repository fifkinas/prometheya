"""Every device's contact by day, every silence, every start of the backend («ЗС-1a»)

Revision ID: c6e1a9f4d273
Revises: b9d5f3a1c7e2
Create Date: 2026-12-24

The plan is P-250. A silence was noted per TABLE, over two minutes, for 72
hours: a living tablet hid a dead PC, a table that never beat read as one
«без обривів», and nobody could name the cause. Three tables:

  * **`station_contact_days`**: one row a device, Kyiv day and table: how many
    beats came, the first and the last, the page's `boot_id` and how many there
    were. This is the exposure: only a device with a row was on contact that
    day. The key is (`device_id`, `day`, `workplace_code`), '' for a tablet at
    no table, and there is no serial id: the row is upserted every minute, and
    an upsert burns a sequence value each time. `last_addr` is the address a
    PC's beats came from, the only thing that joins the page's own id to a row
    of `print_agents` once the page is silent. `rssi_min`, `rssi_sum` and
    `rssi_n` are the day's Wi-Fi signal, for «Т-17b» of P-234: nothing writes
    them yet, and creating them here saves a second migration of the table.
  * **`backend_starts`**: one row at every start of the app, so a loss can be
    told from a deploy for good.
  * **`station_contact_losses`**: one row a loss, whole from the start: this
    half writes only the server's own rows (`source` 'server'), the page's
    records join in «ЗС-1b». `ck_station_contact_losses_cause_source` keeps
    what only a page can know ('network', 'server', 'stall') off the server's
    rows and the other way round; 'dark' is the server's word for a tablet
    whose screen plan kept it dark. `uq_station_contact_losses_server` is
    partial: two beats that judge the same silence write one row.

The device's id and the table's code are TEXT, and there is no key to
`station_tablets`: «Забути планшет» deletes the tablet's row and its history
stays. `workplace_id` is SET NULL for the same reason.

**No repair.** The tables are new and start empty; nothing is guessed about the
days before.

**The downgrade** counts what it forgets and drops the three.

Every value is spelled out rather than imported from `core.*`
(`f1b3c5e7a802:61-63`); no SQL here is built from anything but constants.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "c6e1a9f4d273"
down_revision: str | Sequence[str] | None = "b9d5f3a1c7e2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DAYS = "station_contact_days"
STARTS = "backend_starts"
LOSSES = "station_contact_losses"

KIND_CHECK = "device_kind IN ('tablet', 'pc')"
CAUSE_CHECK = "cause IN ('network', 'server', 'stall', 'restart', 'dark', 'unknown')"
SOURCE_CHECK = "source IN ('page', 'server')"
CAUSE_SOURCE_CHECK = "(source = 'page') = (cause IN ('network', 'server', 'stall'))"
CLIENT_ID_CHECK = "(client_id IS NOT NULL) = (source = 'page')"
# An access point's id, as P-234 keeps it: a MAC in lower case.
MAC = "'^[0-9a-f]{2}(:[0-9a-f]{2}){5}$'"
AP_CHECK = f"(ap_before IS NULL OR ap_before ~ {MAC}) AND (ap_after IS NULL OR ap_after ~ {MAC})"


def _moment(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False)


def _flag(name: str) -> sa.Column:
    return sa.Column(name, sa.Boolean(), nullable=False, server_default=sa.text("false"))


def _table_key(name: str) -> sa.Column:
    return sa.Column(
        "workplace_id",
        sa.Integer(),
        sa.ForeignKey("workplaces.id", name=name, ondelete="SET NULL"),
        nullable=True,
    )


def upgrade() -> None:
    op.create_table(
        DAYS,
        sa.Column("device_id", sa.Text(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("workplace_code", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("device_kind", sa.String(8), nullable=False),
        _table_key("fk_station_contact_days_workplace"),
        sa.Column("beats", sa.Integer(), nullable=False),
        _moment("first_beat_at"),
        _moment("last_beat_at"),
        sa.Column("last_addr", sa.String(45), nullable=True),
        sa.Column("boot_id", sa.Text(), nullable=True),
        sa.Column("boots", sa.Integer(), nullable=False, server_default=sa.text("0")),
        _flag("reports_losses"),
        sa.Column("records_dropped", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("rssi_min", sa.SmallInteger(), nullable=True),
        sa.Column("rssi_sum", sa.Integer(), nullable=True),
        sa.Column("rssi_n", sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint("device_id", "day", "workplace_code"),
        sa.CheckConstraint(KIND_CHECK, name="ck_station_contact_days_kind"),
        sa.CheckConstraint("beats >= 1", name="ck_station_contact_days_beats"),
        sa.CheckConstraint("last_beat_at >= first_beat_at", name="ck_station_contact_days_order"),
        sa.CheckConstraint(
            "boots >= 0 AND records_dropped >= 0", name="ck_station_contact_days_counts"
        ),
        sa.CheckConstraint(
            "rssi_min IS NULL OR rssi_min BETWEEN -120 AND 0", name="ck_station_contact_days_rssi"
        ),
    )
    op.create_index("ix_station_contact_days_day", DAYS, ["day"])
    op.create_table(
        STARTS,
        _moment("started_at"),
        sa.Column("version", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("started_at"),
    )
    op.create_table(
        LOSSES,
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("device_id", sa.Text(), nullable=False),
        sa.Column("device_kind", sa.String(8), nullable=False),
        _table_key("fk_station_contact_losses_workplace"),
        sa.Column("workplace_code", sa.Text(), nullable=False),
        _moment("started_at"),
        _moment("ended_at"),
        sa.Column("cause", sa.String(16), nullable=False),
        sa.Column("source", sa.String(8), nullable=False),
        _flag("gateway_answered"),
        _flag("backend_started_inside"),
        _flag("spans_reload"),
        sa.Column("battery_before", sa.SmallInteger(), nullable=True),
        sa.Column("battery_after", sa.SmallInteger(), nullable=True),
        sa.Column("plugged_before", sa.Boolean(), nullable=True),
        sa.Column("plugged_after", sa.Boolean(), nullable=True),
        sa.Column("screen_before", sa.Boolean(), nullable=True),
        sa.Column("screen_after", sa.Boolean(), nullable=True),
        sa.Column("ap_before", sa.String(17), nullable=True),
        sa.Column("ap_after", sa.String(17), nullable=True),
        sa.UniqueConstraint("client_id", name="uq_station_contact_losses_client"),
        sa.CheckConstraint(KIND_CHECK, name="ck_station_contact_losses_kind"),
        sa.CheckConstraint("workplace_code <> ''", name="ck_station_contact_losses_table"),
        sa.CheckConstraint("ended_at >= started_at", name="ck_station_contact_losses_order"),
        sa.CheckConstraint(CAUSE_CHECK, name="ck_station_contact_losses_cause"),
        sa.CheckConstraint(SOURCE_CHECK, name="ck_station_contact_losses_source"),
        sa.CheckConstraint(CAUSE_SOURCE_CHECK, name="ck_station_contact_losses_cause_source"),
        sa.CheckConstraint(CLIENT_ID_CHECK, name="ck_station_contact_losses_client_iff_page"),
        sa.CheckConstraint(
            "(battery_before IS NULL OR battery_before BETWEEN 0 AND 100) "
            "AND (battery_after IS NULL OR battery_after BETWEEN 0 AND 100)",
            name="ck_station_contact_losses_battery",
        ),
        sa.CheckConstraint(AP_CHECK, name="ck_station_contact_losses_ap"),
    )
    op.create_index(
        "uq_station_contact_losses_server",
        LOSSES,
        ["device_id", "started_at"],
        unique=True,
        postgresql_where=sa.text("source = 'server'"),
    )
    op.create_index(
        "ix_station_contact_losses_table_started", LOSSES, ["workplace_code", "started_at"]
    )
    op.create_index("ix_station_contact_losses_started", LOSSES, ["started_at"])
    print(f"[МІГРАЦІЯ] Зв'язок пристроїв столів ({DAYS}, {LOSSES}, {STARTS}) створено, порожньо")


def downgrade() -> None:
    conn = op.get_bind()
    losses = conn.execute(sa.text("SELECT count(*) FROM station_contact_losses")).scalar_one()
    days = conn.execute(sa.text("SELECT count(*) FROM station_contact_days")).scalar_one()
    starts = conn.execute(sa.text("SELECT count(*) FROM backend_starts")).scalar_one()
    print(
        f"[МІГРАЦІЯ] Буде втрачено: обривів {losses}, днів зв'язку пристроїв {days}, "
        f"запусків сервера {starts}"
    )
    op.drop_index("ix_station_contact_losses_started", table_name=LOSSES)
    op.drop_index("ix_station_contact_losses_table_started", table_name=LOSSES)
    op.drop_index("uq_station_contact_losses_server", table_name=LOSSES)
    op.drop_table(LOSSES)
    op.drop_table(STARTS)
    op.drop_index("ix_station_contact_days_day", table_name=DAYS)
    op.drop_table(DAYS)
