"""
Who may sit at a table («О-4», 19.09.2026).

The owner's three rules: every table admits anyone by default; a foreman
narrows one -- from the panel or from his phone, while the shift is running --
to a trade or to named posts; and a person outside the list is refused at bind
with a sentence naming who works there and the one repair.

The gate lives in `bind_worker` and nowhere else, so both doors carry it: the
phone's `/bind` and the table PIN's `POST /auth/station-login`, which both
print a conflict's `detail` verbatim. It sits AFTER the idempotent
«already hold this table» return, so a restriction set while somebody is
standing at the table leaves his own binding re-enterable -- a re-scan of his
own sticker must never trap the page in a refusal he cannot answer.

What this file does not test: which stage a kind-less table records. That is
`test_effective_kind.py`.
"""

import uuid

import pytest
from sqlalchemy import delete, select

import services.production_service as production
from core.errors import ConflictError, ValidationError
from database.models import Specialization, Workplace
from database.models import WorkplaceBinding as Binding
from services.ws_manager import manager

pytestmark = pytest.mark.db


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


async def make_workplace(db, kind="welding", *, allowed=None) -> Workplace:
    workplace = Workplace(
        code=f"o4_{uuid.uuid4().hex[:9]}",
        station_kind=kind,
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
        is_active=True,
        allowed_posts=allowed,
    )
    db.add(workplace)
    await db.flush()
    return workplace


async def trainee_post(db, code: str, next_posts, label: str) -> None:
    """A trainee row in «Довідник посад», replacing any seeded one for the code."""
    await db.execute(delete(Specialization).where(Specialization.code == code))
    db.add(
        Specialization(code=code, label_uk=label, is_trainee=True, trainee_next_posts=next_posts)
    )
    await db.flush()


# --------------------------------------------------------------------------
# An empty restriction is what every table carries until somebody narrows one
# --------------------------------------------------------------------------


@pytest.mark.parametrize("post", ["welder", "solderer", "packer"])
async def test_a_table_with_no_restriction_admits_anybody(db, make_worker, post):
    worker = await make_worker("worker", specialization=post)
    table = await make_workplace(db)

    result = await production.bind_worker(db, worker, table.code)

    assert result["result"] == "bound"


async def test_the_restriction_a_foreman_writes_admits_his_trade(db, make_worker):
    worker = await make_worker("worker", specialization="welder")
    table = await make_workplace(db, allowed=["welder"])

    result = await production.bind_worker(db, worker, table.code)

    assert result["result"] == "bound"


async def test_a_post_outside_the_list_is_refused_with_the_list_and_the_repair(db, make_worker):
    worker = await make_worker("worker", specialization="solderer")
    table = await make_workplace(db, allowed=["welder", "senior_welder"])

    with pytest.raises(ConflictError) as refused:
        await production.bind_worker(db, worker, table.code)

    detail = str(refused.value.detail)
    assert "Зварник" in detail and "Старший зварник" in detail
    assert "Паяльщик" in detail  # the person's own post, so he knows why
    assert "Бригадир може відкрити стіл" in detail
    assert refused.value.status_code == 409
    rows = (await db.execute(select(Binding).where(Binding.workplace_id == table.id))).all()
    assert rows == []


async def test_a_card_without_a_post_is_refused_and_the_sentence_says_so(db, make_worker):
    worker = await make_worker("worker", specialization=None)
    table = await make_workplace(db, allowed=["welder"])

    with pytest.raises(ConflictError) as refused:
        await production.bind_worker(db, worker, table.code)

    assert "не вказана" in str(refused.value.detail)


# --------------------------------------------------------------------------
# A trainee belongs where the dictionary says his trade is
# --------------------------------------------------------------------------


