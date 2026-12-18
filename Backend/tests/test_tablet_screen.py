"""The tablets' screens follow one plan kept on the site («Т-13a», P-143, P-143a).

What these tests hold the code to: `target` as a table of moments (the
boundary minute, a weekend, an override across midnight, both clock changes of
2027) -- the same table the shell's `ScreenClock` is tested on; the block's
routes behind `MANAGE_DEVICES`, refused under view-as and journaled; a result
line that never claims a tablet the site cannot light; the beat that carries
the plan and keeps the proof of a dark beat; the station view's mark; and the
watch that does not call a tablet silent while it was told to be dark.
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text

from core.redis_client import redis_client
from core.security import VIEW_AS_WRITE_REFUSAL, create_kiosk_token
from core.timeutils import KYIV_TZ
from database.models import AdminActionLog, StationTablet, Workplace
from main import CONSTRAINT_MESSAGES
from services import station_tablets as tablets
from services import station_watch, tablet_screen
from services.tablet_screen import ScreenSettings, by_schedule, next_on, target, wire

pytestmark = pytest.mark.db

SCREENS = "/api/v1/admin/devices/tablets/screens"
KIOSK_PASSWORD = "планшет-тест"
DEVICE = "c0ffee00c0ffee00"
FULLY = "Fully 1.61"
SHELL = "Прометея 1.0.0"

PLAN = ScreenSettings()  # 07:00-19:00, Monday to Saturday
EVERY_DAY = ScreenSettings(weekdays=127)


def kyiv(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=KYIV_TZ)


# Monday 16.11.2026.
MONDAY = (2026, 11, 16)


def monday(hour: int, minute: int = 0) -> datetime:
    return kyiv(*MONDAY, hour, minute)


# --------------------------------------------------------------------------
# The rule, as a table of moments
# --------------------------------------------------------------------------

MOMENTS = [
    # (what, settings, now, want, until)
    ("a minute before the morning", PLAN, monday(6, 59), "off", monday(7)),
    ("the morning boundary minute", PLAN, monday(7), "on", monday(19)),
    ("a minute before the evening", PLAN, monday(18, 59), "on", monday(19)),
    ("the evening boundary minute", PLAN, monday(19), "off", kyiv(2026, 11, 17, 7)),
    ("Saturday evening to Monday", PLAN, kyiv(2026, 11, 21, 19), "off", kyiv(2026, 11, 23, 7)),
    ("a Sunday noon", PLAN, kyiv(2026, 11, 22, 12), "off", kyiv(2026, 11, 23, 7)),
    ("the schedule switched off", ScreenSettings(by_schedule=False), monday(3), "on", None),
    ("no working day chosen", ScreenSettings(weekdays=0), monday(10), "off", None),
    (
        "a manual off with no end",
        ScreenSettings(by_schedule=False, override="off"),
        monday(10),
        "off",
        None,
    ),
    (
        "a manual on that crosses midnight, before it",
        ScreenSettings(override="on", override_until=kyiv(2026, 11, 17, 1)),
        monday(23, 30),
        "on",
        kyiv(2026, 11, 17, 1),
    ),
    (
        "a manual on that crosses midnight, at its end",
        ScreenSettings(override="on", override_until=kyiv(2026, 11, 17, 1)),
        kyiv(2026, 11, 17, 1),
        "off",
        kyiv(2026, 11, 17, 7),
    ),
    (
        "a manual off that ends inside the dark hours gives way to the plan",
        ScreenSettings(override="off", override_until=monday(20)),
        monday(20, 1),
        "off",
        kyiv(2026, 11, 17, 7),
    ),
]


@pytest.mark.parametrize(("what", "settings", "now", "want", "until"), MOMENTS)
def test_the_target_at_each_moment(what, settings, now, want, until):
    assert target(settings, now) == (want, until), what


def test_the_spring_clock_change_of_2027_moves_utc_not_the_wall():
    # Saturday 27.03.2027 19:00 EET -> Monday 29.03.2027 07:00 EEST: 35 hours.
    now = kyiv(2027, 3, 27, 19)
    want, until = target(PLAN, now)
    assert want == "off"
    assert until == kyiv(2027, 3, 29, 7)
    assert until.astimezone(UTC) == datetime(2027, 3, 29, 4, 0, tzinfo=UTC)
    # Same-zone subtraction in Python is wall-clock; the hours lived are in UTC.
    assert until.astimezone(UTC) - now.astimezone(UTC) == timedelta(hours=35)
    # Every day: the clock-change Sunday itself lights at 07:00 by the wall.
    sunday = kyiv(2027, 3, 28, 6)
    assert target(EVERY_DAY, sunday) == ("off", kyiv(2027, 3, 28, 7))
    assert target(EVERY_DAY, now)[1].astimezone(UTC) - now.astimezone(UTC) == timedelta(hours=11)


def test_the_autumn_clock_change_of_2027_moves_utc_not_the_wall():
    # Saturday 30.10.2027 19:00 EEST -> Monday 01.11.2027 07:00 EET: 37 hours.
    now = kyiv(2027, 10, 30, 19)
    want, until = target(PLAN, now)
    assert want == "off"
    assert until == kyiv(2027, 11, 1, 7)
    assert until.astimezone(UTC) == datetime(2027, 11, 1, 5, 0, tzinfo=UTC)
    # Same-zone subtraction in Python is wall-clock; the hours lived are in UTC.
    assert until.astimezone(UTC) - now.astimezone(UTC) == timedelta(hours=37)
    sunday = kyiv(2027, 10, 31, 6)
    assert target(EVERY_DAY, sunday) == ("off", kyiv(2027, 10, 31, 7))
    assert target(EVERY_DAY, now)[1].astimezone(UTC) - now.astimezone(UTC) == timedelta(hours=13)


def test_a_utc_moment_is_read_in_kyiv():
    # 04:30 UTC on a winter Monday is 06:30 in Kyiv: still dark.
    assert target(PLAN, datetime(2026, 11, 16, 4, 30, tzinfo=UTC)) == ("off", monday(7))
    assert target(PLAN, datetime(2026, 11, 16, 5, 0, tzinfo=UTC)) == ("on", monday(19))


def test_the_next_morning():
    assert next_on(PLAN, monday(6)) == monday(7)
    assert next_on(PLAN, monday(7)) == kyiv(2026, 11, 17, 7)
    assert next_on(PLAN, kyiv(2026, 11, 21, 20)) == kyiv(2026, 11, 23, 7)
    assert next_on(ScreenSettings(by_schedule=False), monday(10)) is None
    assert next_on(ScreenSettings(weekdays=0), monday(10)) is None


def test_the_wire_is_what_the_shell_decodes():
    screen = wire(PLAN, monday(10))
    assert screen == {
        "want": "on",
        "until": "2026-11-16T19:00:00+02:00",
        "by_schedule": True,
        "on_at": "07:00",
        "off_at": "19:00",
        "weekdays": 63,
        "server_now": "2026-11-16T10:00:00+02:00",
        "manual": None,
    }
    held = wire(ScreenSettings(override="off", override_until=kyiv(2026, 11, 17, 7)), monday(10))
    assert (held["want"], held["manual"]) == ("off", "off")


def test_the_words():
    assert tablet_screen.days_words(63) == "пн-сб"
    assert tablet_screen.days_words(0b0010101) == "пн, ср, пт"
    assert tablet_screen.days_words(0b0000011) == "пн, вт"
    assert tablet_screen.days_words(127) == "щодня"
    assert tablet_screen.days_words(0) == "жодного дня"
    assert tablet_screen.state_line(PLAN, monday(10)) == "Увімкнені до 19:00"
    assert tablet_screen.state_line(PLAN, kyiv(2026, 11, 21, 20)) == "Вимкнені до пн 07:00"
    manual = ScreenSettings(override="on", override_until=monday(21, 10))
    assert (
        tablet_screen.state_line(manual, monday(19, 30))
        == "Увімкнені вручну до 21:10, далі за розкладом"
    )
    assert (
        tablet_screen.state_line(ScreenSettings(by_schedule=False), monday(10))
        == "Увімкнені весь час - розклад вимкнено"
    )


def test_the_schedule_alone_ignores_the_override():
    held = ScreenSettings(override="off", override_until=kyiv(2026, 11, 17, 7))
    assert by_schedule(held, monday(10)) == ("on", monday(19))


def test_every_constraint_of_the_two_rows_has_its_sentence():
    for name in (
        "ck_tablet_screen_settings_singleton",
        "ck_tablet_screen_settings_hours",
        "ck_tablet_screen_settings_override",
        "ck_tablet_screen_settings_until",
        "ck_tablet_screen_settings_weekdays",
        "fk_tablet_screen_settings_updated_by",
        "ck_tablet_shell_settings_singleton",
        "ck_tablet_shell_settings_pin_whole",
        "ck_tablet_shell_settings_pin_rounds",
        "fk_tablet_shell_settings_pin_set_by",
    ):
        assert name in CONSTRAINT_MESSAGES


# --------------------------------------------------------------------------
# The routes, the beat, the watch
# --------------------------------------------------------------------------


def station() -> dict:
    return {"Cookie": f"kiosk_token={create_kiosk_token()}"}


@pytest.fixture(autouse=True)
def kiosk_password(monkeypatch):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)


@pytest.fixture(autouse=True)
async def nothing_is_carried_between_tests():
    tablets.reset()
    for pattern in ("rl:tablet_*", "rl:printer_admin*", "rl:devices_read*"):
        async for key in redis_client.scan_iter(pattern):
            await redis_client.delete(key)
    yield
    tablets.reset()


@pytest.fixture
def clock(monkeypatch):
    """The block's clock and the beat's, set by the test: Monday 10:00 unless moved."""
    moment = {"now": monday(10)}
    monkeypatch.setattr(tablet_screen, "now_kyiv", lambda: moment["now"])
    monkeypatch.setattr(tablets, "_now", lambda: moment["now"])
    return moment


async def a_table(db, code: str = "sc_1", label: str = "Збирання 1") -> Workplace:
    table = Workplace(code=code, station_kind="assembly", label_uk=label)
    db.add(table)
    await db.flush()
    return table


async def beat(client, code: str = "sc_1", **fields):
    body = {"device_id": DEVICE, "model": "SM-X230", "app": FULLY, "battery": 80, **fields}
    return await client.post(
        f"/api/v1/production/station/{code}/tablet", json=body, headers=station()
    )


async def the_row(db) -> StationTablet:
    db.expire_all()
    return (
        await db.execute(select(StationTablet).where(StationTablet.device_id == DEVICE))
    ).scalar_one()


async def journal(db) -> list[str]:
    return list(
        (
            await db.execute(
                select(AdminActionLog.description)
                .where(AdminActionLog.action_type == "Пристрої")
                .order_by(AdminActionLog.id)
            )
        ).scalars()
    )


@pytest.mark.asyncio
async def test_the_block_is_the_device_keepers(db, client, make_worker, auth_cookie, clock):
    foreman = auth_cookie(await make_worker(role="sub_admin", tg_chat_id="3430001"))
    keeper = auth_cookie(await make_worker(role="programmer", tg_chat_id="3430002"))
    assert (await client.get(SCREENS, headers=foreman)).status_code == 403
    plan = {"by_schedule": True, "on_at": "08:00", "off_at": "18:00", "weekdays": 31}
    assert (await client.put(SCREENS, json=plan, headers=foreman)).status_code == 403
    pressed = await client.post(f"{SCREENS}/override", json={"action": "off"}, headers=foreman)
    assert pressed.status_code == 403

    read = await client.get(SCREENS, headers=keeper)
    assert read.status_code == 200
    data = read.json()["data"]
    assert (data["on_at"], data["off_at"], data["weekdays"], data["by_schedule"]) == (
        "07:00",
        "19:00",
        63,
        True,
    )
    assert data["line"] == "Увімкнені до 19:00"
    assert data["working_now"] is True


@pytest.mark.asyncio
async def test_a_plan_is_saved_journaled_and_refused_in_ukrainian(
    db, client, make_worker, auth_cookie, clock
):
    keeper = auth_cookie(await make_worker(role="programmer", tg_chat_id="3430003"))
    plan = {"by_schedule": True, "on_at": "08:00", "off_at": "18:00", "weekdays": 31}
    saved = await client.put(SCREENS, json=plan, headers=keeper)
    assert saved.status_code == 200, saved.text
    assert saved.json()["data"]["line"] == "Увімкнені до 18:00"
    assert await journal(db) == ["Змінив розклад екранів планшетів: 08:00-18:00, пн-пт"]
    again = await client.put(SCREENS, json=plan, headers=keeper)
    assert again.status_code == 200
    assert len(await journal(db)) == 1, "an unchanged plan writes no line"

    backwards = await client.put(SCREENS, json={**plan, "on_at": "19:00"}, headers=keeper)
    assert backwards.status_code == 422
    assert backwards.json()["detail"] == tablet_screen.BAD_HOURS
    garbled = await client.put(SCREENS, json={**plan, "off_at": "7 вечора"}, headers=keeper)
    assert garbled.json()["detail"] == tablet_screen.BAD_TIME
    days = await client.put(SCREENS, json={**plan, "weekdays": 128}, headers=keeper)
    assert days.json()["detail"] == tablet_screen.BAD_WEEKDAYS


@pytest.mark.asyncio
async def test_the_schema_holds_the_hours_and_the_override(db):
    await db.execute(
        text("INSERT INTO tablet_screen_settings (id) VALUES (1) ON CONFLICT DO NOTHING")
    )
    for statement, name in (
        ("UPDATE tablet_screen_settings SET on_at = '20:00'", "ck_tablet_screen_settings_hours"),
        (
            "UPDATE tablet_screen_settings SET override = 'yes'",
            "ck_tablet_screen_settings_override",
        ),
        (
            "UPDATE tablet_screen_settings SET override = NULL, override_until = now()",
            "ck_tablet_screen_settings_until",
        ),
        ("UPDATE tablet_screen_settings SET weekdays = 200", "ck_tablet_screen_settings_weekdays"),
        (
            "INSERT INTO tablet_screen_settings (id) VALUES (2)",
            "ck_tablet_screen_settings_singleton",
        ),
    ):
        savepoint = await db.begin_nested()
        with pytest.raises(Exception) as refused:
            await db.execute(text(statement))
        await savepoint.rollback()
        assert name in str(refused.value)


@pytest.mark.asyncio
async def test_off_holds_until_the_morning_and_on_inside_the_hours_cancels_it(
    db, client, make_worker, auth_cookie, clock
):
    keeper = auth_cookie(await make_worker(role="programmer", tg_chat_id="3430004"))
    await a_table(db)
    await beat(client)

    off = await client.post(f"{SCREENS}/override", json={"action": "off"}, headers=keeper)
    assert off.status_code == 200, off.text
    data = off.json()["data"]
    assert data["line"] == "Вимкнені вручну до вт 07:00, далі за розкладом"
    assert data["result"] == "Екрани гаснуть на 1 з 1 столів до вт 07:00."
    assert (await journal(db))[-1] == "Вимкнув екрани всіх планшетів до вт 07:00"
    assert (await beat(client)).json()["data"]["screen"]["want"] == "off"

    on = await client.post(f"{SCREENS}/override", json={"action": "on"}, headers=keeper)
    assert on.json()["data"]["line"] == "Увімкнені до 19:00"
    assert (await journal(db))[
        -1
    ] == "Скасував ручне вимкнення екранів планшетів - далі за розкладом"
    assert (await beat(client)).json()["data"]["screen"]["want"] == "on"


@pytest.mark.asyncio
async def test_on_outside_the_hours_lives_two_hours_and_names_who_it_reached(
    db, client, make_worker, auth_cookie, clock
):
    keeper = auth_cookie(await make_worker(role="programmer", tg_chat_id="3430005"))
    await a_table(db)
    clock["now"] = monday(20)
    # On the line at 20:00: only a tablet that hears the press is counted.
    await beat(client)

    on = await client.post(f"{SCREENS}/override", json={"action": "on"}, headers=keeper)
    data = on.json()["data"]
    assert data["line"] == "Увімкнені вручну до 22:00, далі за розкладом"
    # A Fully tablet that has not beaten in the dark cannot be lit from here (P-143a).
    assert data["result"] == (
        "Увімкнено 0 з 1. Решта 1 увімкнуться самі за годинником планшета. "
        "До 22:00, далі за розкладом."
    )
    assert (await journal(db))[-1] == "Увімкнув екрани всіх планшетів до 22:00"

    # One dark beat proves nothing; the page's own count of three does (P-143a).
    await beat(client, screen_on=False)
    still = await client.post(f"{SCREENS}/override", json={"action": "on"}, headers=keeper)
    assert still.json()["data"]["result"].startswith("Увімкнено 0 з 1.")
    await beat(client, screen_on=False, dark_proven=True)
    proven = await client.post(f"{SCREENS}/override", json={"action": "on"}, headers=keeper)
    assert proven.json()["data"]["result"].startswith("Увімкнено 1 з 1.")


def test_the_rest_that_light_by_their_own_clock_leaves_out_the_silent_ones():
    state = {
        "reach": {"seated": 4, "online": 3, "can_light": 1, "can_darken": 3},
        "override": None,
        "until": None,
    }
    line = tablet_screen.result_line("on", state, monday(10))
    assert line == "Увімкнено 1 з 4. Решта 2 увімкнуться самі за годинником планшета."
    everyone = {**state, "reach": {**state["reach"], "can_light": 3}}
    assert tablet_screen.result_line("on", everyone, monday(10)) == "Увімкнено 3 з 4."


@pytest.mark.asyncio
async def test_the_beat_carries_the_plan_and_keeps_the_dark_beat(db, client):
    await a_table(db)
    answer = (await beat(client, app=SHELL, screen_on=True)).json()["data"]
    screen = answer["screen"]
    assert set(screen) == {
        "want",
        "until",
        "by_schedule",
        "on_at",
        "off_at",
        "weekdays",
        "server_now",
        "manual",
    }
    row = await the_row(db)
    assert (row.screen_on, row.dark_beat_at) == (True, None)

    await beat(client, screen_on=False)
    assert (await the_row(db)).dark_beat_at is None, "one dark beat proves nothing"
    await beat(client, screen_on=False, dark_proven=False)
    assert (await the_row(db)).dark_beat_at is None
    await beat(client, screen_on=False, dark_proven=True)
    dark = (await the_row(db)).dark_beat_at
    assert dark is not None
    await beat(client, screen_on=True, dark_proven=True)
    row = await the_row(db)
    assert row.screen_on is True
    assert row.dark_beat_at == dark, "the proof does not fade with the next lit beat"
    await beat(client, app=SHELL, screen_on=True)
    assert (await the_row(db)).dark_beat_at == dark, "a page that says nothing keeps it"
    await beat(client, screen_on=True, dark_proven=False)
    assert (await the_row(db)).dark_beat_at is None, "the page's lost count takes it back"
    await beat(client)
    assert (await the_row(db)).screen_on is None, "a page that cannot tell says nothing"

    home = await client.post(
        "/api/v1/production/station/tablet-beat",
        json={"device_id": DEVICE, "app": SHELL},
        headers=station(),
    )
    assert home.status_code == 200
    assert home.json()["data"]["screen"]["on_at"] == "07:00"


@pytest.mark.asyncio
async def test_a_change_moves_the_station_views_mark(db, client, make_worker, auth_cookie, clock):
    keeper = auth_cookie(await make_worker(role="programmer", tg_chat_id="3430006"))
    await a_table(db)
    before = (await client.get("/api/v1/production/station/sc_1", headers=station())).json()
    await client.post(f"{SCREENS}/override", json={"action": "off"}, headers=keeper)
    after = (await client.get("/api/v1/production/station/sc_1", headers=station())).json()
    assert before["data"]["tablet_screen_mark"] != after["data"]["tablet_screen_mark"]


@pytest.mark.asyncio
async def test_the_block_refuses_under_view_as(client, make_worker, device_cookie, clock):
    actor = await make_worker(role="programmer")
    target_person = await make_worker(role="programmer")
    headers = await device_cookie(actor)
    entered = await client.post(f"/api/v1/admin/view-as/{target_person.id}", headers=headers)
    assert entered.status_code == 200, entered.text
    worn = {"Cookie": f"{headers['Cookie']}; view_as={entered.cookies.get('view_as')}"}
    plan = {"by_schedule": True, "on_at": "08:00", "off_at": "18:00", "weekdays": 31}
    for response in (
        await client.put(SCREENS, json=plan, headers=worn),
        await client.post(f"{SCREENS}/override", json={"action": "off"}, headers=worn),
    ):
        assert response.status_code == 403
        assert response.json()["detail"] == VIEW_AS_WRITE_REFUSAL


class _Handle:
    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *exc):
        return False


@pytest.mark.asyncio
async def test_the_watch_does_not_call_a_dark_tablet_silent(db, monkeypatch):
    sent: list = []

    async def capture(_db, notice):
        sent.append(notice)
        return True

    monkeypatch.setattr(station_watch, "AsyncSessionLocal", lambda: _Handle(db))
    monkeypatch.setattr(station_watch, "deliver_now", capture)
    table = await a_table(db)
    db.add(
        StationTablet(
            device_id=DEVICE,
            workplace_id=table.id,
            model="SM-X230",
            last_seen_at=monday(6),
        )
    )
    await db.execute(
        text(
            "INSERT INTO tablet_screen_settings (id, override, override_until) "
            "VALUES (1, 'off', :until) ON CONFLICT (id) DO UPDATE "
            "SET override = 'off', override_until = :until"
        ),
        {"until": monday(12)},
    )
    await db.flush()

    # Told to be dark until 12:00: no alarm, and nothing stamped.
    assert await station_watch.watch_stations(monday(10)) == 0
    # Lit at 12:00; five minutes to be heard.
    assert await station_watch.watch_stations(monday(12, 3)) == 0
    assert sent == []
    assert await station_watch.watch_stations(monday(12, 6)) == 1
    assert "не на зв'язку" in sent[0].text


@pytest.mark.asyncio
async def test_the_watch_morning_grace_after_the_plan_lights_the_floor(db, monkeypatch):
    sent: list = []

    async def capture(_db, notice):
        sent.append(notice)
        return True

    monkeypatch.setattr(station_watch, "AsyncSessionLocal", lambda: _Handle(db))
    monkeypatch.setattr(station_watch, "deliver_now", capture)
    db.add(StationTablet(device_id=DEVICE, model="SM-X230", last_seen_at=monday(6)))
    await db.flush()
    # The plan lights at 07:00; the watch's own hours start at 06:00.
    assert await station_watch.watch_stations(monday(6, 30)) == 0
    assert await station_watch.watch_stations(monday(7, 4)) == 0
    assert await station_watch.watch_stations(monday(7, 6)) == 1


@pytest.mark.asyncio
async def test_the_watch_leaves_an_unproven_fully_dark_under_a_manual_on(db, monkeypatch):
    sent: list = []

    async def capture(_db, notice):
        sent.append(notice)
        return True

    monkeypatch.setattr(station_watch, "AsyncSessionLocal", lambda: _Handle(db))
    monkeypatch.setattr(station_watch, "deliver_now", capture)
    tables = [
        await a_table(db, "sc_1", "Збирання 1"),
        await a_table(db, "sc_2", "Збирання 2"),
        await a_table(db, "sc_3", "Збирання 3"),
    ]
    quiet = monday(5, 50)
    db.add_all(
        [
            StationTablet(
                device_id="f0f0f0f0unproven",
                workplace_id=tables[0].id,
                app=FULLY,
                last_seen_at=quiet,
            ),
            StationTablet(
                device_id="f0f0f0f0proven00",
                workplace_id=tables[1].id,
                app=FULLY,
                dark_beat_at=monday(5),
                last_seen_at=quiet,
            ),
            StationTablet(
                device_id="f0f0f0f0shell000",
                workplace_id=tables[2].id,
                app=SHELL,
                last_seen_at=quiet,
            ),
        ]
    )
    # «Увімкнути всі екрани» at 06:00, before the schedule's 07:00.
    await db.execute(
        text(
            "INSERT INTO tablet_screen_settings (id, override, override_until) "
            "VALUES (1, 'on', :until) ON CONFLICT (id) DO UPDATE "
            "SET override = 'on', override_until = :until"
        ),
        {"until": monday(8)},
    )
    await db.flush()

    # The proven Fully and the shell were lit and did not answer; the unproven one could not be.
    # Both fell silent at 05:50 together: one message since «И-14» (P-172 D4).
    assert await station_watch.watch_stations(monday(6, 40)) == 2
    assert len(sent) == 1
    assert sent[0].text.startswith("Одночасно замовкли 2 пристрої")
    assert "Збирання 2" in sent[0].text and "Збирання 3" in sent[0].text
    assert not any("Збирання 1" in notice.text for notice in sent)
    unproven = (
        await db.execute(select(StationTablet).where(StationTablet.device_id == "f0f0f0f0unproven"))
    ).scalar_one()
    assert unproven.offline_notified_at is None
    # Inside the hours the schedule lights it by Fully's own clock: silent then is silent.
    assert await station_watch.watch_stations(monday(7, 6)) == 1
    assert "Збирання 1" in sent[-1].text
