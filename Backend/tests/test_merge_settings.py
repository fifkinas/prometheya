"""The rule a disputed day is settled by, as a setting («Р-22»).

Until 20.09.2026 `core/timesheet.py` paid the lowest figure and let the most
recently submitted statement choose an absence's reason, and both halves were
code. The owner fixed the order of the reasons (owner #32: «Лікарняний» before
«Відпустка» before «Відгул» before «Прогул») and asked for the rule as a
setting the director changes from «Система».

What is pinned here is the consequence rather than the plumbing: the row is
one for the plant, a refused value names its cause in the same words the CHECK
carries, every change is journaled with what it was, and the payers read the
row -- a day the director turns to «більше» pays the higher claim in the
admin's export and on the live board alike.
"""

from datetime import datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from core.timesheet import ABSENCE_REASONS, DEFAULT_RULE, MergeRule
from core.timeutils import KYIV_TZ, today_kyiv
from database.models import AdminActionLog, Attendance
from main import CONSTRAINT_MESSAGES
from services import director_service, merge_settings

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

ROUTE = "/api/v1/director/merge-settings"
EARLY = datetime.now(KYIV_TZ).replace(hour=17, minute=0, second=0, microsecond=0)
LATE = EARLY + timedelta(minutes=10)


@pytest_asyncio.fixture(autouse=True)
async def fresh_redis_connections():
    """See test_retention_settings.py: the PUT goes through the rate limiter,
    so this file dirties the module-level pool, and the next file to run would
    open on connections bound to a loop that has already closed."""
    from core.redis_client import redis_client

    await redis_client.connection_pool.disconnect()
    yield
    await redis_client.connection_pool.disconnect()


async def _refusal(db, sql: str) -> str | None:
    with pytest.raises(IntegrityError) as caught:
        async with db.begin_nested():
            await db.execute(text(sql))
    diag = getattr(caught.value.orig, "diag", None)
    return getattr(diag, "constraint_name", None)


async def _journal_lines(db) -> list[str]:
    rows = (
        (
            await db.execute(
                select(AdminActionLog.description)
                .where(AdminActionLog.action_type == merge_settings.JOURNAL_ACTION)
                .where(AdminActionLog.description.like("Правила злиття явки:%"))
                .order_by(AdminActionLog.id)
            )
        )
        .scalars()
        .all()
    )
    return list(rows)


# ---------------------------------------------------------------------------
# The row, and what a database without one falls back to
# ---------------------------------------------------------------------------


async def test_a_missing_row_pays_by_the_owners_rule(db):
    """Every payer reads the row on every request; a missing one must neither
    stop an export nor invent a rule. The fallback IS the seed."""
    await db.execute(text("DELETE FROM merge_settings"))
    await db.flush()

    assert await merge_settings.load_rule(db) == DEFAULT_RULE


async def test_the_seeded_row_is_the_owners_rule(db):
    settings = await merge_settings.get_settings(db)

    assert merge_settings.as_dict(settings) == {
        "hours_rule": "lowest",
        "absence_order": list(ABSENCE_REASONS),
    }
    assert await merge_settings.load_rule(db) == DEFAULT_RULE


async def test_the_refusals_are_the_sentences_the_constraints_carry():
    """The service refuses before PostgreSQL does, and the person reading the
    refusal must not be able to tell which of the two answered. The service
    keeps its own copies (main imports the routers); this keeps them equal."""
    assert CONSTRAINT_MESSAGES["ck_merge_settings_hours_rule"] == (
        merge_settings.HOURS_RULE_MESSAGE
    )
    assert CONSTRAINT_MESSAGES["ck_merge_settings_absence_order"] == merge_settings.ORDER_MESSAGE
    assert "ck_merge_settings_singleton" in CONSTRAINT_MESSAGES


# ---------------------------------------------------------------------------
# The schema
# ---------------------------------------------------------------------------


