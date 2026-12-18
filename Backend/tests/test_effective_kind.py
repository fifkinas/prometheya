"""
Which stage a table records («О-4», 19.09.2026).

A table's own `station_kind` always wins: it is what a foreman set, and a
welder sent to a soldering bench for a morning solders there. Only a table
whose kind was never set -- a bench put on the hall plan before anybody
decided its place in the flow -- asks the person standing at it, and the
answer comes from «Довідник посад» through `print_roles.production_role_for`,
never from a second post list.

Assembly and testing are never answered by a post: the assembly bench belongs
to whoever fills the holders standing on it, and the testing bench to whoever
is at it -- neither is a place a post carries in «Довідник посад». So a
kind-less table neither mints nor gives a verdict, and both of those read the
stored kind directly.

Assembly does record a stage since «П-1» (20.09.2026): a printed label is paper
until somebody scans it on a filled holder, and that scan is what «зібрано»
counts from. It is a table whose kind is set, so it changes nothing about the
question this file asks.

Every refusal is asserted verbatim: the station prints a conflict's `detail`
as it is, and a sentence that drifted would be a sentence nobody approved.

What this file does not test: who may take a table. That is
`test_table_access.py`.
"""

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy import text as sa_text

import services.production_service as production
from core.errors import ConflictError
from core.serials import mint_serial
from core.spec_registry import refresh_specs
from core.timeutils import now_kyiv
from database.models import (
    BatteryConfig,
    BatteryUnit,
    Specialization,
    StageEvent,
    Workplace,
)
from services.ws_manager import manager

pytestmark = pytest.mark.db

TABLE_KIND_UNSET_UNBOUND = (
    "За столом «{label}» етап не задано, і за ним ніхто не закріплений. "
    "Відскануйте QR столу своїм телефоном або попросіть бригадира задати етап цьому столу."
)
POST_HAS_NO_STAGE = (
    "Посада «{post}» не має етапу сканування. "
    "Оберіть стіл, де етап задано, або попросіть бригадира задати етап столу «{label}»."
)
TESTING_NEEDS_VERDICT = (
    "Це стіл ВТК: скан на екрані столу записує «Готово», а для браку спершу натисніть «Брак»."
)
VERDICT_ONLY_AT_TESTING = "Результат перевірки ставлять лише на столі ВТК - це стіл «{label}»."
MINT_ONLY_AT_ASSEMBLY = "Номери виробів друкують лише на столі складання - це стіл «{label}»."


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


async def make_workplace(db, kind: str | None) -> Workplace:
    workplace = Workplace(
        code=f"ek_{uuid.uuid4().hex[:9]}",
        station_kind=kind,
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
        is_active=True,
    )
    db.add(workplace)
    await db.flush()
    return workplace


async def make_unit(db, stage: str = "printed") -> BatteryUnit:
    """A unit where a mint leaves it, unless the caller asks for somewhere else.

    `printed` since «П-1» (20.09.2026): a serial is paper until somebody scans
    it on a filled holder, so a test that needs a pack asks for one by name.
    """
    battery = BatteryConfig(name=f"PRO-EK-{uuid.uuid4().hex[:8]}", norm=1)
    db.add(battery)
    await db.flush()
    n = (await db.execute(sa_text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
    unit = BatteryUnit(
        serial=mint_serial(int(n)),
        battery_id=battery.id,
        current_stage=stage,
        rework_pass=1,
        created_at=now_kyiv(),
    )
    db.add(unit)
    await db.flush()
    return unit


async def trainee_post(db, code: str, label: str, next_posts) -> None:
    """A trainee row in «Довідник посад», with the label cache refreshed.

    The refresh is what a running plant has: `create_specialization` calls it
    on every write, so `post_label` answers in Ukrainian. Without it the cache
    is empty (`fresh_spec_registry`) and a refusal would name the code.
    """
    db.add(
        Specialization(code=code, label_uk=label, is_trainee=True, trainee_next_posts=next_posts)
    )
    await db.flush()
    await refresh_specs(db)


# --------------------------------------------------------------------------
# A table that names its own kind is never asked about the person
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "start", "target"),
    [("welding", "assembled", "welded"), ("soldering", "welded", "soldered")],
)
async def test_the_stored_kind_is_the_stage(db, make_worker, kind, start, target):
    worker = await make_worker("worker", specialization="welder")
    table = await make_workplace(db, kind)
    await production.bind_worker(db, worker, table.code)
    unit = await make_unit(db, stage=start)

    result = await production.record_scan(db, unit.serial, table.code)

    assert result["unit"]["current_stage"] == target


