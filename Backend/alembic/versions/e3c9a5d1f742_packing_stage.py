"""Packing as a scan: the fifth route stage («ЗВ-3»)

Revision ID: e3c9a5d1f742
Revises: c7e2a9f4b318
Create Date: 2026-11-15

The owner, 12.11.2026: while there are not enough scanners, packs may be
scanned at the packers only, and an order must still ship by them. Decided on
P-91 §3 (★ a) and P-127 §1 (card «В-116», ★ a).

- **`battery_units.current_stage`** gains `packed`, after `ready`
  (`ck_battery_units_stage`).
- **`stage_events.stage`** gains `packed`, the packing table's scan
  (`ck_stage_events_stage`). It is not added to the partial unique
  `uq_stage_events_unit_stage_pass`: a packed pack re-tested at «ВТК» goes
  back to `ready` and is packed again on the same pass, like a repeated
  verdict; the pack's row lock refuses a second beep.
- **`workplaces.station_kind`** gains `packing` (`ck_workplaces_station_kind`).
  The other CHECK that lists the kinds, `ck_catalog_stage_views_stage`, is
  left alone: a 3D view per stage is for the benches that build a pack, and a
  packed pack is shown in the testing view. `ck_battery_norms_task` stays
  welding and soldering: packing has no norm.
- **`production_settings.scan_packing`** boolean NOT NULL default false -- the
  deploy changes nothing -- and `ck_production_settings_route_not_empty`
  rewritten over the five flags.
- **`production_orders.shipped_stage`** may be `packed`
  (`ck_production_orders_shipped_stage`).

**Every change widens.** No row the old CHECKs admit is refused by the new
ones, so there is nothing to repair before constraining (invariant 10); each
CHECK is dropped and created again in this one transaction.

**The downgrade narrows, so it repairs first and counts each repair:** a
`packed` pack goes back to `ready` (it was checked before it was packed); the
`packed` scans are deleted -- they record nothing the older schema can say,
and calling them a verdict would invent a test; a packing table loses its kind
(NULL, the bench nobody placed in the flow); an order shipped by `packed` is
read by `ready`; and a route with packing alone ticked gets today's four back.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e3c9a5d1f742"
down_revision: str | None = "c7e2a9f4b318"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UNITS = "battery_units"
EVENTS = "stage_events"
WORKPLACES = "workplaces"
SETTINGS = "production_settings"
ORDERS = "production_orders"

CK_UNIT_STAGE = "ck_battery_units_stage"
CK_EVENT_STAGE = "ck_stage_events_stage"
CK_STATION_KIND = "ck_workplaces_station_kind"
CK_ROUTE = "ck_production_settings_route_not_empty"
CK_SHIPPED_STAGE = "ck_production_orders_shipped_stage"


def _in(values: list[str]) -> str:
    return ", ".join(f"'{value}'" for value in values)


UNIT_STAGES_OLD = [
    "printed",
    "assembled",
    "welded",
    "soldered",
    "ready",
    "defect",
    "scrapped",
    "discarded",
]
UNIT_STAGES_NEW = [*UNIT_STAGES_OLD[:5], "packed", *UNIT_STAGES_OLD[5:]]
EVENT_STAGES_OLD = ["assembled", "welded", "soldered", "tested_ok", "tested_defect", "reprint"]
EVENT_STAGES_NEW = [*EVENT_STAGES_OLD, "packed"]
KINDS_OLD = ["assembly", "welding", "soldering", "testing"]
KINDS_NEW = [*KINDS_OLD, "packing"]
SHIPPED_OLD = ["assembled", "welded", "soldered", "ready"]
SHIPPED_NEW = [*SHIPPED_OLD, "packed"]
ROUTE_OLD = "scan_assembly OR scan_welding OR scan_soldering OR scan_testing"
ROUTE_NEW = f"{ROUTE_OLD} OR scan_packing"


def _checks(unit: list[str], event: list[str], kinds: list[str], shipped: list[str], route: str):
    """Drop and create the five CHECKs over the given lists."""
    op.drop_constraint(CK_UNIT_STAGE, UNITS, type_="check")
    op.create_check_constraint(CK_UNIT_STAGE, UNITS, f"current_stage IN ({_in(unit)})")
    op.drop_constraint(CK_EVENT_STAGE, EVENTS, type_="check")
    op.create_check_constraint(CK_EVENT_STAGE, EVENTS, f"stage IN ({_in(event)})")
    op.drop_constraint(CK_STATION_KIND, WORKPLACES, type_="check")
    op.create_check_constraint(
        CK_STATION_KIND, WORKPLACES, f"station_kind IS NULL OR station_kind IN ({_in(kinds)})"
    )
    op.drop_constraint(CK_SHIPPED_STAGE, ORDERS, type_="check")
    op.create_check_constraint(
        CK_SHIPPED_STAGE,
        ORDERS,
        f"shipped_stage IS NULL OR shipped_stage IN ({_in(shipped)})",
    )
    op.drop_constraint(CK_ROUTE, SETTINGS, type_="check")
    op.create_check_constraint(CK_ROUTE, SETTINGS, route)


def upgrade() -> None:
    op.execute(
        f"ALTER TABLE {SETTINGS} ADD COLUMN IF NOT EXISTS scan_packing BOOLEAN NOT NULL "
        "DEFAULT false"
    )
    # A column somebody added by hand may be nullable and default-less.
    bind = op.get_bind()
    filled = bind.execute(
        sa.text(f"UPDATE {SETTINGS} SET scan_packing = false WHERE scan_packing IS NULL")
    ).rowcount
    op.execute(
        f"ALTER TABLE {SETTINGS} ALTER COLUMN scan_packing SET DEFAULT false, "
        "ALTER COLUMN scan_packing SET NOT NULL"
    )
    _checks(UNIT_STAGES_NEW, EVENT_STAGES_NEW, KINDS_NEW, SHIPPED_NEW, ROUTE_NEW)
    print(
        "[МІГРАЦІЯ] Пакування як етап: етап «Упаковано», стіл пакування, п'ята галочка "
        f"(вимкнена); порожніх позначок пакування заповнено {filled}"
    )


def downgrade() -> None:
    bind = op.get_bind()

    def run(sql: str) -> int:
        return bind.execute(sa.text(sql)).rowcount or 0

    unpacked = run(f"UPDATE {UNITS} SET current_stage = 'ready' WHERE current_stage = 'packed'")
    scans = run(f"DELETE FROM {EVENTS} WHERE stage = 'packed'")
    tables = run(f"UPDATE {WORKPLACES} SET station_kind = NULL WHERE station_kind = 'packing'")
    orders = run(f"UPDATE {ORDERS} SET shipped_stage = 'ready' WHERE shipped_stage = 'packed'")
    routes = run(
        f"UPDATE {SETTINGS} SET scan_assembly = true, scan_welding = true, "
        f"scan_soldering = true, scan_testing = true WHERE NOT ({ROUTE_OLD})"
    )
    _checks(UNIT_STAGES_OLD, EVENT_STAGES_OLD, KINDS_OLD, SHIPPED_OLD, ROUTE_OLD)
    op.drop_column(SETTINGS, "scan_packing")
    print(
        "[МІГРАЦІЯ] Пакування як етап прибрано: "
        f"упакованих виробів повернуто до «Готово» {unpacked}, "
        f"сканів пакування видалено {scans}, "
        f"столів пакування без типу {tables}, "
        f"замовлень із відвантаженням за пакуванням переведено на ВТК {orders}, "
        f"маршрутів лише з пакуванням відновлено {routes}"
    )