async def test_the_table_refuses_what_the_card_can_never_send(db):
    await merge_settings.get_settings(db)
    await db.flush()

    assert (
        await _refusal(db, "UPDATE merge_settings SET hours_rule = 'most' WHERE id = 1")
        == "ck_merge_settings_hours_rule"
    )
    assert (
        await _refusal(
            db,
            "UPDATE merge_settings SET absence_order = "
            "ARRAY['sick', 'vacation', 'personal']::varchar(16)[] WHERE id = 1",
        )
        == "ck_merge_settings_absence_order"
    )
    assert (
        await _refusal(
            db,
            "UPDATE merge_settings SET absence_order = "
            "ARRAY['sick', 'sick', 'vacation', 'personal']::varchar(16)[] WHERE id = 1",
        )
        == "ck_merge_settings_absence_order"
    )
    assert (
        await _refusal(db, "INSERT INTO merge_settings (id) VALUES (2)")
        == "ck_merge_settings_singleton"
    )


async def test_the_table_accepts_the_other_rule_and_any_order_of_the_four(db):
    await merge_settings.get_settings(db)
    await db.flush()

    async with db.begin_nested():
        await db.execute(
            text(
                "UPDATE merge_settings SET hours_rule = 'highest', absence_order = "
                "ARRAY['truancy', 'personal', 'vacation', 'sick']::varchar(16)[] WHERE id = 1"
            )
        )

    assert await merge_settings.load_rule(db) == MergeRule(
        "highest", ("truancy", "personal", "vacation", "sick")
    )


# ---------------------------------------------------------------------------
# The service: validation and the journal
# ---------------------------------------------------------------------------


async def test_a_refused_order_leaves_the_hours_rule_unchanged(db, make_worker):
    """Both halves are checked before either is written."""
    from core.errors import ValidationError

    boss = await make_worker("super_admin", tg_chat_id="7200001")

    with pytest.raises(ValidationError) as refusal:
        await merge_settings.set_rule(db, "highest", ["sick", "vacation"], boss)

    assert refusal.value.detail == merge_settings.ORDER_MESSAGE
    assert (await merge_settings.load_rule(db)).hours_rule == "lowest"


async def test_changing_the_rule_names_both_halves_in_the_journal(db, make_worker):
    """What it was is the half the card cannot answer afterwards, and the half
    somebody asking why a disputed day paid what it did needs."""
    boss = await make_worker("super_admin", tg_chat_id="7200002")

    result = await merge_settings.set_rule(
        db, "highest", ["truancy", "personal", "vacation", "sick"], boss
    )
    await db.flush()

    assert result == {
        "hours_rule": "highest",
        "absence_order": ["truancy", "personal", "vacation", "sick"],
        "changed": True,
    }
    assert (await _journal_lines(db))[-1] == (
        "Правила злиття явки: години — менше → більше; порядок відсутностей — "
        "Лікарняний, Відпустка, Відгул, Прогул → Прогул, Відгул, Відпустка, Лікарняний"
    )


async def test_saving_the_same_rule_writes_no_journal_line(db, make_worker):
    boss = await make_worker("super_admin", tg_chat_id="7200003")
    before = await _journal_lines(db)

    result = await merge_settings.set_rule(db, "lowest", list(ABSENCE_REASONS), boss)
    await db.flush()

    assert result["changed"] is False
    assert await _journal_lines(db) == before


# ---------------------------------------------------------------------------
# The two routes
# ---------------------------------------------------------------------------


async def test_a_foreman_may_neither_read_nor_change_how_a_day_is_settled(
    client, make_worker, auth_cookie
):
    """MANAGE_SYSTEM, like every card in «Система»: this rule decides what a
    disputed day pays, and «Бригадир» does not hold it."""
    foreman = await make_worker("sub_admin", tg_chat_id="7200004")

    assert (await client.get(ROUTE, headers=auth_cookie(foreman))).status_code == 403
    refused = await client.put(ROUTE, json={"hours_rule": "highest"}, headers=auth_cookie(foreman))
    assert refused.status_code == 403


