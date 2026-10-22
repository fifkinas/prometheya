"""Proves the warehouse adds up: Σ shelves = total, for every material («Ж-4a»).

Since the warehouses landed a material's stock lives on shelves
(`material_stocks`, one per warehouse) and `materials.current_stock` is their
sum. Every writer goes through `services/warehouse_ledger.apply`, which moves
the total and one shelf in the same transaction; this is the check that
nothing else did. It also checks that every transfer is two ledger rows of one
group that cancel out — a transfer with one leg is stock created or destroyed.

    DATABASE_URL=postgresql+psycopg://user:pass@host:5432/db python scripts/check_stock_totals.py

Exit 0 when everything adds up; exit 1 with the list otherwise (and when the
database is older than the shelves). Reads only — it never repairs; the repair
of a drifted total is a decision about which number is true, and that is a
person's.
"""

from __future__ import annotations

import os
import sys
from decimal import Decimal

# The same reading as `warehouse_ledger.totals_mismatch`, in plain SQL so the
# script needs nothing from the application.
MISMATCH_SQL = """
SELECT m.id, m.name, m.current_stock, coalesce(s.on_shelves, 0) AS on_shelves
FROM materials m
LEFT JOIN (
    SELECT material_id, sum(quantity) AS on_shelves
    FROM material_stocks
    GROUP BY material_id
) s ON s.material_id = m.id
WHERE m.current_stock <> coalesce(s.on_shelves, 0)
ORDER BY m.id
"""

TRANSFER_SQL = """
SELECT transfer_group::text, count(*) AS legs, sum(amount) AS balance
FROM material_transactions
WHERE transfer_group IS NOT NULL
GROUP BY transfer_group
HAVING count(*) <> 2 OR sum(amount) <> 0
ORDER BY transfer_group
"""

SHELVES_EXIST_SQL = "SELECT to_regclass('public.material_stocks') IS NOT NULL"


def verdict(
    mismatches: list[tuple[int, str, Decimal, Decimal]],
    broken_transfers: list[tuple[str, int, Decimal]],
) -> tuple[int, list[str]]:
    """The exit code and the lines to print, from what the two queries found."""
    lines: list[str] = []
    for material_id, name, total, on_shelves in mismatches:
        lines.append(
            f"  material {material_id} {name!r}: total {total} but the shelves hold {on_shelves}"
        )
    for group, legs, balance in broken_transfers:
        lines.append(f"  transfer {group}: {legs} leg(s) summing to {balance}, expected 2 and 0")
    if lines:
        head = (
            f"FAIL  {len(mismatches)} material(s) whose shelves do not add up to the total, "
            f"{len(broken_transfers)} broken transfer(s)"
        )
        return 1, [head, *lines]
    return 0, ["ok    every material's shelves add up to its total; every transfer has two legs"]


def _dsn() -> str:
    url = os.environ.get("DATABASE_URL", "")
    if not url:
        sys.exit("DATABASE_URL is not set")
    # SQLAlchemy's driver suffix means nothing to psycopg itself.
    for prefix in ("postgresql+psycopg://", "postgresql+asyncpg://", "postgresql+psycopg2://"):
        if url.startswith(prefix):
            return "postgresql://" + url[len(prefix) :]
    return url


def main() -> int:
    import psycopg

    with psycopg.connect(_dsn()) as conn:
        exists = conn.execute(SHELVES_EXIST_SQL).fetchone()
        if not (exists and exists[0]):
            print("FAIL  material_stocks does not exist: the database is older than «Ж-4a»")
            return 1
        mismatches = [
            (int(r[0]), str(r[1]), Decimal(r[2]), Decimal(r[3]))
            for r in conn.execute(MISMATCH_SQL).fetchall()
        ]
        broken = [
            (str(r[0]), int(r[1]), Decimal(r[2])) for r in conn.execute(TRANSFER_SQL).fetchall()
        ]
    code, lines = verdict(mismatches, broken)
    for line in lines:
        print(line)
    return code


if __name__ == "__main__":
    sys.exit(main())