async def test_a_trainee_of_no_decided_trade_is_admitted_anywhere(db, make_worker):
    """`trainee_next_posts` empty is the dictionary saying «not decided yet».

    `foreman_service._trade_posts` reads it the same way -- such a trainee is on
    every senior's roster -- and a bench that refused him would be refusing the
    one person whose place is not yet a fact.
    """
    await trainee_post(db, "trainee", None, "Стажер")
    worker = await make_worker("worker", specialization="trainee")
    table = await make_workplace(db, allowed=["welder"])

    result = await production.bind_worker(db, worker, table.code)

    assert result["result"] == "bound"


async def test_a_trainee_fed_into_the_allowed_trade_is_admitted(db, make_worker):
    await trainee_post(db, "trainee_w", ["welder"], "Стажер зварника")
    worker = await make_worker("worker", specialization="trainee_w")
    table = await make_workplace(db, allowed=["welder"])

    result = await production.bind_worker(db, worker, table.code)

    assert result["result"] == "bound"


async def test_a_trainee_fed_into_another_trade_is_refused(db, make_worker):
    await trainee_post(db, "trainee_s", ["solderer"], "Стажер паяльщика")
    worker = await make_worker("worker", specialization="trainee_s")
    table = await make_workplace(db, allowed=["welder"])

    with pytest.raises(ConflictError):
        await production.bind_worker(db, worker, table.code)


# --------------------------------------------------------------------------
# A restriction written under somebody does not trap him
# --------------------------------------------------------------------------


async def test_an_open_binding_survives_a_restriction_and_its_holder_re_enters(db, make_worker):
    """The gate sits after the idempotent return, and this is why.

    A re-scan of one's own sticker answers `bound` without a tap, on every page
    load and every thirty-second poll. If the gate came first, the person
    already standing at the table would read a refusal whose repair
    («оберіть інший стіл») they have no way to act on while their own binding
    holds the seat.
    """
    worker = await make_worker("worker", specialization="solderer")
    lead = await make_worker("shift_lead")
    table = await make_workplace(db)
    await production.bind_worker(db, worker, table.code)

    await production.update_workplace(db, lead, table.id, {"allowed_posts": ["welder"]})

    again = await production.bind_worker(db, worker, table.code)
    assert again["result"] == "bound"
    binding = (
        await db.execute(select(Binding).where(Binding.workplace_id == table.id))
    ).scalar_one()
    assert binding.released_at is None


async def test_a_foreman_is_refused_like_anybody_else(db, make_worker):
    """No management bypass, by decision («О-4»).

    A foreman who wants to scan at a restricted table opens it in the panel --
    one tap, from the same phone. The alternative, a `management_roles()`
    exemption, would also credit his test scans to himself through the
    specialization snapshot the event carries.
    """
    lead = await make_worker("shift_lead", specialization="solderer")
    table = await make_workplace(db, allowed=["welder"])

    with pytest.raises(ConflictError):
        await production.bind_worker(db, lead, table.code)


# --------------------------------------------------------------------------
# What the panel may write, and what the screens read
# --------------------------------------------------------------------------


async def test_a_post_the_dictionary_does_not_know_is_refused(db, make_worker):
    lead = await make_worker("shift_lead")
    table = await make_workplace(db)

    with pytest.raises(ValidationError) as refused:
        await production.update_workplace(db, lead, table.id, {"allowed_posts": ["zvarnyk"]})

    assert "немає в довіднику" in str(refused.value.detail)


async def test_a_retired_post_is_refused_in_the_dictionary_s_own_words(db, make_worker):
    await db.execute(delete(Specialization).where(Specialization.code == "old_post"))
    db.add(Specialization(code="old_post", label_uk="Стара посада", is_retired=True))
    await db.flush()
    lead = await make_worker("shift_lead")
    table = await make_workplace(db)

    with pytest.raises(ValidationError) as refused:
        await production.update_workplace(db, lead, table.id, {"allowed_posts": ["old_post"]})

    assert "виведено з ужитку" in str(refused.value.detail)


