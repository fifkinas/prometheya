"""A hidden doer renamed after the act: the row keeps the former name, and the id beside it («Ж-15c»).

A row copies who acted in words. The masks find a hidden person in words by the
name the card has TODAY, so a name written before the card was renamed is a name
nobody is looking for. Where the row keeps the doer's id as well, the answer is
built with `copied_name`, and the id decides. The plant is the walk's; the
scribe signed every row of it and is renamed here.
"""

from collections.abc import Iterator
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import select, text

from core import stealth_floor
from core.stealth import HIDDEN_NAME
from core.timeutils import now_kyiv, today_kyiv
from database.models import (
    ProductionOrderShipment,
    TraineePromotion,
    WorkerDistinctPair,
)
from services import worker_merge
from tests import stealth_walk_seed as seed
from tests.test_stealth_walk import (
    Walker,
    address,
    asks_on_a_shelf_of_our_own,
    walker,
)

__all__ = ["asks_on_a_shelf_of_our_own", "walker"]
pytestmark = [pytest.mark.db, pytest.mark.asyncio]

RENAMED = "Перейменований Захар Ілліч"

# The read, what it is asked with, and every field of it that names a doer whose
# id the row keeps. A field with no id beside it is not here: only the words are
# left of that person, and a former name in them is nobody's.
READS: dict[str, tuple[str, dict[str, Any], set[str]]] = {
    "the register of shipments": ("/shipments", {}, {"sent_by_name", "voided_by_name"}),
    "the orders in work": ("/orders", {}, {"placed_by_name", "changed_by_name"}),
    "the archive of orders": (
        "/orders",
        {"status": "archived"},
        {"placed_by_name", "archived_by_name"},
    ),
    "an order": (
        "/orders/{order_id}",
        {},
        {
            "placed_by_name",
            "changed_by_name",
            "shipped_by_name",
            "sent_by_name",
            "shipments.voided_by_name",
        },
    ),
    "an archived order": (
        "/orders/{archived_order_id}",
        {},
        {"placed_by_name", "archived_by_name"},
    ),
    "the asks to retire a post": ("/admin/post-requests", {}, {"requested_by_name"}),
    "the norms of a battery": ("/director/batteries/{battery_id}/norms", {}, {"set_by_name"}),
    "the former names of a battery": (
        "/director/batteries/{battery_id}/details",
        {},
        {"renamed_by_name"},
    ),
    "the screens of the tablets": ("/admin/devices/tablets/screens", {}, {"updated_by_name"}),
    "a model in the queue": (
        "/catalog/{owner_kind}/{owner_id}/model3d/pending",
        {},
        {"job.uploaded_by_name"},
    ),
}


def said(data: Any, trail: tuple[str, ...] = ()) -> Iterator[tuple[tuple[str, ...], str]]:
    """Every text of an answer with the keys that lead to it."""
    if isinstance(data, dict):
        for key, value in data.items():
            yield from said(value, (*trail, key))
    elif isinstance(data, list):
        for value in data:
            yield from said(value, trail)
    elif isinstance(data, str) and data:
        yield trail, data


def under(data: Any, field: str) -> set[str]:
    """What stands under `field`, wherever in the answer; «block.field» names the block too."""
    ends = tuple(field.split("."))
    return {value for trail, value in said(data) if trail[-1] == ends[-1] and set(ends) <= {*trail}}


@pytest_asyncio.fixture
async def renamed(walker) -> Walker:
    """The walk's plant after the scribe's card was given another name; still hidden."""
    await walker.db.execute(
        text("UPDATE workers SET full_name = :name WHERE id = :id"),
        {"name": RENAMED, "id": seed.SCRIBE_ID},
    )
    await walker.db.commit()
    walker.db.expire_all()
    stealth_floor.forget_hidden()
    return walker