async def test_a_solderer_at_a_welding_table_welds(db, make_worker):
    """The foreman's decision outranks the person's trade, and this is why.

    A solderer sent to the welding bench for a morning welds there; a table
    whose kind read «whoever is standing here» would file his work under
    soldering and the pack would never reach the welded stage.
    """
    solderer = await make_worker("worker", specialization="solderer")
    table = await make_workplace(db, "welding")
    await production.bind_worker(db, solderer, table.code)
    unit = await make_unit(db, stage="assembled")

    result = await production.record_scan(db, unit.serial, table.code)

    assert result["unit"]["current_stage"] == "welded"
    # The stage came from the table; the post snapshot on the row is still his
    # own, because `battery_role_bonuses` is keyed by post and a welding bonus
    # is not what a solderer earns. The scan payload does not carry the
    # snapshot -- the row is read directly.
    event = (
        await db.execute(select(StageEvent).where(StageEvent.id == result["event"]["id"]))
    ).scalar_one()
    assert event.specialization_code == "solderer"


async def test_a_testing_table_asks_for_a_verdict(db, make_worker):
    worker = await make_worker("worker", specialization="welder")
    table = await make_workplace(db, "testing")
    await production.bind_worker(db, worker, table.code)
    unit = await make_unit(db, stage="soldered")

    with pytest.raises(ConflictError) as refused:
        await production.record_scan(db, unit.serial, table.code)

    assert refused.value.detail == TESTING_NEEDS_VERDICT


async def test_an_assembly_table_records_the_holder_somebody_filled(db, make_worker):
    """It minted and recorded nothing until «П-1» (20.09.2026).

    This test asserted the «не сканують етапи» sentence then. A label is paper
    until somebody scans it on a filled holder, so the bench now writes the one
    stage that says «this number is a pack» -- and it is the table's own kind
    that says so, never the welder's post standing at it.
    """
    worker = await make_worker("worker", specialization="welder")
    table = await make_workplace(db, "assembly")
    await production.bind_worker(db, worker, table.code)
    unit = await make_unit(db)

    result = await production.record_scan(db, unit.serial, table.code)

    assert result["unit"]["current_stage"] == "assembled"


# --------------------------------------------------------------------------
# A table with no kind reads the trade of whoever is standing at it
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("post", "start", "target"),
    [
        ("welder", "assembled", "welded"),
        ("senior_welder", "assembled", "welded"),
        ("solderer", "welded", "soldered"),
        ("connector_solderer", "welded", "soldered"),
    ],
)
async def test_the_occupants_trade_is_the_stage(db, make_worker, post, start, target):
    worker = await make_worker("worker", specialization=post)
    table = await make_workplace(db, None)
    await production.bind_worker(db, worker, table.code)
    unit = await make_unit(db, stage=start)

    result = await production.record_scan(db, unit.serial, table.code)

    assert result["unit"]["current_stage"] == target
    assert result["event"]["worker_id"] == worker.id


async def test_a_trainee_inherits_the_trade_he_is_fed_into(db, make_worker):
    """`trainee_next_posts` is the dictionary's own answer, and the only one read.

    A second list keyed by trainee post is how the server's `SENIOR_TRADES`
    (gone since «Л-2a») and the client's `TRADE_GROUPS` came to disagree about
    who is a solderer. The next post's group decides.
    """
    await trainee_post(db, "trainee_s3", "Стажер паяльщика", ["solderer"])
    trainee = await make_worker("worker", specialization="trainee_s3")
    table = await make_workplace(db, None)
    await production.bind_worker(db, trainee, table.code)
    unit = await make_unit(db, stage="welded")

    result = await production.record_scan(db, unit.serial, table.code)

    assert result["unit"]["current_stage"] == "soldered"


async def test_a_post_with_no_trade_records_nothing(db, make_worker):
    packer = await make_worker("worker", specialization="packer")
    table = await make_workplace(db, None)
    await production.bind_worker(db, packer, table.code)
    unit = await make_unit(db)

    with pytest.raises(ConflictError) as refused:
        await production.record_scan(db, unit.serial, table.code)

    assert refused.value.detail == POST_HAS_NO_STAGE.format(
        post="Пакувальник", label=table.label_uk
    )


async def test_a_trainee_of_two_trades_records_nothing(db, make_worker):
    """The dictionary does not know which bench he stood at this morning.

    `print_role_for` answers None on an ambiguous `trainee_next_posts`, and a
    guess here would file half a shift's packs under the wrong stage.
    """
    await trainee_post(db, "trainee_both", "Стажер (обидві ділянки)", ["welder", "solderer"])
    trainee = await make_worker("worker", specialization="trainee_both")
    table = await make_workplace(db, None)
    await production.bind_worker(db, trainee, table.code)
    unit = await make_unit(db)

    with pytest.raises(ConflictError) as refused:
        await production.record_scan(db, unit.serial, table.code)

    assert refused.value.detail == POST_HAS_NO_STAGE.format(
        post="Стажер (обидві ділянки)", label=table.label_uk
    )


