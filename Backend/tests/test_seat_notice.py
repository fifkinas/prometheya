"""«Ваш стіл на сьогодні» («ТГ-1», P-65).

What is pinned here: a seat saved at 08:00 for a 08:45 start is told at 08:15; a
change at 09:00 is told once it settles, on the next pass («ТГ-1b»); no chat, nothing; no seat, nothing; a restart
repeats nothing. Then what the design left to the build: the job needs no bound
phone, a failed send is not told and is tried a bounded number of times, a person
unseated and re-seated at the same table hears nothing more, a drag across the board
is one message, a person marked absent today hears nothing, Sunday and the evening
are silent, the sentence drops what nobody knows, `assigned_by_id` belongs to whoever
first seated the person and cannot be forged, and the settings' door and bounds.
"""

import uuid
from datetime import datetime, time, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy import text as sa_text
from sqlalchemy.exc import IntegrityError

from core.redis_client import redis_client
from core.timeutils import KYIV_TZ, now_kyiv, today_kyiv
from database.models import AdminActionLog, Attendance, CanvasDocument, Workplace
from main import CONSTRAINT_MESSAGES
from services import canvas_service, day_plan, seat_notice, telegram_service
from services.production_service import ensure_settings
from services.scheduler_service import scheduler, start_scheduler

SCHEDULE = "/api/v1/admin/shift-schedule"
BOARD = "/api/v1/personnel/board"
# A Thursday.
THURSDAY = datetime(2026, 11, 5, tzinfo=KYIV_TZ)


def at(hour: int, minute: int, day: datetime = THURSDAY) -> datetime:
    return day.replace(hour=hour, minute=minute)


@pytest_asyncio.fixture(autouse=True)
async def clean_keys():
    """The memory lives in Redis, which no rollback reaches."""
    for prefix in (
        f"{seat_notice.KEY_PREFIX}:*",
        "day_plan:*",
        "canvas_journal:*",
        "rl:shift_schedule*",
    ):
        async for key in redis_client.scan_iter(prefix):
            await redis_client.delete(key)
    yield
    async for key in redis_client.scan_iter(f"{seat_notice.KEY_PREFIX}:*"):
        await redis_client.delete(key)


@pytest.fixture
def sent(monkeypatch) -> list[tuple[str, str]]:
    messages: list[tuple[str, str]] = []

    async def record(chat_id, text, **kwargs):
        messages.append((chat_id, text))
        return True

    monkeypatch.setattr(telegram_service, "send_message", record)
    return messages


@pytest_asyncio.fixture
async def default_times(db):
    """The dev database may hold a value somebody chose; these tests read the shipped pair."""
    settings = await ensure_settings(db)
    settings.shift_start = time(8, 45)
    settings.seat_notice_minutes = 30
    await db.flush()


pytestmark = [pytest.mark.db, pytest.mark.usefixtures("default_times")]


async def make_table(db, label: str = "Зварка 1", active: bool = True) -> Workplace:
    table = Workplace(
        code=f"s_{uuid.uuid4().hex[:10]}", station_kind="welding", label_uk=label, is_active=active
    )
    db.add(table)
    await db.flush()
    return table


def card(table: Workplace, people=(), authors: dict | None = None, x: int = 100) -> dict:
    payload = {"workplace_id": table.id, "people": [p.id for p in people], "posts": []}
    if authors is not None:
        payload["assigned_by_id"] = authors
    return {
        "id": f"wp-{table.id}",
        "kind": "workplace",
        "x": x,
        "y": 100,
        "w": 80,
        "h": 80,
        "z": 1,
        "payload": payload,
    }


async def write_doc(db, key: str, items: list[dict]) -> None:
    row = (
        await db.execute(select(CanvasDocument).where(CanvasDocument.doc_key == key))
    ).scalar_one_or_none()
    if row is None:
        db.add(CanvasDocument(doc_key=key, items=items, version=1))
    else:
        row.items = items
    await db.flush()


async def plan_today(db, items: list[dict], day: datetime = THURSDAY) -> None:
    await write_doc(db, day_plan.day_key(day.date()), items)


def worker_with_chat(make_worker, **kwargs):
    return make_worker(
        full_name=kwargs.pop("full_name", "Шевченко Олена"),
        tg_chat_id=kwargs.pop("tg_chat_id", f"7{uuid.uuid4().int % 10**9}"),
        **kwargs,
    )