@pytest.mark.parametrize("read", READS)
async def test_a_former_name_is_masked_by_the_id_beside_it(renamed, read):
    path, query, fields = READS[read]

    async def answer(reader: str) -> dict[str, Any]:
        res = await renamed.get(path, reader, query)
        assert res.status_code == 200, res.text
        assert RENAMED not in res.text
        return res.json()["data"]

    below, above = await answer("below"), await answer("above")

    former = seed.SCRIBE.strip()
    assert {f: {v.strip() for v in under(above, f)} for f in fields} == {
        f: {former} for f in fields
    }
    assert {f: under(below, f) for f in fields} == {f: {HIDDEN_NAME} for f in fields}


async def test_a_former_name_finds_no_shipment(renamed):
    """«Відправки» searches who shipped; the count would answer the name the row leaves out."""

    async def found(reader: str, word: str) -> int:
        res = await renamed.get("/shipments", reader, {"q": word})
        assert res.status_code == 200, res.text
        return len(res.json()["data"]["trucks"])

    assert await found("above", seed.SCRIBE_SURNAME) == 1
    assert await found("below", seed.SCRIBE_SURNAME) == 0
    # Nobody's id on the row: the words are all there is, and they are searched.
    await renamed.db.execute(
        text("UPDATE production_order_shipments SET shipped_by_id = NULL, shipped_by_name = :name"),
        {"name": "Хтось Стертий"},
    )
    await renamed.db.commit()
    assert await found("below", "Стертий") == 1


async def test_a_refusal_names_no_former_doer(renamed):
    """The second press of a button says who was first: by the id, as the answer to a payout does."""
    db, plant = renamed.db, renamed.plant
    shipment = (
        await db.execute(
            select(ProductionOrderShipment.id).where(ProductionOrderShipment.voided_at.is_not(None))
        )
    ).scalar_one()
    promotion = TraineePromotion(
        worker_id=plant.ids["seen"],
        worker_name="Видима Людина",
        spec_code="trainee",
        qualifying_days=5,
        ended_on=today_kyiv(),
        resolved_at=now_kyiv(),
        resolved_by_id=seed.SCRIBE_ID,
        resolved_by_name=seed.SCRIBE,
        chosen_spec="welder",
        outcome="promoted",
    )
    db.add(promotion)
    await db.commit()
    presses = {
        address("/orders/{archived_order_id}/archive", plant): {},
        address("/orders/{order_id}", plant) + f"/shipments/{shipment}/void": {"reason": "Помилка"},
        f"/api/v1/admin/trainee-promotions/{promotion.id}/resolve": {"chosen_spec": "welder"},
    }
    for path, body in presses.items():
        for reader, name in (("below", HIDDEN_NAME), ("above", seed.SCRIBE_SURNAME)):
            await seed.clear_budgets()
            res = await renamed.client.post(path, json=body, headers=plant.cookies[reader])
            assert res.status_code == 409, f"{path} [{reader}]: {res.text}"
            assert name in res.json()["detail"], f"{path} [{reader}]: {res.text}"
            assert (seed.SCRIBE_SURNAME in res.text) == (reader == "above"), res.text


async def test_the_pair_warning_names_no_former_marker(renamed):
    """«Різні люди» before a merge, marked by somebody renamed and hidden since."""
    a, b = sorted((renamed.plant.ids["seen"], renamed.plant.ids["below_plain"]))
    renamed.db.add(
        WorkerDistinctPair(
            worker_a_id=a,
            worker_b_id=b,
            created_by_id=seed.SCRIBE_ID,
            created_by_name=seed.SCRIBE.strip(),
        )
    )
    await renamed.db.commit()
    path = "/admin/workers/{worker_id}/merge-preview"

    async def preview(reader: str) -> dict[str, Any]:
        res = await renamed.get(path, reader, {"into": a}, worker_id=b)
        assert res.status_code == 200, res.text
        return res.json()["data"]

    below, above = await preview("below"), await preview("above")
    head = worker_merge.PAIR_WARNING.split("{when}")[0]
    assert [w for w in below["warnings"] if w.startswith(head.format(who=HIDDEN_NAME))]
    assert [w for w in above["warnings"] if w.startswith(head.format(who=seed.SCRIBE.strip()))]
    assert seed.SCRIBE_SURNAME not in "\n".join(value for _, value in said(below))
    assert below["digest"] == above["digest"]
