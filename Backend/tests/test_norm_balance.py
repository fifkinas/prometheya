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

from core.permissions import Permission
from core.role_registry import refresh_roles
from core.serials import mint_serial
from core.timeutils import start_of_day_kyiv, today_kyiv
from database.models import (
    BatteryConfig,
    BatteryUnit,
    PaidDay,
    Payout,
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
    day = today_kyiv() - timedelta(days=days_ago)
    stamp = start_of_day_kyiv(today_kyiv()) if voided else None
    payout = Payout(
        worker_id=person.id,
        worker_name=person.full_name,
        total_amount=Decimal("100"),
        voided_at=stamp,
    )
    db.add(payout)
    await db.flush()
    db.add(
        PaidDay(
            payout_id=payout.id,
            worker_id=person.id,
            work_date=day,
            hours=Decimal("8"),
            amount=Decimal("100"),
            voided_at=stamp,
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

    async def fake_print(buffer, file_name):
        return None

    monkeypatch.setattr(export_job, "AsyncSessionLocal", lambda: _Handle(db))
    monkeypatch.setattr(export_job, "upload_excel_to_drive", fake_upload)
    monkeypatch.setattr(export_job, "mark_file_superseded", lambda *a: True)
    monkeypatch.setattr(export_job, "notify_chats", fake_notify)
    monkeypatch.setattr(export_job, "_send_print_copy", fake_print)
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