# --------------------------------------------------------------------------
# P-65's own five
# --------------------------------------------------------------------------


async def test_a_seat_saved_at_eight_is_told_at_a_quarter_past_and_not_before(
    db, make_worker, sent
):
    person = await worker_with_chat(make_worker)
    table = await make_table(db)
    await plan_today(db, [card(table, [person])])

    assert await seat_notice.notify_seats(db, at(8, 0)) == 0
    assert await seat_notice.notify_seats(db, at(8, 14)) == 0
    assert sent == []

    assert await seat_notice.notify_seats(db, at(8, 15)) == 1
    assert sent == [(person.tg_chat_id, "Олена, сьогодні ваш стіл - «Зварка 1».")]


async def test_a_change_at_nine_is_told_on_the_next_pass_in_its_own_words(db, make_worker, sent):
    person = await worker_with_chat(make_worker)
    first, second = await make_table(db), await make_table(db, "Зварка 2")
    await plan_today(db, [card(first, [person])])
    await seat_notice.notify_seats(db, at(8, 15))

    await plan_today(db, [card(second, [person])])
    assert await seat_notice.notify_seats(db, at(9, 0)) == 0
    assert await seat_notice.notify_seats(db, at(9, 1)) == 1

    assert sent[-1] == (person.tg_chat_id, "Ваш стіл змінено: тепер «Зварка 2».")


async def test_no_chat_no_message(db, make_worker, sent):
    person = await make_worker(full_name="Без Чату", tg_chat_id=None)
    await plan_today(db, [card(await make_table(db), [person])])

    assert await seat_notice.notify_seats(db, at(8, 15)) == 0
    assert sent == []


async def test_no_seat_no_message(db, make_worker, sent):
    await worker_with_chat(make_worker)
    await plan_today(db, [card(await make_table(db), [])])

    assert await seat_notice.notify_seats(db, at(8, 15)) == 0
    assert sent == []


async def test_a_restart_repeats_nothing(db, make_worker, sent):
    """A new process has nothing but Redis: every later pass finds the table already told."""
    person = await worker_with_chat(make_worker)
    await plan_today(db, [card(await make_table(db), [person])])

    await seat_notice.notify_seats(db, at(8, 15))
    await seat_notice.notify_seats(db, at(8, 16))
    await seat_notice.notify_seats(db, at(10, 0))

    assert len(sent) == 1


async def test_a_backend_down_at_the_moment_tells_on_the_next_pass(db, make_worker, sent):
    person = await worker_with_chat(make_worker)
    await plan_today(db, [card(await make_table(db), [person])])

    assert await seat_notice.notify_seats(db, at(8, 40)) == 1
    assert "сьогодні ваш стіл" in sent[0][1]


# --------------------------------------------------------------------------
# Who is told
# --------------------------------------------------------------------------


async def test_a_chat_with_no_bound_phone_is_told(db, make_worker, sent):
    """Nine workers on the plant have a chat and no anchor: no backfill, by design."""
    person = await worker_with_chat(make_worker)
    assert person.tg_bound_device_id is None
    await plan_today(db, [card(await make_table(db), [person])])

    assert await seat_notice.notify_seats(db, at(8, 15)) == 1


async def test_the_default_plan_counts_when_the_day_has_none_of_its_own(db, make_worker, sent):
    person = await worker_with_chat(make_worker)
    await write_doc(db, day_plan.DEFAULT_KEY, [card(await make_table(db), [person])])

    assert await seat_notice.notify_seats(db, at(8, 15)) == 1


async def test_a_hidden_or_archived_person_is_not_told(db, make_worker, sent):
    hidden = await worker_with_chat(make_worker, is_hidden=True)
    archived = await worker_with_chat(make_worker, archived_at=now_kyiv())
    await plan_today(
        db, [card(await make_table(db), [hidden]), card(await make_table(db), [archived])]
    )

    assert await seat_notice.notify_seats(db, at(8, 15)) == 0
    assert sent == []


async def test_a_table_switched_off_is_not_a_seat(db, make_worker, sent):
    person = await worker_with_chat(make_worker)
    await plan_today(db, [card(await make_table(db, active=False), [person])])

    assert await seat_notice.notify_seats(db, at(8, 15)) == 0


