"""The norm balance over the unpaid days («КЯ-5», 25.10.2026).

Pinned: a −20 % day and a +30 % day net +10 %; a paid day is listed, frozen and
left out; the first unpaid day is `since`; a day whose output has no norm is
not a day of the balance; the units are counted in the dominant article; the
board, the phone and the person sheet carry the same figure; the evening
export's message names who came in under the norm and says nothing when
nobody did.
"""

import contextlib
import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from core.permissions import Permission
from core.role_registry import refresh_roles
from core.security import permissions_for
from core.serials import mint_serial
from core.timeutils import start_of_day_kyiv, today_kyiv
from database.models import (
    BatteryConfig,
    BatteryUnit,
    NormBalanceReset,
    PremiumPaidDay,
    PremiumPayout,
    Role,
    RolePermission,
    StageEvent,
)
from services import export_job, norm_balance
from services.gdrive_service import DriveUpload

pytestmark = pytest.mark.db

PEOPLE = "/api/v1/production/people"
PRODUCTION = "/api/v1/auth/profile/production"


@pytest_asyncio.fixture(autouse=True)
async def charts_budget():
    """The balance and charts share one rate bucket; each test starts it afresh."""
    from core.redis_client import redis_client

    with contextlib.suppress(RuntimeError):
        await redis_client.connection_pool.disconnect()
    async for key in redis_client.scan_iter("rl:production_charts:*"):
        await redis_client.delete(key)
    yield
    with contextlib.suppress(RuntimeError):
        await redis_client.connection_pool.disconnect()


async def a_card(db, norm_weld: int | None = 10) -> BatteryConfig:
    card = BatteryConfig(name=f"BAL-{uuid.uuid4().hex[:6]}", norm=1, norm_weld=norm_weld)
    db.add(card)
    await db.flush()
    return card