async def test_the_rule_is_one_row_for_the_plant(client, make_worker, auth_cookie):
    boss = await make_worker("super_admin", tg_chat_id="7200005")
    other = await make_worker("super_admin", tg_chat_id="7200006")

    read = await client.get(ROUTE, headers=auth_cookie(boss))
    assert read.status_code == 200, read.text
    assert read.json()["data"] == {"hours_rule": "lowest", "absence_order": list(ABSENCE_REASONS)}

    saved = await client.put(ROUTE, json={"hours_rule": "highest"}, headers=auth_cookie(boss))
    assert saved.status_code == 200, saved.text
    assert saved.json()["data"]["changed"] is True

    read = await client.get(ROUTE, headers=auth_cookie(other))
    assert read.json()["data"]["hours_rule"] == "highest"


async def test_a_refused_value_answers_with_the_constraints_sentence(
    client, make_worker, auth_cookie
):
    boss = await make_worker("super_admin", tg_chat_id="7200007")

    for payload, message in (
        ({"hours_rule": "most"}, merge_settings.HOURS_RULE_MESSAGE),
        ({"absence_order": ["sick", "vacation", "personal"]}, merge_settings.ORDER_MESSAGE),
        (
            {"absence_order": ["sick", "sick", "vacation", "personal"]},
            merge_settings.ORDER_MESSAGE,
        ),
    ):
        answer = await client.put(ROUTE, json=payload, headers=auth_cookie(boss))
        assert answer.status_code == 422, answer.text
        assert message in answer.text


# ---------------------------------------------------------------------------
# The payers read the row
# ---------------------------------------------------------------------------


async def _disputed_day(db, make_worker, make_shift, full_name: str):
    """One worker, two foremen: 9h against 4h30."""
    worker = await make_worker(role="worker", full_name=full_name)
    first = await make_shift(await make_worker("sub_admin"), status="closed")
    second = await make_shift(await make_worker("sub_admin"), status="closed")
    first.submitted_at = EARLY
    second.submitted_at = LATE
    db.add_all(
        [
            Attendance(shift_id=first.id, worker_id=worker.id, is_present=True, hours=9, minutes=0),
            Attendance(
                shift_id=second.id, worker_id=worker.id, is_present=True, hours=4, minutes=30
            ),
        ]
    )
    await db.flush()
    return worker


async def test_the_export_pays_the_higher_claim_once_the_director_says_so(
    db, make_worker, make_shift
):
    """End to end through the admin's export: the same rows, two rules."""
    from services.admin_service import get_daily_shift_data

    boss = await make_worker("super_admin", tg_chat_id="7200008")
    await _disputed_day(db, make_worker, make_shift, "Спірний За Правилом")

    rows, _logs = await get_daily_shift_data(db, today_kyiv())
    row = next(r for r in rows if r["Працівник"] == "Спірний За Правилом")
    assert row["Відпрацьовані години"] == "4 год 30 хв"

    await merge_settings.set_rule(db, "highest", None, boss)
    await db.flush()

    rows, _logs = await get_daily_shift_data(db, today_kyiv())
    row = next(r for r in rows if r["Працівник"] == "Спірний За Правилом")
    assert row["Відпрацьовані години"] == "9 год"


async def test_the_live_board_says_what_the_day_settles_to(db, make_worker, make_shift):
    """The dossier marks the variant that matches `merged` «У звіт піде»; the
    figure must come from the same rule the export pays by."""
    boss = await make_worker("super_admin", tg_chat_id="7200009")
    worker = await _disputed_day(db, make_worker, make_shift, "Спірний На Дошці")

    _empty, rows = await director_service.get_live_attendance_board(db, today_kyiv())
    row = next(r for r in rows if r["worker_id"] == worker.id)
    assert row["has_conflict"] is True
    assert (row["merged"]["hours"], row["merged"]["minutes"]) == (4, 30)

    await merge_settings.set_rule(db, "highest", None, boss)
    await db.flush()

    _empty, rows = await director_service.get_live_attendance_board(db, today_kyiv())
    row = next(r for r in rows if r["worker_id"] == worker.id)
    assert (row["merged"]["hours"], row["merged"]["minutes"]) == (9, 0)