async def test_a_post_rule_and_a_table_on_paper_seat_nobody(db, make_worker, sent):
    await worker_with_chat(make_worker)
    table = await make_table(db)
    post_card = card(table)
    post_card["payload"]["posts"] = ["welder"]
    paper = {
        **card(table, x=300),
        "id": "paper",
        "payload": {"planned_code": "p1_1", "people": [], "posts": []},
    }
    await plan_today(db, [post_card, paper])

    assert await seat_notice.notify_seats(db, at(8, 15)) == 0


# --------------------------------------------------------------------------
# The decisions the design left open
# --------------------------------------------------------------------------


async def test_sunday_is_silent(db, make_worker, sent):
    sunday = THURSDAY + timedelta(days=3)
    person = await worker_with_chat(make_worker)
    await plan_today(db, [card(await make_table(db), [person])], day=sunday)

    assert await seat_notice.notify_seats(db, at(8, 15, sunday)) == 0
    assert sent == []


async def test_saturday_works(db, make_worker, sent):
    saturday = THURSDAY + timedelta(days=2)
    person = await worker_with_chat(make_worker)
    await plan_today(db, [card(await make_table(db), [person])], day=saturday)

    assert await seat_notice.notify_seats(db, at(8, 15, saturday)) == 1


async def test_nothing_goes_out_from_seven_in_the_evening(db, make_worker, sent):
    person = await worker_with_chat(make_worker)
    await plan_today(db, [card(await make_table(db), [person])])

    assert await seat_notice.notify_seats(db, at(19, 0)) == 0
    assert await seat_notice.notify_seats(db, at(23, 59)) == 0
    assert sent == []
    assert await seat_notice.notify_seats(db, at(18, 59)) == 1


async def test_a_failed_send_is_not_told_and_goes_again_after_the_pause(
    db, make_worker, monkeypatch
):
    person = await worker_with_chat(make_worker)
    await plan_today(db, [card(await make_table(db), [person])])
    calls: list[str] = []
    answers = [False, True]

    async def flaky(chat_id, text, **kwargs):
        calls.append(text)
        return answers.pop(0)

    monkeypatch.setattr(telegram_service, "send_message", flaky)

    assert await seat_notice.notify_seats(db, at(8, 15)) == 0
    assert await redis_client.get(seat_notice.seat_key(person.id, THURSDAY.date())) is None

    assert await seat_notice.notify_seats(db, at(8, 16)) == 0
    assert len(calls) == 1

    assert await seat_notice.notify_seats(db, at(8, 25)) == 1
    assert len(calls) == 2
    assert "сьогодні ваш стіл" in calls[1]


async def test_a_chat_that_never_answers_is_given_up_after_three_tries(
    db, make_worker, monkeypatch
):
    person = await worker_with_chat(make_worker)
    await plan_today(db, [card(await make_table(db), [person])])
    calls: list[str] = []

    async def refused(chat_id, text, **kwargs):
        calls.append(text)
        return False

    monkeypatch.setattr(telegram_service, "send_message", refused)

    for minute in range(0, 120, 5):
        await seat_notice.notify_seats(db, at(8, 15) + timedelta(minutes=minute))

    assert len(calls) == seat_notice.MAX_SEND_TRIES


async def test_a_send_that_raises_counts_as_failed_and_others_still_go(
    db, make_worker, monkeypatch
):
    broken = await worker_with_chat(make_worker, full_name="Зламаний Чат")
    fine = await worker_with_chat(make_worker, full_name="Справний Чат")
    await plan_today(
        db, [card(await make_table(db), [broken]), card(await make_table(db, "Інший"), [fine])]
    )
    delivered: list[str] = []

    async def half(chat_id, text, **kwargs):
        if chat_id == broken.tg_chat_id:
            raise RuntimeError("telegram blew up")
        delivered.append(chat_id)
        return True

    monkeypatch.setattr(telegram_service, "send_message", half)

    assert await seat_notice.notify_seats(db, at(8, 15)) == 1
    assert delivered == [fine.tg_chat_id]
    assert await redis_client.get(seat_notice.seat_key(broken.id, THURSDAY.date())) is None


async def test_a_failed_change_keeps_the_table_they_were_told(db, make_worker, monkeypatch, sent):
    person = await worker_with_chat(make_worker)
    first, second = await make_table(db), await make_table(db, "Зварка 2")
    await plan_today(db, [card(first, [person])])
    await seat_notice.notify_seats(db, at(8, 15))

    calls: list[str] = []

    async def refused(chat_id, text, **kwargs):
        calls.append(text)
        return False

    monkeypatch.setattr(telegram_service, "send_message", refused)
    await plan_today(db, [card(second, [person])])
    await seat_notice.notify_seats(db, at(9, 0))
    await seat_notice.notify_seats(db, at(9, 1))

    assert len(calls) == 1
    key = seat_notice.seat_key(person.id, THURSDAY.date())
    assert await redis_client.get(key) == str(first.id)