async def test_a_kindless_table_with_nobody_at_it_names_both_repairs(db):
    """Two ways out, because the person reading it may hold either.

    Whoever is standing there can bind with his own phone; only a foreman can
    give the table a kind. The sentence offers both rather than sending
    everyone to look for the foreman.
    """
    table = await make_workplace(db, None)
    unit = await make_unit(db)

    with pytest.raises(ConflictError) as refused:
        await production.record_scan(db, unit.serial, table.code)

    assert refused.value.detail == TABLE_KIND_UNSET_UNBOUND.format(label=table.label_uk)
    assert (await db.execute(select(BatteryUnit).where(BatteryUnit.id == unit.id))).scalar_one()
    assert unit.current_stage == "printed"


# --------------------------------------------------------------------------
# A verdict and a serial are never answered by a post
# --------------------------------------------------------------------------


async def test_a_kindless_table_gives_no_verdict_even_under_a_solderer(db, make_worker):
    solderer = await make_worker("worker", specialization="solderer")
    table = await make_workplace(db, None)
    await production.bind_worker(db, solderer, table.code)
    unit = await make_unit(db, stage="soldered")

    with pytest.raises(ConflictError) as refused:
        await production.record_test_result(db, unit.serial, table.code, "ok")

    assert refused.value.detail == VERDICT_ONLY_AT_TESTING.format(label=table.label_uk)
    assert unit.current_stage == "soldered"


async def test_a_kindless_table_gives_no_verdict_with_nobody_at_it(db):
    table = await make_workplace(db, None)
    unit = await make_unit(db, stage="soldered")

    with pytest.raises(ConflictError) as refused:
        await production.record_test_result(db, unit.serial, table.code, "ok")

    assert refused.value.detail == TABLE_KIND_UNSET_UNBOUND.format(label=table.label_uk)


async def test_a_kindless_table_mints_nothing_even_for_an_assembler(db, make_worker):
    """The mint gate reads the stored kind, and that is the decision.

    No post maps to assembly -- `print_roles` names two trades -- so a table
    that minted because an assembler happened to stand at it would print
    serials at a bench nobody chose for it, on whatever printer the plant
    falls back to.
    """
    assembler = await make_worker("worker", specialization="assembler")
    table = await make_workplace(db, None)
    await production.bind_worker(db, assembler, table.code)

    with pytest.raises(ConflictError) as refused:
        await production.create_units(db, table.code, None, 1)

    assert refused.value.detail == MINT_ONLY_AT_ASSEMBLY.format(label=table.label_uk)
    minted = (
        await db.execute(select(BatteryUnit).where(BatteryUnit.created_by_id == assembler.id))
    ).all()
    assert minted == []


# --------------------------------------------------------------------------
# What the screen at the table is told
# --------------------------------------------------------------------------


async def test_the_wall_is_told_the_stage_the_table_records_now(db, make_worker):
    """The screen routes on `effective_kind`, never on the stored kind.

    A kind-less bench with a welder bound accepts the very next scan, so a
    wall drawing «ще не налаштований» over it would send him to another table
    for work this one would have recorded.
    """
    welder = await make_worker("worker", specialization="welder")
    table = await make_workplace(db, None)
    await production.bind_worker(db, welder, table.code)

    view = await production.station_view(db, table.code)

    assert view["workplace"]["station_kind"] is None
    assert view["effective_kind"] == "welding"


async def test_a_kindless_table_with_nobody_at_it_names_no_stage(db):
    table = await make_workplace(db, None)

    view = await production.station_view(db, table.code)

    assert view["effective_kind"] is None


async def test_a_stored_kind_is_what_the_wall_reads(db, make_worker):
    """A welder at a soldering bench solders, and the screen says soldering."""
    welder = await make_worker("worker", specialization="welder")
    table = await make_workplace(db, "soldering")
    await production.bind_worker(db, welder, table.code)

    view = await production.station_view(db, table.code)

    assert view["effective_kind"] == "soldering"


async def test_the_wall_is_given_the_base_its_own_sticker_carries(db):
    """`/workplaces/{id}/qr.png` is behind MANAGE_PRODUCTION; the kiosk holds
    the kiosk cookie and nothing else, so a free table draws the code itself."""
    table = await make_workplace(db, None)

    view = await production.station_view(db, table.code)

    assert view["qr_base_url"] == production.qr_base_url()
    assert view["qr_base_url"].startswith("http")