async def test_an_empty_list_opens_the_table_again(db, make_worker):
    lead = await make_worker("shift_lead")
    table = await make_workplace(db, allowed=["welder"])

    view = await production.update_workplace(db, lead, table.id, {"allowed_posts": []})

    await db.refresh(table)
    assert table.allowed_posts is None
    assert view["allowed_posts"] is None


async def test_the_list_is_written_once_and_in_the_order_given(db, make_worker):
    lead = await make_worker("shift_lead")
    table = await make_workplace(db)

    await production.update_workplace(
        db, lead, table.id, {"allowed_posts": ["welder", "solderer", "welder", " "]}
    )

    await db.refresh(table)
    assert table.allowed_posts == ["welder", "solderer"]


async def test_an_access_change_alone_reaches_the_wall(db, make_worker, monkeypatch):
    """`said` is what fires the signal, so a restriction must land in it.

    Without the clause the panel would narrow a table and the screen standing
    at it would go on drawing the old line until its own thirty-second poll.
    """
    told: list[tuple[str, str]] = []

    async def remember(topic: str, reason: str) -> None:
        told.append((topic, reason))

    monkeypatch.setattr(manager, "notify_topic", remember)
    lead = await make_worker("shift_lead")
    table = await make_workplace(db)

    await production.update_workplace(db, lead, table.id, {"allowed_posts": ["welder"]})

    assert (f"station:{table.code}", "workplaces") in told
    assert ("production", "workplaces") in told


async def test_the_wall_reads_the_labels_and_not_the_codes(db):
    table = await make_workplace(db, allowed=["welder", "senior_welder"])

    view = await production.station_view(db, table.code)

    assert view["allowed_posts_labels"] == ["Зварник", "Старший зварник"]
    assert view["workplace"]["allowed_posts"] == ["welder", "senior_welder"]


async def test_an_open_table_says_nothing_about_access(db):
    table = await make_workplace(db)

    view = await production.station_view(db, table.code)

    assert view["allowed_posts_labels"] == []


async def test_the_panel_is_offered_the_posts_it_may_narrow_to(db):
    """The control's own list: `/specializations` is behind rights a lead lacks."""
    await db.execute(delete(Specialization).where(Specialization.code.in_(["w_live", "w_gone"])))
    db.add(Specialization(code="w_live", label_uk="Живий", display_order=10))
    db.add(Specialization(code="w_gone", label_uk="Знятий", display_order=11, is_retired=True))
    await db.flush()

    options = await production.list_post_options(db)

    codes = [row["code"] for row in options]
    assert "w_live" in codes
    assert "w_gone" not in codes


async def test_the_options_carry_the_trade_the_two_presets_tick(db):
    """«Зварники» and «Паяльщики» tick codes, and the server decides which.

    `print_roles.print_role_for` is the dictionary's own answer and the one the
    label picker already uses; a second map in the panel is how the server's
    `SENIOR_TRADES` and the client's `TRADE_GROUPS` came to disagree about who
    is a solderer. Since «Л-2a» the answer is the post's group on its card.
    """
    for code, label, group, trainee, feeds in (
        ("welder", "Зварник", "welder", False, None),
        ("connector_solderer", "Паяльщик конекторів", "solderer", False, None),
        ("packer", "Пакувальник", None, False, None),
        ("trainee_s2", "Стажер паяльщика", None, True, ["solderer"]),
    ):
        await db.execute(delete(Specialization).where(Specialization.code == code))
        db.add(
            Specialization(
                code=code,
                label_uk=label,
                group_code=group,
                is_trainee=trainee,
                trainee_next_posts=feeds,
                display_order=20,
            )
        )
    await db.flush()

    trades = {row["code"]: row["trade"] for row in await production.list_post_options(db)}

    assert trades["welder"] == "welder"
    assert trades["connector_solderer"] == "solderer"
    assert trades["packer"] is None
    assert trades["trainee_s2"] == "solderer"