async def test_redis_down_sends_nothing(db, make_worker, sent, monkeypatch):
    """Without the memory every pass would repeat the whole list."""
    person = await worker_with_chat(make_worker)
    await plan_today(db, [card(await make_table(db), [person])])

    async def down(*args, **kwargs):
        raise ConnectionError("redis is gone")

    monkeypatch.setattr(seat_notice.redis_client, "mget", down)

    assert await seat_notice.notify_seats(db, at(8, 15)) == 0
    assert sent == []


async def test_unseated_says_nothing_and_a_reseat_at_the_same_table_does_not_misfire(
    db, make_worker, sent
):
    person = await worker_with_chat(make_worker)
    table = await make_table(db)
    await plan_today(db, [card(table, [person])])
    await seat_notice.notify_seats(db, at(8, 15))

    await plan_today(db, [card(table, [])])
    assert await seat_notice.notify_seats(db, at(9, 0)) == 0

    await plan_today(db, [card(table, [person])])
    assert await seat_notice.notify_seats(db, at(9, 30)) == 0
    assert len(sent) == 1


async def test_unseated_then_seated_elsewhere_is_a_change(db, make_worker, sent):
    person = await worker_with_chat(make_worker)
    first, second = await make_table(db), await make_table(db, "Зварка 2")
    await plan_today(db, [card(first, [person])])
    await seat_notice.notify_seats(db, at(8, 15))
    await plan_today(db, [card(first, [])])
    await seat_notice.notify_seats(db, at(9, 0))

    await plan_today(db, [card(second, [person])])
    assert await seat_notice.notify_seats(db, at(9, 30)) == 0
    assert await seat_notice.notify_seats(db, at(9, 31)) == 1
    assert sent[-1][1].startswith("Ваш стіл змінено")


async def test_back_to_the_first_table_is_a_change_too(db, make_worker, sent):
    person = await worker_with_chat(make_worker)
    first, second = await make_table(db), await make_table(db, "Зварка 2")
    await plan_today(db, [card(first, [person])])
    await seat_notice.notify_seats(db, at(8, 15))
    await plan_today(db, [card(second, [person])])
    await seat_notice.notify_seats(db, at(8, 30))
    await seat_notice.notify_seats(db, at(8, 31))

    await plan_today(db, [card(first, [person])])
    assert await seat_notice.notify_seats(db, at(8, 45)) == 0
    assert await seat_notice.notify_seats(db, at(8, 46)) == 1
    assert sent[-1][1] == "Ваш стіл змінено: тепер «Зварка 1»."


# --------------------------------------------------------------------------
# «ТГ-1b»: a change settles, an absence silences
# --------------------------------------------------------------------------


async def test_a_drag_across_three_tables_is_one_message_naming_the_last(db, make_worker, sent):
    person = await worker_with_chat(make_worker)
    first = await make_table(db)
    a, b, c = [await make_table(db, f"Стіл {name}") for name in "ABC"]
    await plan_today(db, [card(first, [person])])
    await seat_notice.notify_seats(db, at(8, 15))

    for minute, table in ((0, a), (1, b), (2, c)):
        await plan_today(db, [card(table, [person])])
        assert await seat_notice.notify_seats(db, at(9, minute)) == 0
    assert await seat_notice.notify_seats(db, at(9, 3)) == 1
    assert await seat_notice.notify_seats(db, at(9, 4)) == 0

    assert [text for _chat, text in sent[1:]] == ["Ваш стіл змінено: тепер «Стіл C»."]


async def test_the_first_message_goes_on_the_first_pass(db, make_worker, sent):
    person = await worker_with_chat(make_worker)
    await plan_today(db, [card(await make_table(db), [person])])

    assert await seat_notice.notify_seats(db, at(8, 15)) == 1
    assert "сьогодні ваш стіл" in sent[0][1]


