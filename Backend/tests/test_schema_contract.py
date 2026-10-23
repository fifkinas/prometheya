"""
Two promises the schema makes to the rest of the system.

Both are structural rather than behavioural: they defend properties that cannot
be expressed in a type, and that a plausible change would break silently.
"""

import json
from decimal import Decimal

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, UniqueConstraint

from database.config import Base
from database.models import Material
from main import CONSTRAINT_MESSAGES

# No module-level asyncio mark: one of these tests is synchronous, and
# pytest.ini runs in asyncio_mode = auto, so the async one needs no mark either.


def test_every_constraint_has_a_ukrainian_message():
    """
    A constraint the database enforces and nobody translated shows the user a
    500 for something they could have corrected themselves.

    The constraints exist so the rules hold against anything that writes to this
    database. The handler in main.py turns a violation into a sentence a person
    on the shop floor can act on -- but only for the names it knows, and a
    constraint added next year would otherwise fall through to "internal error".
    """
    named = set()
    for table in Base.metadata.tables.values():
        for constraint in table.constraints:
            if isinstance(constraint, (CheckConstraint, UniqueConstraint)) and constraint.name:
                named.add(constraint.name)

    untranslated = sorted(named - set(CONSTRAINT_MESSAGES))
    assert not untranslated, "these constraints would reach the user as a 500: " + ", ".join(
        untranslated
    )


def test_every_unique_index_and_refusing_key_has_a_ukrainian_message():
    """
    The same promise for the two shapes `table.constraints` does not list.

    A partial unique index (one open binding per table, one weld per pass) is
    an Index, not a UniqueConstraint, and Postgres reports its name on a
    violation exactly like a constraint's. A foreign key that is neither
    CASCADE nor SET NULL refuses a delete in normal use -- a battery card with
    scanned packs, a pack with scans. Both reach a person, so both need a
    sentence. Keys that cascade or null out never refuse a delete, and a bad
    id on insert is the route's to catch, so they are left out. The audit of
    batch «З» (11.09.2026) found seven production-floor lines unguarded here.
    """
    named = set()
    for table in Base.metadata.tables.values():
        for index in table.indexes:
            if index.unique and index.name:
                named.add(index.name)
        for constraint in table.constraints:
            if not isinstance(constraint, ForeignKeyConstraint) or not constraint.name:
                continue
            if (constraint.ondelete or "NO ACTION").upper() not in ("CASCADE", "SET NULL"):
                named.add(constraint.name)

    untranslated = sorted(named - set(CONSTRAINT_MESSAGES))
    assert not untranslated, "these would reach the user as a 500: " + ", ".join(untranslated)


WAREHOUSE_TABLES = ("warehouses", "material_stocks", "material_transactions")


def test_every_key_of_the_warehouse_tables_has_a_ukrainian_message():
    """
    The warehouse's tables go one step further: every named key, CASCADE and
    SET NULL included («Ж-4a» review, 23.10.2026).

    The rule above leaves those keys out because they never refuse a delete.
    They do refuse an INSERT naming a row deleted after the service resolved
    it — a card archived and deleted between `_person()` and the ledger row —
    and on the warehouse that INSERT is a movement somebody is standing at the
    shelf waiting for. Not schema-wide yet: the other tables' keys are the
    route's to catch, as the rule above says.
    """
    named = {
        constraint.name
        for name in WAREHOUSE_TABLES
        for constraint in Base.metadata.tables[name].constraints
        if isinstance(constraint, ForeignKeyConstraint) and constraint.name
    }

    assert named, "the warehouse tables lost their named keys"
    untranslated = sorted(named - set(CONSTRAINT_MESSAGES))
    assert not untranslated, "these would reach the user as a 500: " + ", ".join(untranslated)


async def test_warehouse_quantities_stay_json_numbers(db, client, make_worker, auth_cookie):
    """
    The ledger is Decimal in the backend and must remain a number on the wire.

    Pydantic serialises a Decimal to a *string*, so declaring a `response_model`
    with one of these fields would quietly turn 40 into "40.0000" — and the
    frontend's zod schema would report a contract mismatch mid-shift while the
    warehouse screen showed nothing. FastAPI's encoder, which is what these
    routes use, writes a number. This test fails if a response_model appears.
    """
    material = Material(name="Свинець контрактний", unit="кг", current_stock=Decimal("40.5"))
    db.add(material)
    await db.flush()

    director = await make_worker("super_admin")
    response = await client.get("/api/v1/director/materials", headers=auth_cookie(director))
    assert response.status_code == 200, response.text

    payload = json.loads(response.text)
    stock = next(m["current_stock"] for m in payload if m["id"] == material.id)
    assert isinstance(stock, (int, float)), f"current_stock arrived as {type(stock).__name__}"
    assert stock == 40.5
