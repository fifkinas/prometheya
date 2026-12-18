"""The plant's breaks as a dictionary of dated rows («ХК-7», design §5).

The seed (six breaks, 70 minutes, all deducted); add and retire through the
routes with their journal lines; every refusal in Ukrainian; a change never
reaching a day already lived; the CHECKs with their sentences; the days label.
"""

from datetime import timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from core.timeutils import today_kyiv
from database.models import AdminActionLog, WorkBreak
from main import CONSTRAINT_MESSAGES
from services import work_breaks

URL = "/api/v1/director/work-breaks"

pytestmark = [pytest.mark.db]


async def _journal(db) -> list[str]:
    return list(
        (
            await db.execute(
                select(AdminActionLog.description)
                .where(AdminActionLog.action_type == work_breaks.JOURNAL_ACTION)
                .order_by(AdminActionLog.id)
            )
        ).scalars()
    )


async def test_the_seed_is_the_six_announced_breaks(db):
    listing = await work_breaks.list_breaks(db)
    seeded = [b for b in listing["breaks"] if b["valid_from"] == "2026-08-29"]
    assert [(b["starts"], b["ends"], b["name"]) for b in seeded] == [
        ("10:20", "10:25", "Перерва"),
        ("11:20", "11:25", "Перерва"),
        ("12:30", "13:15", "Обід"),
        ("14:20", "14:25", "Перерва"),
        ("15:20", "15:25", "Перерва"),
        ("16:20", "16:25", "Перерва"),
    ]
    assert all(b["deducted"] and b["days_label"] == "щодня" for b in seeded)
    assert listing["total_minutes"] == 70
    assert listing["deducted_minutes"] == 70


async def test_add_and_retire_through_the_routes(client, db, make_worker, auth_cookie):
    director = await make_worker(role="super_admin")
    headers = auth_cookie(director)
    added = await client.post(
        URL,
        json={"name": "Чай", "starts": "09:00", "ends": "09:10", "days_mask": 63},
        headers=headers,
    )
    assert added.status_code == 200
    row = next(b for b in added.json()["data"]["breaks"] if b["name"] == "Чай")
    assert row["days_label"] == "пн-сб"
    assert row["valid_from"] == today_kyiv().isoformat()
    assert "Перерву 09:00-09:10 «Чай» додано (пн-сб)" in await _journal(db)

    retired = await client.post(f"{URL}/{row['id']}/retire", json={}, headers=headers)
    assert retired.status_code == 200
    after = next(b for b in retired.json()["data"]["breaks"] if b["id"] == row["id"])
    assert after["retired_on"] == today_kyiv().isoformat()
    assert after["current"] is False
    day_words = today_kyiv().strftime("%d.%m.%Y")
    assert f"Перерву 09:00-09:10 «Чай» знято з {day_words}" in await _journal(db)

    twice = await client.post(f"{URL}/{row['id']}/retire", json={}, headers=headers)
    assert twice.status_code == 422
    assert "вже знято" in twice.json()["detail"]


@pytest.mark.parametrize(
    ("body", "words"),
    [
        ({"name": "", "starts": "09:00", "ends": "09:10"}, "назву"),
        ({"name": "X", "starts": "09:10", "ends": "09:00"}, "пізніше за початок"),
        ({"name": "X", "starts": "09:00", "ends": "09:10", "days_mask": 0}, "день тижня"),
        (
            {
                "name": "X",
                "starts": "09:00",
                "ends": "09:10",
                "valid_from": (today_kyiv() - timedelta(days=1)).isoformat(),
            },
            "минулі дні не переписуються",
        ),
    ],
)
async def test_every_refusal_is_ukrainian(client, make_worker, auth_cookie, body, words):
    director = await make_worker(role="super_admin")
    response = await client.post(URL, json=body, headers=auth_cookie(director))
    assert response.status_code == 422
    assert words in response.json()["detail"]