async def test_back_to_the_told_table_before_it_settles_says_nothing(db, make_worker, sent):
    person = await worker_with_chat(make_worker)
    first, second = await make_table(db), await make_table(db, "Зварка 2")
    await plan_today(db, [card(first, [person])])
    await seat_notice.notify_seats(db, at(8, 15))

    await plan_today(db, [card(second, [person])])
    assert await seat_notice.notify_seats(db, at(9, 0)) == 0
    await plan_today(db, [card(first, [person])])
    assert await seat_notice.notify_seats(db, at(9, 1)) == 0
    assert await seat_notice.notify_seats(db, at(9, 2)) == 0
    assert len(sent) == 1

    # The table seen last is the told one, so a later move is seen twice again.
    await plan_today(db, [card(second, [person])])
    assert await seat_notice.notify_seats(db, at(9, 3)) == 0


async def test_taken_off_the_board_mid_drag_is_not_told_the_table_passed_through(
    db, make_worker, sent
):
    person = await worker_with_chat(make_worker)
    first, second = await make_table(db), await make_table(db, "Зварка 2")
    await plan_today(db, [card(first, [person])])
    await seat_notice.notify_seats(db, at(8, 15))

    await plan_today(db, [card(second, [person])])
    await seat_notice.notify_seats(db, at(9, 0))
    await plan_today(db, [card(second, [])])
    assert await seat_notice.notify_seats(db, at(9, 1)) == 0
    assert await seat_notice.notify_seats(db, at(9, 2)) == 0

    assert len(sent) == 1


async def test_the_seen_key_lives_as_long_as_the_told_one(db, make_worker, sent):
    person = await worker_with_chat(make_worker)
    await plan_today(db, [card(await make_table(db), [person])])
    await seat_notice.notify_seats(db, at(8, 15))

    day = THURSDAY.date()
    told_ttl = await redis_client.ttl(seat_notice.seat_key(person.id, day))
    seen_ttl = await redis_client.ttl(seat_notice.seen_key(person.id, day))
    assert seat_notice.KEY_SECONDS - 5 <= seen_ttl <= seat_notice.KEY_SECONDS
    assert abs(seen_ttl - told_ttl) <= 5


async def mark(db, shift, person, present: bool, reason: str | None = None) -> None:
    db.add(
        Attendance(
            shift_id=shift.id,
            worker_id=person.id,
            is_present=present,
            hours=9 if present else 0,
            absence_reason=reason,
        )
    )
    await db.flush()


async def test_marked_absent_by_the_foreman_is_told_nothing(db, make_worker, make_shift, sent):
    foreman = await make_worker(role="sub_admin", full_name="Бондар Іван", tg_chat_id=None)
    person = await worker_with_chat(make_worker)
    first, second = await make_table(db), await make_table(db, "Зварка 2")
    await plan_today(db, [card(first, [person])])
    await mark(db, await make_shift(foreman, date=THURSDAY.date()), person, False, "Відгул")

    assert await seat_notice.notify_seats(db, at(8, 15)) == 0
    await plan_today(db, [card(second, [person])])
    assert await seat_notice.notify_seats(db, at(9, 0)) == 0
    assert await seat_notice.notify_seats(db, at(9, 1)) == 0
    assert sent == []


async def test_an_absence_marked_after_the_morning_silences_the_change(
    db, make_worker, make_shift, sent
):
    foreman = await make_worker(role="sub_admin", full_name="Бондар Іван", tg_chat_id=None)
    person = await worker_with_chat(make_worker)
    first, second = await make_table(db), await make_table(db, "Зварка 2")
    await plan_today(db, [card(first, [person])])
    assert await seat_notice.notify_seats(db, at(8, 15)) == 1

    shift = await make_shift(foreman, date=THURSDAY.date())
    await mark(db, shift, person, False, "Лікарняний")
    await plan_today(db, [card(second, [person])])
    assert await seat_notice.notify_seats(db, at(9, 0)) == 0
    assert await seat_notice.notify_seats(db, at(9, 1)) == 0
    assert len(sent) == 1


async def test_a_self_mark_of_absence_is_told_nothing(db, make_worker, make_shift, sent):
    """«Моя явка» writes into the person's own shift: the same row, the same silence."""
    person = await worker_with_chat(make_worker, role="senior")
    await plan_today(db, [card(await make_table(db), [person])])
    await mark(db, await make_shift(person, date=THURSDAY.date()), person, False, "Відгул")

    assert await seat_notice.notify_seats(db, at(8, 15)) == 0
    assert sent == []


