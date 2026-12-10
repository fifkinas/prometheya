"""«ЗВ-5c»: the plant-wide scan ticks leave, `production_settings.scan_*` dropped

Revision ID: c3f8a1d6e924
Revises: c5e9a3d71f24
Create Date: 2026-12-10

Plan P-183, step S5. Since «ЗВ-5» (b8f4d2e6a917, on the plant since run 451)
every order carries its own five ticks and nothing reads the plant's row: the
columns stayed one release only so the deploy's rollback could run the old
image on the new schema. That release has shipped, so they go:

- `ck_production_settings_route_not_empty` is dropped;
- `production_settings.scan_assembly`, `scan_welding`, `scan_soldering`,
  `scan_testing`, `scan_packing` are dropped.

**Repair, then constrain** (invariant 10): nothing is constrained, only
removed. Every statement is `IF EXISTS`, so a database where somebody already
dropped a column or the CHECK by hand migrates all the same. The upgrade says
whether the plant's row held a route other than the whole line -- the one
thing this revision forgets, and a thing no screen has shown since «ЗВ-5».

**The downgrade** gives a rollback image the columns it declares: the five
booleans come back NOT NULL with their old defaults (the four work stages
true, packing false) -- the whole line, which is what «ЗВ-5»'s image reports
anyway -- and the CHECK comes back with them, so the revisions below can
narrow or drop it as they always did.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c3f8a1d6e924"
down_revision: str | Sequence[str] | None = "c5e9a3d71f24"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SETTINGS = "production_settings"
CK_ROUTE = "ck_production_settings_route_not_empty"

# Column → its old server default, in the line's order (`core.route.KINDS`).
DEFAULTS: dict[str, bool] = {
    "scan_assembly": True,
    "scan_welding": True,
    "scan_soldering": True,
    "scan_testing": True,
    "scan_packing": False,
}
COLUMNS = list(DEFAULTS)


def _sql_bool(value: bool) -> str:
    return "true" if value else "false"


# Built once from the literal table above: SQL a migration builds with an
# f-string interpolates constants only (`tests/test_sql_surface.py`).
ROUTE_SQL = " OR ".join(COLUMNS)
DROP_SQL = ", ".join(f"DROP COLUMN IF EXISTS {column}" for column in COLUMNS)
ADD_SQL = ", ".join(
    f"ADD COLUMN IF NOT EXISTS {column} BOOLEAN NOT NULL DEFAULT {_sql_bool(default)}"
    for column, default in DEFAULTS.items()
)


def _plant_route(bind: sa.engine.Connection) -> str:
    """The plant row's ticks as the upgrade found them, for the one log line.

    Read as one JSON object, so a column somebody already dropped by hand is
    simply absent rather than a failed SELECT.
    """
    row = bind.execute(sa.text(f"SELECT to_jsonb(s) FROM {SETTINGS} s WHERE id = 1")).scalar()
    if row is None:
        return "no settings row"
    kept = [column for column in COLUMNS if column in row]
    if not kept:
        return "no tick column left"
    differs = any(
        row[column] is not None and bool(row[column]) != DEFAULTS[column] for column in kept
    )
    ticked = [column.removeprefix("scan_") for column in kept if row[column]]
    return f"{'not ' if differs else ''}the whole line ({', '.join(ticked) or 'nothing'})"


def upgrade() -> None:
    bind = op.get_bind()
    found = _plant_route(bind)
    op.execute(f"ALTER TABLE {SETTINGS} DROP CONSTRAINT IF EXISTS {CK_ROUTE}")
    op.execute(f"ALTER TABLE {SETTINGS} {DROP_SQL}")
    print(
        "[MIGRATION] production_settings.scan_* dropped; "
        f"the plant row's forgotten route was {found}"
    )


def downgrade() -> None:
    op.execute(f"ALTER TABLE {SETTINGS} {ADD_SQL}")
    op.execute(f"ALTER TABLE {SETTINGS} DROP CONSTRAINT IF EXISTS {CK_ROUTE}")
    op.create_check_constraint(CK_ROUTE, SETTINGS, ROUTE_SQL)
    print("[MIGRATION] production_settings.scan_* restored as the whole line")
