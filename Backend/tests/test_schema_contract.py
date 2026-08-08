# -*- coding: utf-8 -*-
"""
Two promises the schema makes to the rest of the system.

Both are structural rather than behavioural: they defend properties that cannot
be expressed in a type, and that a plausible change would break silently.
"""
import json
from decimal import Decimal

from sqlalchemy import CheckConstraint, UniqueConstraint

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
    assert not untranslated, (
        "these constraints would reach the user as a 500: " + ", ".join(untranslated)
    )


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
    response = await client.get(
        "/api/v1/director/materials", headers=auth_cookie(director)
    )
    assert response.status_code == 200, response.text

    payload = json.loads(response.text)
    stock = next(m["current_stock"] for m in payload if m["id"] == material.id)
    assert isinstance(stock, (int, float)), f"current_stock arrived as {type(stock).__name__}"
    assert stock == 40.5