async def test_present_or_unmarked_is_told_as_before(db, make_worker, make_shift, sent):
    foreman = await make_worker(role="sub_admin", full_name="Бондар Іван", tg_chat_id=None)
    present = await worker_with_chat(make_worker, full_name="Присутня Олена")
    unmarked = await worker_with_chat(make_worker, full_name="Невідмічений Петро")
    await plan_today(
        db,
        [card(await make_table(db), [present]), card(await make_table(db, "Інший"), [unmarked])],
    )
    await mark(db, await make_shift(foreman, date=THURSDAY.date()), present, True)

    assert await seat_notice.notify_seats(db, at(8, 15)) == 2


async def test_an_absence_on_another_day_does_not_count(db, make_worker, make_shift, sent):
    foreman = await make_worker(role="sub_admin", full_name="Бондар Іван", tg_chat_id=None)
    person = await worker_with_chat(make_worker)
    await plan_today(db, [card(await make_table(db), [person])])
    yesterday = (THURSDAY - timedelta(days=1)).date()
    await mark(db, await make_shift(foreman, date=yesterday), person, False, "Відгул")

    assert await seat_notice.notify_seats(db, at(8, 15)) == 1


async def test_a_new_day_starts_a_new_memory(db, make_worker, sent):
    person = await worker_with_chat(make_worker)
    table = await make_table(db)
    friday = THURSDAY + timedelta(days=1)
    await write_doc(db, day_plan.DEFAULT_KEY, [card(table, [person])])

    await seat_notice.notify_seats(db, at(8, 15))
    await seat_notice.notify_seats(db, at(8, 15, friday))

    assert len(sent) == 2
    assert all("сьогодні ваш стіл" in text for _chat, text in sent)


async def test_a_new_start_and_n_move_the_moment(db, make_worker, sent):
    person = await worker_with_chat(make_worker)
    await plan_today(db, [card(await make_table(db), [person])])
    settings = await ensure_settings(db)
    settings.shift_start = time(9, 0)
    settings.seat_notice_minutes = 10
    await db.flush()

    assert await seat_notice.notify_seats(db, at(8, 49)) == 0
    assert await seat_notice.notify_seats(db, at(8, 50)) == 1


# --------------------------------------------------------------------------
# The sentence
# --------------------------------------------------------------------------


async def test_the_whole_sentence_names_zone_room_and_who(db, make_worker, sent):
    foreman = await make_worker(full_name="Бондар Іван", tg_chat_id=None)
    person = await worker_with_chat(make_worker)
    table = await make_table(db)
    scheme = [
        {
            "id": "zone-1",
            "kind": "zone",
            "x": 0,
            "y": 0,
            "w": 400,
            "h": 400,
            "z": 0,
            "payload": {"label": "Зварювання", "letter": "w"},
        },
        {
            "id": "room-1",
            "kind": "room",
            "x": 0,
            "y": 0,
            "w": 800,
            "h": 800,
            "z": 0,
            "payload": {"label": "Цех 1"},
        },
        {**card(table), "payload": {"workplace_id": table.id}},
    ]
    await write_doc(db, day_plan.HALL_KEY, scheme)
    await plan_today(db, [card(table, [person], {str(person.id): foreman.id})])

    await seat_notice.notify_seats(db, at(8, 15))

    assert sent[0][1] == (
        "Олена, сьогодні ваш стіл - «Зварка 1» (Зварювання, Цех 1). Посадив(ла): Бондар Іван."
    )


async def test_a_hidden_author_is_never_named(db, make_worker, sent):
    keeper = await make_worker(full_name="Прихований Автор", is_hidden=True, tg_chat_id=None)
    person = await worker_with_chat(make_worker)
    await plan_today(db, [card(await make_table(db), [person], {str(person.id): keeper.id})])

    await seat_notice.notify_seats(db, at(8, 15))

    assert "Посадив" not in sent[0][1]


async def test_a_name_is_escaped_for_telegrams_html(db, make_worker, sent):
    person = await worker_with_chat(make_worker)
    await plan_today(db, [card(await make_table(db, "A<b>&C"), [person])])

    await seat_notice.notify_seats(db, at(8, 15))

    assert "«A&lt;b&gt;&amp;C»" in sent[0][1]


def test_the_given_name_is_the_second_word():
    assert seat_notice.given_name("Шевченко Олена Петрівна") == "Олена"
    assert seat_notice.given_name("Мононім") == "Мононім"


# --------------------------------------------------------------------------
# The plan remembers its author
# --------------------------------------------------------------------------