async def scans(db, card, person, stage: str, packs: int, days_ago: int = 0):
    """`packs` first-pass scans at `stage`, four minutes apart, before noon `days_ago` back."""
    noon = start_of_day_kyiv(today_kyiv() - timedelta(days=days_ago)) + timedelta(hours=12)
    for i in range(packs):
        n = (await db.execute(text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
        unit = BatteryUnit(serial=mint_serial(n), battery_id=card.id, current_stage=stage)
        db.add(unit)
        await db.flush()
        db.add(
            StageEvent(
                unit_id=unit.id,
                stage=stage,
                pass_no=1,
                worker_id=person.id,
                scanned_at=noon - timedelta(minutes=4 * (packs - i)),
                source="station",
            )
        )
    await db.flush()


async def pay(db, person, days_ago: int, voided: bool = False) -> None:
    """A premium receipt settling one day: what freezes the balance since «ПР-1»."""
    day = today_kyiv() - timedelta(days=days_ago)
    stamp = start_of_day_kyiv(today_kyiv()) if voided else None
    payout = PremiumPayout(
        worker_id=person.id,
        date_from=day,
        date_to=day,
        base_amount=Decimal("120"),
        coefficient=Decimal("1.30"),
        amount=Decimal("156"),
        percent=Decimal("110.0"),
        days_count=1,
        voided_at=stamp,
        void_reason="перевірка" if voided else None,
    )
    db.add(payout)
    await db.flush()
    db.add(
        PremiumPaidDay(
            payout_id=payout.id,
            worker_id=person.id,
            day=day,
            percent=Decimal("110.0"),
            hours=Decimal("8"),
            rate_amount=Decimal("150"),
            delta_amount=Decimal("120"),
            void=voided,
        )
    )
    await db.flush()


def ago(days: int) -> str:
    return (today_kyiv() - timedelta(days=days)).isoformat()


async def a_week(db, make_worker):
    """−20 % four days back, +30 % three back, −50 % two back (paid), a no-norm day one back."""
    card = await a_card(db, norm_weld=10)
    blank = await a_card(db, norm_weld=None)
    person = await make_worker("worker", full_name="Баланс Тарас Іванович")
    await scans(db, card, person, "welded", 8, days_ago=4)
    await scans(db, card, person, "welded", 13, days_ago=3)
    await scans(db, card, person, "welded", 5, days_ago=2)
    await scans(db, blank, person, "welded", 6, days_ago=1)
    await pay(db, person, days_ago=2)
    return card, person


async def test_a_short_day_and_a_good_one_net_and_a_paid_day_is_frozen(
    db, client, auth_cookie, make_worker
):
    director = await make_worker("super_admin", tg_chat_id="5520001")
    card, person = await a_week(db, make_worker)

    answer = await client.get(
        f"{PEOPLE}/{person.id}/norm-balance",
        params={"start": ago(6), "end": ago(0)},
        headers=auth_cookie(director),
    )
    assert answer.status_code == 200, answer.text
    data = answer.json()["data"]
    # −20 + 30 = +10 %; the paid −50 % day is out of it.
    assert data["balance_percent"] == 10.0
    assert data["balance_days"] == 0.1
    assert data["since"] == ago(4)
    assert data["unpaid_days"] == 2
    assert data["paid_days"] == 1
    # The no-norm day is not a day of the balance at all.
    assert [d["date"] for d in data["days"]] == [ago(4), ago(3), ago(2)]
    assert [d["paid"] for d in data["days"]] == [False, False, True]
    assert [d["delta_percent"] for d in data["days"]] == [-20.0, 30.0, -50.0]
    first = data["days"][0]["tasks"][0]["articles"][0]
    assert first == {"battery_name": card.name, "count": 8, "norm": 10, "delta_units": -2}
    # 0,1 of a day of a 10-a-shift article is one pack.
    assert data["balance_units"] == 1
    assert data["unit_article"] == card.name
    assert data["text"] == f"+0,1 дня ≈ +1 шт {card.name}"


async def test_a_voided_receipt_settles_nothing(db, make_worker):
    card = await a_card(db, norm_weld=10)
    person = await make_worker("worker")
    await scans(db, card, person, "welded", 5, days_ago=1)
    await pay(db, person, days_ago=1, voided=True)

    data = await norm_balance.person_balance(
        db, person.id, today_kyiv() - timedelta(days=3), today_kyiv()
    )
    assert data["days"][0]["paid"] is False
    assert data["balance_percent"] == -50.0
    assert data["text"] == f"{norm_balance.MINUS}0,5 дня ≈ {norm_balance.MINUS}5 шт {card.name}"


async def test_no_day_with_a_norm_is_no_balance(db, make_worker):
    blank = await a_card(db, norm_weld=None)
    person = await make_worker("worker")
    await scans(db, blank, person, "welded", 4, days_ago=1)

    data = await norm_balance.person_balance(
        db, person.id, today_kyiv() - timedelta(days=3), today_kyiv()
    )
    assert data["days"] == []
    assert data["balance_days"] is None
    assert data["text"] is None
    assert norm_balance.sheet_line(data) is None


async def test_assembly_and_testing_days_count_nothing_on_the_balance(db, make_worker):
    """«У-5b»: only welding and soldering have a norm; a welder's day beside them is unchanged."""
    card = await a_card(db, norm_weld=10)
    person = await make_worker("worker")
    await scans(db, card, person, "assembled", 12, days_ago=3)
    await scans(db, card, person, "assembled", 9, days_ago=2)
    # Those nine were verdicts at a testing table; a pack's stage has no «tested_ok».
    await db.execute(
        text(
            "UPDATE stage_events SET stage = 'tested_ok' WHERE worker_id = :w "
            "AND scanned_at >= :start AND scanned_at < :end"
        ),
        {
            "w": person.id,
            "start": start_of_day_kyiv(today_kyiv() - timedelta(days=2)),
            "end": start_of_day_kyiv(today_kyiv() - timedelta(days=1)),
        },
    )
    await scans(db, card, person, "welded", 8, days_ago=1)

    data = await norm_balance.person_balance(
        db, person.id, today_kyiv() - timedelta(days=5), today_kyiv()
    )
    # The assembly and the testing day are no days of the balance; the weld is −20 %.
    assert [d["date"] for d in data["days"]] == [ago(1)]
    assert data["balance_percent"] == -20.0


async def test_the_board_column_and_the_phone_line_carry_the_window_figure(
    db, client, auth_cookie, make_worker
):
    director = await make_worker("super_admin", tg_chat_id="5520002")
    card, person = await a_week(db, make_worker)

    board = await client.get(
        f"{PEOPLE}/norm-balance", params={"date": ago(0)}, headers=auth_cookie(director)
    )
    assert board.status_code == 200, board.text
    mine = next(p for p in board.json()["data"]["people"] if p["worker_id"] == person.id)
    assert mine["balance_days"] == 0.1
    assert mine["since"] == ago(4)
    assert board.json()["data"]["start"] == ago(norm_balance.WINDOW_DAYS - 1)

    phone = await client.get(PRODUCTION, headers=auth_cookie(person))
    assert phone.status_code == 200, phone.text
    own = phone.json()["data"]["norm_balance"]
    assert own["balance_days"] == 0.1
    assert own["balance_units"] == 1
    assert own["unit_article"] == card.name
    assert own["since"] == ago(4)


async def test_the_phone_is_silent_without_a_norm(db, client, auth_cookie, make_worker):
    blank = await a_card(db, norm_weld=None)
    person = await make_worker("worker")
    await scans(db, blank, person, "welded", 3)

    phone = await client.get(PRODUCTION, headers=auth_cookie(person))
    assert phone.status_code == 200
    assert phone.json()["data"]["norm_balance"] is None


async def test_the_read_needs_the_production_right_and_a_card(db, client, auth_cookie, make_worker):
    director = await make_worker("super_admin", tg_chat_id="5520003")
    person = await make_worker("worker")
    refused = await client.get(f"{PEOPLE}/{person.id}/norm-balance", headers=auth_cookie(person))
    assert refused.status_code == 403
    gone = await client.get(f"{PEOPLE}/999999999/norm-balance", headers=auth_cookie(director))
    assert gone.status_code == 404
    too_long = await client.get(
        f"{PEOPLE}/{person.id}/norm-balance",
        params={"start": ago(92), "end": ago(0)},
        headers=auth_cookie(director),
    )
    assert too_long.status_code == 422
    assert "92 днів" in too_long.json()["detail"]


async def test_one_person_s_days_need_the_logs_right_and_the_board_does_not(
    db, client, auth_cookie, make_worker
):
    """A person's day-by-day balance is a named person's days (VIEW_ALL_LOGS, as
    `/people/{id}/productivity`); the board's one figure a person stays on
    VIEW_PRODUCTION, beside the board's other per-person totals."""
    code = "post_kya_production_only"
    db.add(
        Role(
            code=code,
            label_uk="Посада лише з виробництвом",
            rank=4,
            display_order=914,
            is_builtin=False,
            is_management=True,
            long_session=True,
            is_post_base=True,
        )
    )
    for right in (Permission.ACCESS_CONTROL_PANEL, Permission.VIEW_PRODUCTION):
        db.add(RolePermission(role_code=code, permission_code=right.value))
    await db.flush()
    await refresh_roles(db)
    viewer = await make_worker(code)
    _, person = await a_week(db, make_worker)

    refused = await client.get(f"{PEOPLE}/{person.id}/norm-balance", headers=auth_cookie(viewer))
    assert refused.status_code == 403, refused.text
    board = await client.get(
        f"{PEOPLE}/norm-balance", params={"date": ago(0)}, headers=auth_cookie(viewer)
    )
    assert board.status_code == 200, board.text
    charts = await client.get("/api/v1/production/charts", headers=auth_cookie(viewer))
    assert charts.status_code == 200, charts.text


async def test_a_hidden_person_is_not_on_the_board_but_reads_their_own_line(
    db, client, auth_cookie, make_worker
):
    director = await make_worker("super_admin", tg_chat_id="5520005")
    card, person = await a_week(db, make_worker)
    hidden = await make_worker("worker", full_name="Прихований Ігор", is_hidden=True)
    await scans(db, card, hidden, "welded", 3, days_ago=1)

    board = await client.get(
        f"{PEOPLE}/norm-balance", params={"date": ago(0)}, headers=auth_cookie(director)
    )
    assert board.status_code == 200, board.text
    people = {p["worker_id"]: p for p in board.json()["data"]["people"]}
    assert hidden.id not in people
    assert people[person.id]["balance_days"] == 0.1

    # Stealth hides a person from the lists, not from their own phone.
    phone = await client.get(PRODUCTION, headers=auth_cookie(hidden))
    assert phone.status_code == 200, phone.text
    assert phone.json()["data"]["norm_balance"]["balance_days"] == -0.7


def test_the_words_of_the_balance():
    minus = norm_balance.MINUS
    assert norm_balance.days_text(-0.4) == f"{minus}0,4 дня"
    assert norm_balance.days_text(1) == "+1,0 дня"
    assert norm_balance.days_text(0.04) == "0 днів"
    assert norm_balance.short_name("Шевченко Олена Петрівна") == "Шевченко О."
    assert norm_balance.short_name("Шевченко") == "Шевченко"
    assert norm_balance.balance_text({"balance_days": 0.0, "balance_units": 0}) == "0 днів"


def test_the_sheet_line_names_the_first_unpaid_day():
    line = norm_balance.sheet_line(
        {
            "balance_days": -0.4,
            "balance_units": -9,
            "unit_article": "PRO-6S3P",
            "since": "2026-10-14",
            "paid_days": 0,
        }
    )
    assert line == (
        f"Баланс норми за неоплачені дні з 14.10.2026: {norm_balance.MINUS}0,4 дня ≈ "
        f"{norm_balance.MINUS}9 шт PRO-6S3P"
    )
    assert (
        norm_balance.sheet_line({"balance_days": None, "paid_days": 2})
        == "Баланс норми: усі дні з нормою оплачено"
    )


# --- the evening export's line ------------------------------------------------


class _Handle:
    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *exc):
        return False


@pytest.fixture
def drive(db, monkeypatch):
    """The export against a Drive that records; returns the Telegram texts."""
    messages: list[str] = []

    def fake_upload(buffer, file_name, folder_id, max_retries=3):
        return DriveUpload(f"https://drive/{file_name}", "id-1")

    async def fake_notify(chat_ids, message, document=None):
        messages.append(message)

    monkeypatch.setattr(export_job, "AsyncSessionLocal", lambda: _Handle(db))
    monkeypatch.setattr(export_job, "upload_excel_to_drive", fake_upload)
    monkeypatch.setattr(export_job, "mark_file_superseded", lambda *a: True)
    monkeypatch.setattr(export_job, "notify_chats", fake_notify)
    monkeypatch.setattr(export_job, "GDRIVE_FOLDER_ID", "folder-reports")
    monkeypatch.setattr(export_job, "GDRIVE_WORKLOG_FOLDER_ID", None)
    return messages


async def test_the_evening_message_names_who_came_in_under_the_norm(
    db, make_worker, make_shift, drive
):
    foreman = await make_worker(role="sub_admin")
    card = await a_card(db, norm_weld=10)
    short = await make_worker("worker", full_name="Нижченорми Ольга Петрівна")
    full = await make_worker("worker", full_name="Повнанорма Ігор Петрович")
    hidden = await make_worker("worker", full_name="Схований Олег Іванович", is_hidden=True)
    await scans(db, card, short, "welded", 7, days_ago=1)
    await scans(db, card, full, "welded", 10, days_ago=1)
    await scans(db, card, hidden, "welded", 2, days_ago=1)
    target = today_kyiv() - timedelta(days=1)
    await make_shift(foreman, status="closed", date=target)

    await export_job.execute_export_for_date(target)

    assert len(drive) == 1
    assert "Нижче норми сьогодні: Нижченорми О. 70 %" in drive[0]
    assert "Повнанорма" not in drive[0]
    assert "Схований" not in drive[0]


async def test_the_evening_message_is_unchanged_when_nobody_is_below(
    db, make_worker, make_shift, drive
):
    foreman = await make_worker(role="sub_admin")
    card = await a_card(db, norm_weld=10)
    full = await make_worker("worker")
    await scans(db, card, full, "welded", 12, days_ago=2)
    target = today_kyiv() - timedelta(days=2)
    await make_shift(foreman, status="closed", date=target)

    await export_job.execute_export_for_date(target)

    assert len(drive) == 1
    assert "Нижче норми" not in drive[0]


# --- «КЯ-5b»: a day with a debit and no work --------------------------------


async def a_found_defect(db, card, welder, tester, welded_ago: int, found_ago: int) -> None:
    """A pack `welder` welded, failed at «ВТК» `found_ago` days back on «Зварювання»."""
    n = (await db.execute(text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
    unit = BatteryUnit(serial=mint_serial(n), battery_id=card.id, current_stage="defect")
    db.add(unit)
    await db.flush()
    for stage, person, days_ago, hour in (
        ("welded", welder, welded_ago, 9),
        ("tested_defect", tester, found_ago, 10),
    ):
        db.add(
            StageEvent(
                unit_id=unit.id,
                stage=stage,
                pass_no=1,
                worker_id=person.id,
                scanned_at=start_of_day_kyiv(today_kyiv() - timedelta(days=days_ago))
                + timedelta(hours=hour),
                source="station",
                defect_stage="Зварювання" if stage == "tested_defect" else None,
            )
        )
    await db.flush()


async def a_debit_only_day(db, make_worker):
    """Eight welds of a 40-a-shift card three days back; a ninth fails, found one day back."""
    card = await a_card(db, norm_weld=40)
    welder = await make_worker("worker", full_name="Дебет Олег Петрович")
    tester = await make_worker("worker")
    await scans(db, card, welder, "welded", 8, days_ago=3)
    await a_found_defect(db, card, welder, tester, welded_ago=3, found_ago=1)
    return card, welder


def window_of(days: int = 6):
    return today_kyiv() - timedelta(days=days), today_kyiv()


async def test_a_debit_on_a_day_without_scans_reaches_the_balance_without_the_base(
    db, client, auth_cookie, make_worker
):
    director = await make_worker("super_admin", tg_chat_id="5520011")
    card, welder = await a_debit_only_day(db, make_worker)

    data = await norm_balance.person_balance(db, welder.id, *window_of())

    # Nine welds of 40 on the work day = −77,5 %; the find day carries −1 of 40
    # = −2,5 %, and no −100 of its own.
    work, found = data["days"]
    assert (work["date"], work["debit_only"], work["delta_percent"]) == (ago(3), False, -77.5)
    assert found["date"] == ago(1)
    assert found["debit_only"] is True
    assert found["percent"] is None
    assert found["delta_percent"] == -2.5
    assert found["debit_units"] == -1
    assert data["balance_percent"] == -80.0
    assert data["unpaid_days"] == 1
    assert data["debit_days"] == 1
    assert norm_balance.sheet_line(data) == (
        f"Баланс норми за неоплачені дні з {today_kyiv() - timedelta(days=3):%d.%m.%Y}: "
        f"{norm_balance.MINUS}0,8 дня ≈ {norm_balance.MINUS}32 шт {card.name}"
    )

    phone = await client.get(PRODUCTION, headers=auth_cookie(welder))
    assert phone.status_code == 200, phone.text
    assert phone.json()["data"]["norm_balance"]["balance_percent"] == -80.0
    board = await client.get(
        f"{PEOPLE}/norm-balance", params={"date": ago(0)}, headers=auth_cookie(director)
    )
    mine = next(p for p in board.json()["data"]["people"] if p["worker_id"] == welder.id)
    assert mine["balance_percent"] == -80.0


# --- «КЯ-12»: «Скинути баланс з дати…» --------------------------------------

REASON = "Розмова з бригадиром"


async def reset(client, headers, worker_id: int, reset_from: str, reason: str = REASON):
    return await client.post(
        f"/api/v1/production/people/{worker_id}/norm-balance/reset",
        json={"reset_from": reset_from, "reason": reason},
        headers=headers,
    )


async def test_a_reset_cuts_the_days_before_it_and_keeps_them_listed(
    db, client, auth_cookie, make_worker
):
    director = await make_worker("super_admin", tg_chat_id="5520012", full_name="Іваненко Олег")
    _, person = await a_week(db, make_worker)

    answer = await reset(client, auth_cookie(director), person.id, ago(3))

    assert answer.status_code == 200, answer.text
    data = answer.json()["data"]
    # −20 % four days back is before the reset; +30 % three back counts; the
    # paid day stays paid.
    assert data["balance_percent"] == 30.0
    assert data["since"] == ago(3)
    assert data["reset_from"] == ago(3)
    assert data["reset_by"] == director.full_name
    assert data["reset_note"] == f"скинуто {today_kyiv():%d.%m.%Y}, Іваненко О.: {REASON}"
    assert [(d["date"], d["before_reset"], d["paid"]) for d in data["days"]] == [
        (ago(4), True, False),
        (ago(3), False, False),
        (ago(2), False, True),
    ]
    line = norm_balance.sheet_line(data)
    assert line is not None
    assert line.startswith(
        f"Баланс норми за неоплачені дні з {today_kyiv() - timedelta(days=3):%d.%m.%Y} "
        f"(скинуто {today_kyiv():%d.%m.%Y}): +0,3 дня"
    )
    journal = (
        await db.execute(
            text(
                "SELECT description FROM admin_action_logs WHERE action_type = 'Баланс норми' "
                "ORDER BY id DESC LIMIT 1"
            )
        )
    ).scalar_one()
    assert journal == (
        f"Скинуто баланс норми: {person.full_name}, з "
        f"{today_kyiv() - timedelta(days=3):%d.%m.%Y}, причина: {REASON}"
    )

    # The board and the phone read the same figure.
    board = await client.get(
        f"{PEOPLE}/norm-balance", params={"date": ago(0)}, headers=auth_cookie(director)
    )
    mine = next(p for p in board.json()["data"]["people"] if p["worker_id"] == person.id)
    assert (mine["balance_percent"], mine["since"]) == (30.0, ago(3))
    phone = await client.get(PRODUCTION, headers=auth_cookie(person))
    assert phone.json()["data"]["norm_balance"]["balance_percent"] == 30.0


async def test_a_reset_from_tomorrow_starts_the_figure_at_zero(
    db, client, auth_cookie, make_worker
):
    director = await make_worker("super_admin", tg_chat_id="5520013")
    _, person = await a_week(db, make_worker)
    tomorrow = today_kyiv() + timedelta(days=1)

    answer = await reset(client, auth_cookie(director), person.id, tomorrow.isoformat())

    assert answer.status_code == 200, answer.text
    # Read on tomorrow's window the reset is in force and nothing counts yet.
    ahead = await norm_balance.window_balances(db, tomorrow, [person.id])
    assert ahead[person.id]["balance_percent"] == 0.0
    assert ahead[person.id]["since"] == tomorrow.isoformat()
    # Today's window does not reach it yet.
    now = await norm_balance.window_balances(db, today_kyiv(), [person.id])
    assert now[person.id]["balance_percent"] == 10.0


async def test_the_latest_reset_decides_and_an_earlier_date_widens_again(
    db, client, auth_cookie, make_worker
):
    director = await make_worker("super_admin", tg_chat_id="5520014")
    _, person = await a_week(db, make_worker)

    await reset(client, auth_cookie(director), person.id, ago(1))
    answer = await reset(client, auth_cookie(director), person.id, ago(4), "Помилкова дата")

    data = answer.json()["data"]
    assert data["reset_from"] == ago(4)
    assert data["balance_percent"] == 10.0
    rows = (
        await db.execute(
            text("SELECT count(*) FROM norm_balance_resets WHERE worker_id = :id"),
            {"id": person.id},
        )
    ).scalar_one()
    assert rows == 2  # nothing is deleted


async def test_a_debit_only_day_before_a_reset_is_out(db, make_worker):
    _, welder = await a_debit_only_day(db, make_worker)
    db.add(
        NormBalanceReset(
            worker_id=welder.id,
            reset_from=today_kyiv(),
            reason=REASON,
            by_name="Тест",
            at=start_of_day_kyiv(today_kyiv()),
        )
    )
    await db.flush()

    data = await norm_balance.person_balance(db, welder.id, *window_of())

    assert [d["before_reset"] for d in data["days"]] == [True, True]
    assert data["balance_percent"] == 0.0


async def test_a_senior_resets_own_people_only_and_never_himself(
    db, client, auth_cookie, make_worker
):
    # The rules' right granted to him personally (the «БХ-2a» review): the
    # reach rule is what this test reads, not the door. With the payroll it
    # needs since «БХ-2c» (`HARD_REQUIRES`), or the rules would not act.
    senior = await make_worker(
        "senior",
        specialization="senior_welder",
        granted_permissions=["export_salary", "manage_pay_rates"],
    )
    welder = await make_worker(specialization="welder")
    solderer = await make_worker(specialization="solderer", full_name="Паяльщик Іван")

    own = await reset(client, auth_cookie(senior), welder.id, ago(0))
    other = await reset(client, auth_cookie(senior), solderer.id, ago(0))
    himself = await reset(client, auth_cookie(senior), senior.id, ago(0))
    worker = await reset(client, auth_cookie(welder), solderer.id, ago(0))

    assert own.status_code == 200, own.text
    assert other.status_code == 403
    assert other.json()["detail"] == (
        "Паяльщик Іван - не ваша дільниця; баланс скидає бригадир або керівник зміни."
    )
    assert himself.status_code == 403
    assert himself.json()["detail"] == norm_balance.RESET_SELF
    assert worker.status_code == 403


async def test_a_reset_asks_for_the_rules_right_beside_the_correction(
    db, client, auth_cookie, make_worker
):
    """The «БХ-2a» review: a reset raises the premium (`premium._starts` counts
    from `max(start, reset_from)`), so it changes pay by rule. «Бригадир» holds
    `correct_production` and not `manage_pay_rates`: refused, naming the
    missing right, nothing written. The same post with the rules' right granted
    personally (with the payroll it needs since «БХ-2c») resets the same
    person."""
    foreman = await make_worker("sub_admin")
    holder = await make_worker(
        "sub_admin", granted_permissions=["export_salary", "manage_pay_rates"]
    )
    welder = await make_worker(specialization="welder")
    assert Permission.CORRECT_PRODUCTION in permissions_for(foreman)
    assert Permission.MANAGE_PAY_RATES not in permissions_for(foreman)
    assert {Permission.CORRECT_PRODUCTION, Permission.MANAGE_PAY_RATES} <= set(
        permissions_for(holder)
    )
    welder_id = welder.id

    refused = await reset(client, auth_cookie(foreman), welder_id, ago(0))
    rows = (
        await db.execute(
            text("SELECT count(*) FROM norm_balance_resets WHERE worker_id = :id"),
            {"id": welder_id},
        )
    ).scalar_one()
    allowed = await reset(client, auth_cookie(holder), welder_id, ago(0))

    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == "Відмова в доступі. Потрібне право: manage_pay_rates"
    assert rows == 0
    assert allowed.status_code == 200, allowed.text


async def test_a_hidden_person_is_answered_as_missing_and_nothing_is_written(
    db, client, auth_cookie, make_worker
):
    director = await make_worker("super_admin", tg_chat_id="5520016")
    hidden = await make_worker("worker", full_name="Схований Петро")
    hidden.is_hidden = True
    await db.flush()
    journal_before = (
        await db.execute(
            text("SELECT count(*) FROM admin_action_logs WHERE action_type = 'Баланс норми'")
        )
    ).scalar_one()

    stealth = await reset(client, auth_cookie(director), hidden.id, ago(0))
    missing = await reset(client, auth_cookie(director), 99_999_999, ago(0))

    assert stealth.status_code == 404, stealth.text
    assert stealth.json()["detail"] == norm_balance.RESET_PERSON_NOT_FOUND
    assert missing.status_code == 404
    assert missing.json()["detail"] == norm_balance.RESET_PERSON_NOT_FOUND
    rows = (
        await db.execute(
            text("SELECT count(*) FROM norm_balance_resets WHERE worker_id = :id"),
            {"id": hidden.id},
        )
    ).scalar_one()
    assert rows == 0
    journal_after = (
        await db.execute(
            text("SELECT count(*) FROM admin_action_logs WHERE action_type = 'Баланс норми'")
        )
    ).scalar_one()
    assert journal_after == journal_before


async def test_a_short_reason_and_a_far_date_are_refused_in_words(
    db, client, auth_cookie, make_worker
):
    director = await make_worker("super_admin", tg_chat_id="5520015")
    person = await make_worker("worker")
    far_day = (today_kyiv() + timedelta(days=2)).isoformat()

    short = await reset(client, auth_cookie(director), person.id, ago(0), "ok")
    far = await reset(client, auth_cookie(director), person.id, far_day)

    assert short.status_code == 422
    assert short.json()["detail"] == norm_balance.RESET_REASON_SHORT
    assert far.status_code == 422
    assert far.json()["detail"] == norm_balance.RESET_TOO_LATE


@pytest.mark.parametrize(
    ("days_ahead", "reason"), [(0, " ab "), (3, "Розмова з бригадиром")], ids=["reason", "date"]
)
async def test_the_schema_refuses_a_short_reason_and_a_far_date(
    db, make_worker, days_ahead, reason
):
    person = await make_worker("worker")
    with pytest.raises(IntegrityError):
        async with db.begin_nested():
            db.add(
                NormBalanceReset(
                    worker_id=person.id,
                    reset_from=today_kyiv() + timedelta(days=days_ahead),
                    reason=reason,
                    by_name="Тест",
                )
            )
            await db.flush()