async def test_a_retirement_in_the_past_is_refused(db):
    row = (await db.execute(select(WorkBreak).limit(1))).scalar_one()
    with pytest.raises(Exception) as refusal:
        await work_breaks.retire_break(db, row.id, today_kyiv() - timedelta(days=1), "Т")
    assert "минулі дні" in str(refusal.value.detail)  # type: ignore[attr-defined]


async def test_the_list_is_for_the_panel_and_the_write_for_manage_system(
    client, make_worker, auth_cookie
):
    worker = await make_worker()
    assert (await client.get(URL, headers=auth_cookie(worker))).status_code == 403
    refused = await client.post(
        URL, json={"name": "X", "starts": "09:00", "ends": "09:10"}, headers=auth_cookie(worker)
    )
    assert refused.status_code == 403
    director = await make_worker(role="super_admin")
    assert (await client.get(URL, headers=auth_cookie(director))).status_code == 200


@pytest.mark.parametrize(
    ("sql", "name"),
    [
        (
            "INSERT INTO work_breaks (name, starts, ends, valid_from) "
            "VALUES ('x', '10:00', '09:00', current_date)",
            "ck_work_breaks_span",
        ),
        (
            "INSERT INTO work_breaks (name, starts, ends, days_mask, valid_from) "
            "VALUES ('x', '09:00', '10:00', 0, current_date)",
            "ck_work_breaks_days",
        ),
        (
            "INSERT INTO work_breaks (name, starts, ends, valid_from, retired_on) "
            "VALUES ('x', '09:00', '10:00', current_date, current_date - 1)",
            "ck_work_breaks_retired",
        ),
    ],
)
async def test_the_checks_refuse_with_their_sentence(db, sql, name):
    nested = await db.begin_nested()
    with pytest.raises(IntegrityError) as refusal:
        await db.execute(text(sql))
    await nested.rollback()
    assert name in str(refusal.value)
    assert CONSTRAINT_MESSAGES[name]


@pytest.mark.parametrize(
    ("mask", "label"),
    [(127, "щодня"), (63, "пн-сб"), (31, "пн-пт"), (1 | 4 | 16, "пн, ср, пт"), (64, "нд")],
)
def test_the_days_label(mask, label):
    assert work_breaks.days_label(mask) == label


async def test_a_break_retired_today_leaves_yesterdays_day_alone(
    client, db, make_worker, auth_cookie
):
    # The «ХК-7» review: retiring the lunch from today must not rewrite the
    # day already lived, which was computed with the lunch taken.
    from datetime import datetime, time

    from core.timeutils import KYIV_TZ
    from database.models import DoorEvent, PresenceDay
    from services import presence

    director = await make_worker(role="super_admin")
    worker = await make_worker()
    yesterday = today_kyiv() - timedelta(days=1)
    for hour in (8, 17):
        db.add(
            DoorEvent(
                source="manual",
                external_id=f"y-{worker.id}-{hour}",
                occurred_at=datetime.combine(yesterday, time(hour), tzinfo=KYIV_TZ),
                worker_id=worker.id,
            )
        )
    await db.flush()
    await presence.recompute_days(db, [(worker.id, yesterday)])

    async def stored() -> tuple[int | None, int | None]:
        row = (
            await db.execute(
                select(PresenceDay)
                .where(PresenceDay.worker_id == worker.id, PresenceDay.day == yesterday)
                .execution_options(populate_existing=True)
            )
        ).scalar_one()
        return row.break_minutes, row.net_minutes

    before = await stored()
    assert before == (70, 9 * 60 - 70)
    lunch = (
        await db.execute(select(WorkBreak).where(WorkBreak.starts == time(12, 30)))
    ).scalar_one()
    retired = await client.post(f"{URL}/{lunch.id}/retire", json={}, headers=auth_cookie(director))
    assert retired.status_code == 200
    assert await stored() == before