async def _save(db, actor, key, version, items):
    return await canvas_service.save_document(db, actor, key, version, items)


def _authors(view: dict) -> dict:
    return view["items"][0]["payload"].get("assigned_by_id", {})


async def test_the_saver_is_the_author_of_a_new_seat_only(db, make_worker):
    first_saver = await make_worker(role="super_admin", full_name="Перший Зберігач")
    second_saver = await make_worker(role="super_admin", full_name="Другий Зберігач")
    person = await make_worker(full_name="Шевченко Олена")
    other = await make_worker(full_name="Бондар Іван")
    table = await make_table(db)
    key = day_plan.day_key(today_kyiv())

    view = await _save(db, first_saver, key, 0, [card(table, [person])])
    assert _authors(view) == {str(person.id): first_saver.id}

    view = await _save(db, second_saver, key, view["version"], [card(table, [person, other])])
    assert _authors(view) == {str(person.id): first_saver.id, str(other.id): second_saver.id}


async def test_moving_a_person_makes_the_mover_the_author(db, make_worker):
    first_saver = await make_worker(role="super_admin", full_name="Перший Зберігач")
    mover = await make_worker(role="super_admin", full_name="Другий Зберігач")
    person = await make_worker(full_name="Шевченко Олена")
    one, two = await make_table(db), await make_table(db)
    key = day_plan.day_key(today_kyiv())

    view = await _save(db, first_saver, key, 0, [card(one, [person]), card(two, [], x=300)])
    view = await _save(db, mover, key, view["version"], [card(one, []), card(two, [person], x=300)])

    assert view["items"][1]["payload"]["assigned_by_id"] == {str(person.id): mover.id}
    assert "assigned_by_id" not in view["items"][0]["payload"]


async def test_a_seat_from_before_the_field_keeps_saying_nothing(db, make_worker):
    saver = await make_worker(role="super_admin", full_name="Новий Зберігач")
    person = await make_worker(full_name="Шевченко Олена")
    table = await make_table(db)
    key = day_plan.day_key(today_kyiv())
    await plan_today(db, [card(table, [person])], day=now_kyiv())
    row = (
        await db.execute(select(CanvasDocument).where(CanvasDocument.doc_key == key))
    ).scalar_one()

    view = await _save(db, saver, key, row.version, [card(table, [person])])

    assert _authors(view) == {}


async def test_a_days_first_save_keeps_the_default_plans_authors(db, make_worker):
    writer = await make_worker(role="super_admin", full_name="Автор Плану")
    saver = await make_worker(role="super_admin", full_name="Новий Зберігач")
    person = await make_worker(full_name="Шевченко Олена")
    table = await make_table(db)
    await write_doc(db, day_plan.DEFAULT_KEY, [card(table, [person], {str(person.id): writer.id})])

    view = await _save(db, saver, day_plan.day_key(today_kyiv()), 0, [card(table, [person])])

    assert _authors(view) == {str(person.id): writer.id}


async def test_a_client_cannot_write_the_author(db, make_worker, client, auth_cookie):
    director = await make_worker(role="super_admin", full_name="Справжній Автор")
    someone = await make_worker(full_name="Хтось Інший")
    person = await make_worker(full_name="Шевченко Олена")
    table = await make_table(db)

    forged = card(table, [person], {str(person.id): someone.id})
    resp = await client.put(
        f"{BOARD}?day={today_kyiv().isoformat()}",
        json={"version": 0, "items": [forged]},
        headers=auth_cookie(director),
    )

    assert resp.status_code == 200, resp.text
    assert _authors(resp.json()["data"]) == {str(person.id): director.id}


# --------------------------------------------------------------------------
# The settings
# --------------------------------------------------------------------------


async def test_the_card_reads_the_defaults(db, make_worker, client, auth_cookie):
    director = await make_worker(role="super_admin")
    resp = await client.get(SCHEDULE, headers=auth_cookie(director))

    assert resp.status_code == 200
    assert resp.json()["data"] == {
        "shift_start": "08:45",
        "seat_notice_minutes": 30,
        "notice_at": "08:15",
    }


