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


def test_every_named_key_in_the_schema_has_a_ukrainian_message():
    """
    Every name the database can refuse a write by has a sentence for the person
    who made that write («M2-27», 23.10.2026).

    The handler in main.py turns a violation into something a person on the
    shop floor can act on -- but only for the names it knows, and an unknown
    name falls through to «Дані не відповідають правилам системи», which says
    neither what happened nor what to do. Four shapes carry a name:

    - a CHECK or a UNIQUE constraint;
    - a unique Index, which `table.constraints` does not list -- a partial
      unique (one open binding per table, one weld per pass) is an Index, and
      Postgres reports its name on a violation exactly like a constraint's;
    - a foreign key of ANY `ondelete`. A RESTRICT key refuses a delete in
      normal use (a battery card with scanned packs). A CASCADE or SET NULL
      key never refuses a delete, but it does refuse an INSERT naming a row
      deleted after the service resolved it -- a card archived and deleted
      between the lookup and the write. That race is milliseconds, and the
      person is still owed a sentence rather than the fallback.

    This used to be three rules: the first two shapes, the refusing keys
    (the audit of batch «З», 11.09.2026), then every key of the warehouse
    tables («Ж-4a» review, 23.10.2026, which counted the rest of the schema
    still unguarded). Unnamed constraints are out of scope: Postgres names
    them itself, and naming one now is a migration.
    """
    named = set()
    for table in Base.metadata.tables.values():
        for index in table.indexes:
            if index.unique and index.name:
                named.add(index.name)
        for constraint in table.constraints:
            if (
                isinstance(constraint, (CheckConstraint, UniqueConstraint, ForeignKeyConstraint))
                and constraint.name
            ):
                named.add(str(constraint.name))

    assert len(named) > 100, "the schema walk found almost no named keys"
    untranslated = sorted(named - set(CONSTRAINT_MESSAGES))
    assert not untranslated, (
        "these would reach the user as «Дані не відповідають правилам системи»: "
        + ", ".join(untranslated)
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
    response = await client.get("/api/v1/director/materials", headers=auth_cookie(director))
    assert response.status_code == 200, response.text

    payload = json.loads(response.text)
    stock = next(m["current_stock"] for m in payload if m["id"] == material.id)
    assert isinstance(stock, (int, float)), f"current_stock arrived as {type(stock).__name__}"
    assert stock == 40.5