async def test_a_save_is_journaled_and_the_same_values_write_nothing(
    db, make_worker, client, auth_cookie
):
    director = await make_worker(role="super_admin")
    headers = auth_cookie(director)

    resp = await client.put(
        SCHEDULE, json={"shift_start": "09:00", "seat_notice_minutes": 15}, headers=headers
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["notice_at"] == "08:45"

    await client.put(
        SCHEDULE, json={"shift_start": "09:00", "seat_notice_minutes": 15}, headers=headers
    )
    lines = (
        (
            await db.execute(
                select(AdminActionLog).where(AdminActionLog.description.like("Початок зміни:%"))
            )
        )
        .scalars()
        .all()
    )
    assert len(lines) == 1


@pytest.mark.parametrize(
    ("start", "minutes", "words"),
    [
        ("8:45", 30, "ГГ:ХХ"),
        ("25:00", 30, "ГГ:ХХ"),
        ("08:45:10", 30, "ГГ:ХХ"),
        ("", 30, "ГГ:ХХ"),
        ("05:59", 30, "від 06:00"),
        ("19:00", 30, "від 06:00"),
        ("08:45", 0, "5–240"),
        ("08:45", 4, "5–240"),
        ("08:45", 241, "5–240"),
        ("08:45", 166, "раніше 06:00"),
    ],
)
async def test_a_value_out_of_bounds_is_refused_in_ukrainian(
    db, make_worker, client, auth_cookie, start, minutes, words
):
    director = await make_worker(role="super_admin")
    resp = await client.put(
        SCHEDULE,
        json={"shift_start": start, "seat_notice_minutes": minutes},
        headers=auth_cookie(director),
    )

    assert resp.status_code == 422, resp.text
    assert words in resp.text


async def test_the_edge_of_the_window_is_allowed(db, make_worker, client, auth_cookie):
    director = await make_worker(role="super_admin")
    resp = await client.put(
        SCHEDULE,
        json={"shift_start": "08:45", "seat_notice_minutes": 165},
        headers=auth_cookie(director),
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["notice_at"] == "06:00"


async def test_the_read_and_the_write_stand_behind_manage_system(
    db, make_worker, client, auth_cookie
):
    worker = await make_worker(role="worker")
    headers = auth_cookie(worker)

    assert (await client.get(SCHEDULE, headers=headers)).status_code == 403
    resp = await client.put(
        SCHEDULE, json={"shift_start": "09:00", "seat_notice_minutes": 15}, headers=headers
    )
    assert resp.status_code == 403


@pytest.mark.parametrize(
    ("column", "value", "constraint"),
    [
        ("shift_start", time(19, 30), "ck_production_settings_shift_start"),
        ("shift_start", time(8, 45, 30), "ck_production_settings_shift_start"),
        ("seat_notice_minutes", 0, "ck_production_settings_seat_notice"),
        ("seat_notice_minutes", 200, "ck_production_settings_seat_notice_window"),
    ],
)
async def test_the_schema_refuses_what_the_service_refuses(db, column, value, constraint):
    settings = await ensure_settings(db)
    with pytest.raises(IntegrityError, match=constraint):
        async with db.begin_nested():
            setattr(settings, column, value)
            await db.flush()
    assert constraint in CONSTRAINT_MESSAGES


async def test_the_columns_ship_with_the_designs_defaults(db):
    rows = await db.execute(
        sa_text(
            "SELECT column_name, column_default FROM information_schema.columns "
            "WHERE table_name = 'production_settings' "
            "AND column_name IN ('shift_start', 'seat_notice_minutes')"
        )
    )
    defaults = dict(rows.tuples().all())
    assert defaults["seat_notice_minutes"] == "30"
    assert defaults["shift_start"].startswith("'08:45")


def test_the_pass_is_registered_under_job_guard_every_minute(monkeypatch):
    monkeypatch.setattr(scheduler, "start", lambda *a, **k: None)
    start_scheduler()
    try:
        jobs = [job for job in scheduler.get_jobs() if job.name == "notify_seats"]
        assert len(jobs) == 1
        assert hasattr(jobs[0].func, "__wrapped__")
        assert jobs[0].func.__wrapped__ is seat_notice.notify_seats
    finally:
        scheduler.remove_all_jobs()


async def test_a_pass_that_fails_re_raises_for_job_guard(db, monkeypatch):
    """Invariant 22: a pass that died quietly reads as a morning when nobody has a table."""

    async def broken(*args, **kwargs):
        raise RuntimeError("the plan cannot be read")

    monkeypatch.setattr(seat_notice, "_notices", broken)

    with pytest.raises(RuntimeError):
        await seat_notice.notify_seats(db, at(8, 15))
