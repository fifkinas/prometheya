"""A silence the devices share is one message; a silence the server caused is none («И-14»).

27.11.2026 18:10: a table tablet was told silent «з 18:05» -- the tablet was
fine, the server had been off its own Wi-Fi 18:05:13 →
18:10:23 (plan P-172). The eleven scenarios of the plan, each with a frozen
clock and a faked probe: the hall is simulated minute by minute -- every
device polls on its own clock unless it is silent or the server is off the
air -- and the pulse's two steps run at each whole minute: the uplink's look
(`uplink.check`, the ping's answer given) and the watch (`watch_stations`).
"""

import json
from collections.abc import Callable
from datetime import datetime, timedelta

import pytest

from core.redis_client import redis_client
from core.timeutils import KYIV_TZ
from database.models import PrintAgent, StationTablet, Workplace
from services import backup_job, station_watch, uplink
from services import print_agent_service as agents

# Monday 28.09.2026 and Tuesday after it.
MONDAY = datetime(2026, 9, 28, tzinfo=KYIV_TZ)


def at(hour: int, minute: int = 0, second: int = 0, *, day: int = 0) -> datetime:
    return MONDAY + timedelta(days=day, hours=hour, minutes=minute, seconds=second)


class _Handle:
    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *exc):
        return False


@pytest.fixture
def told(db, monkeypatch):
    """What the watch sends, with the minute it was sent; `refuse` makes sends fail."""
    sent: list[tuple[datetime, str]] = []
    state = {"refuse": 0, "now": None}

    async def capture(_db, notice):
        if state["refuse"]:
            state["refuse"] -= 1
            return False
        sent.append((state["now"], notice.text))
        return True

    monkeypatch.setattr(station_watch, "AsyncSessionLocal", lambda: _Handle(db))
    monkeypatch.setattr(station_watch, "deliver_now", capture)
    # A fresh process: neither witness has looked yet.
    station_watch._reset_witness()
    uplink._reset()
    told_state = state
    return sent, told_state


class Device:
    """One PC or tablet and the clock it polls on."""

    def __init__(self, row: PrintAgent | StationTablet, every: int):
        self.row = row
        self.every = timedelta(seconds=every)
        self.next_poll: datetime | None = None
        self.silent_from: datetime | None = None
        self.back_at: datetime | None = None

    def polls_at(self, moment: datetime, off_air: Callable[[datetime], bool]) -> bool:
        if off_air(moment):
            return False
        if self.silent_from is not None and moment >= self.silent_from:
            return self.back_at is not None and moment >= self.back_at
        return True


class Hall:
    def __init__(self, db, told):
        self.db = db
        self.sent, self.state = told
        self.devices: list[Device] = []
        self.holes: list[tuple[datetime, datetime]] = []

    def off_air(self, moment: datetime) -> bool:
        return any(start <= moment < end for start, end in self.holes)

    async def pc(self, name: str, table: str | None = None, *, every: int = 25) -> Device:
        agent = PrintAgent(
            label_uk="",
            hostname=name,
            registered_at=at(0, day=-3),
            registered_by_name="Тест Директор",
            key_hash=agents._hash_key(agents.new_key()),
            enrolled_at=at(0, day=-3),
            last_seen_at=None,
        )
        self.db.add(agent)
        await self.db.flush()
        if table:
            from database.models import Printer
            from services.printer_service import TRANSPORT_AGENT

            card = Printer(
                code=f"pw_{name.replace('-', '_')}",
                label_uk="Принтер столу",
                usb_serial="",
                device_fallback="MOCK",
                width_mm=30,
                height_mm=20,
                gap_mm=2,
                darkness=12,
                speed=5,
                transport=TRANSPORT_AGENT,
                agent_id=agent.id,
            )
            self.db.add(card)
            await self.db.flush()
            self.db.add(
                Workplace(
                    code=f"ww_{name.replace('-', '_')}",
                    station_kind="assembly",
                    label_uk=table,
                    printer_id=card.id,
                )
            )
            await self.db.flush()
        device = Device(agent, every)
        self.devices.append(device)
        return device

    async def tablet(self, model: str, device_id: str, *, every: int = 60) -> Device:
        row = StationTablet(device_id=device_id, model=model, last_seen_at=at(0, day=-3))
        self.db.add(row)
        await self.db.flush()
        device = Device(row, every)
        self.devices.append(device)
        return device

    def _poll_until(self, moment: datetime) -> None:
        for device in self.devices:
            if device.next_poll is None:
                device.next_poll = moment
            while device.next_poll <= moment:
                if device.polls_at(device.next_poll, self.off_air):
                    device.row.last_seen_at = device.next_poll
                    # The poll route clears the stamp («С-2»).
                    device.row.offline_notified_at = None
                device.next_poll += device.every

    async def run(self, start: datetime, end: datetime) -> int:
        """Every whole minute from `start` to `end` inclusive; how many devices were told."""
        told = 0
        moment = start
        while moment <= end:
            self._poll_until(moment)
            await self.db.flush()
            self.state["now"] = moment
            await uplink.check(moment, ping=not self.off_air(moment))
            told += await station_watch.watch_stations(moment)
            moment += timedelta(minutes=1)
        return told


def _hole() -> tuple[datetime, datetime]:
    # 18:05:13 → 18:10:23, as on 27.11.2026.
    return at(18, 5, 13), at(18, 10, 23)


@pytest.mark.asyncio
async def test_1_the_servers_own_hole_with_every_device_back_is_no_message(db, told):
    hall = Hall(db, told)
    pc = await hall.pc("station-1", "Збирання 1")
    tablet = await hall.tablet("SM-X200", "a1b2c3d4e5f60701")
    hall.holes.append(_hole())

    assert await hall.run(at(17, 40), at(18, 30)) == 0

    assert hall.sent == []
    assert pc.row.offline_notified_at is None
    assert tablet.row.offline_notified_at is None


@pytest.mark.asyncio
async def test_2_the_same_hole_with_one_pc_that_never_returns_tells_it_alone(db, told):
    hall = Hall(db, told)
    pc = await hall.pc("station-1", "Збирання 1")
    await hall.tablet("SM-X200", "a1b2c3d4e5f60702")
    hall.holes.append(_hole())
    pc.silent_from = at(18, 5, 13)

    assert await hall.run(at(17, 40), at(18, 30)) == 1

    (minute, text), *rest = hall.sent
    assert rest == []
    # The tablet is heard again at 18:11; three minutes of the ear later.
    assert minute == at(18, 14)
    assert text == (
        "<b>ПК «station-1» (стіл «Збирання 1») не на зв'язку з 18:05</b>\n"
        "Перевірте живлення і мережу."
    )


@pytest.mark.asyncio
async def test_3_one_device_dies_while_others_poll_and_is_told_at_five_minutes(db, told):
    hall = Hall(db, told)
    await hall.pc("station-1")
    dead = await hall.pc("station-2")
    await hall.tablet("SM-X200", "a1b2c3d4e5f60703")
    dead.silent_from = at(10, 0, 1)

    assert await hall.run(at(9, 30), at(10, 20)) == 1

    # Its last poll was 10:00:00 -> silent over 300 s at the 10:06 pulse, as before «И-14».
    assert [minute for minute, _ in hall.sent] == [at(10, 6)]
    assert "station-2" in hall.sent[0][1]


@pytest.mark.asyncio
async def test_4_the_only_live_device_dies_and_is_told_at_five_minutes(db, told):
    hall = Hall(db, told)
    dead = await hall.tablet("SM-X200", "a1b2c3d4e5f60704")
    dead.silent_from = at(10, 0, 1)

    assert await hall.run(at(9, 30), at(10, 20)) == 1

    assert [minute for minute, _ in hall.sent] == [at(10, 6)]
    assert hall.sent[0][1] == (
        "<b>Планшет «SM-X200» не на зв'язку з 10:00</b>\nПеревірте живлення і Wi-Fi."
    )


@pytest.mark.asyncio
async def test_5_every_device_silent_within_a_minute_is_one_message(db, told):
    hall = Hall(db, told)
    devices = [
        await hall.pc("station-1", "Збирання 1"),
        await hall.pc("station-2"),
        await hall.tablet("SM-X200", "a1b2c3d4e5f60705"),
    ]
    for device, second in zip(devices, (1, 20, 50), strict=True):
        device.silent_from = at(10, 0, second)

    assert await hall.run(at(9, 30), at(10, 15)) == 3

    assert len(hall.sent) == 1
    assert hall.sent[0][1] == (
        "Одночасно замовкли 3 пристрої (о 10:00): ПК «station-1» (стіл «Збирання 1»), "
        "ПК «station-2», планшет «SM-X200». Схоже на спільну причину - Wi-Fi цеху, роутер "
        "або живлення. Перевірте їх, а не кожен пристрій окремо."
    )
    assert all(d.row.offline_notified_at == hall.sent[0][0] for d in devices)

    # They return: the return is not a message, and their next poll clears the stamp.
    for device in devices:
        device.back_at = at(10, 20)
    assert await hall.run(at(10, 16), at(10, 30)) == 0
    assert all(d.row.offline_notified_at is None for d in devices)
    assert len(hall.sent) == 1


@pytest.mark.asyncio
async def test_5b_devices_silent_since_the_same_second_are_named_in_one_order(db, told):
    """The dev gate of 24.12.2026 (run 812) drew «station-2» first: the rows came
    in the order they lay on disk, and an update moves a row to the end."""
    hall = Hall(db, told)
    first, second = await hall.pc("station-1"), await hall.pc("station-2")
    for device in (first, second):
        device.silent_from = at(10, 0, 1)
    assert await hall.run(at(9, 30), at(10, 5)) == 0
    assert first.row.last_seen_at == second.row.last_seen_at

    first.row.hostname = "station-01"
    await db.flush()

    assert await hall.run(at(10, 6), at(10, 6)) == 2
    assert "ПК «station-01», ПК «station-2»" in hall.sent[0][1]


@pytest.mark.asyncio
async def test_6_four_of_ten_silent_together_while_six_poll_is_one_message(db, told):
    hall = Hall(db, told)
    devices = [await hall.pc(f"station-{n}") for n in range(1, 11)]
    for device, second in zip(devices[:4], (5, 25, 40, 55), strict=True):
        device.silent_from = at(10, 0, second)

    assert await hall.run(at(9, 30), at(10, 20)) == 4

    assert len(hall.sent) == 1
    assert hall.sent[0][1].startswith(
        "Одночасно замовкли 4 пристрої (о 10:00): ПК «station-1», ПК «station-2», "
        "ПК «station-3», ПК «station-4». "
    )
    assert all(d.row.offline_notified_at is None for d in devices[4:])


@pytest.mark.asyncio
async def test_a_group_of_more_than_six_names_six_and_counts_the_rest(db, told):
    hall = Hall(db, told)
    devices = [await hall.pc(f"station-{n}") for n in range(1, 10)]
    for device in devices:
        device.silent_from = at(10, 0, 30)

    assert await hall.run(at(9, 30), at(10, 15)) == 9

    assert len(hall.sent) == 1
    assert "ПК «station-6» і ще 3. Схоже на спільну причину" in hall.sent[0][1]
    assert hall.sent[0][1].startswith("Одночасно замовкли 9 пристроїв (о 10:00): ")


@pytest.mark.asyncio
async def test_7_an_uplink_down_while_the_hall_polls_holds_the_message(db, told):
    hall = Hall(db, told)
    await hall.pc("station-1")
    dead = await hall.pc("station-2")
    dead.silent_from = at(10, 0, 1)
    # The router's outside line is down 10:03 → 10:12; the hall still reaches the server.
    down = (at(10, 3), at(10, 12))

    told_count = 0
    moment = at(9, 30)
    while moment <= at(10, 20):
        hall._poll_until(moment)
        await db.flush()
        hall.state["now"] = moment
        await uplink.check(moment, ping=not (down[0] <= moment < down[1]))
        told_count += await station_watch.watch_stations(moment)
        if moment < down[1]:
            assert dead.row.offline_notified_at is None
        moment += timedelta(minutes=1)

    assert told_count == 1
    assert [minute for minute, _ in hall.sent] == [at(10, 12)]


@pytest.mark.asyncio
async def test_8_a_send_no_chat_took_leaves_no_stamp_and_is_told_next_minute(db, told):
    hall = Hall(db, told)
    await hall.pc("station-1")
    dead = await hall.pc("station-2")
    dead.silent_from = at(10, 0, 1)
    hall.state["refuse"] = 1

    assert await hall.run(at(9, 30), at(10, 6)) == 0
    assert dead.row.offline_notified_at is None
    assert hall.sent == []

    assert await hall.run(at(10, 7), at(10, 10)) == 1
    assert [minute for minute, _ in hall.sent] == [at(10, 7)]
    assert dead.row.offline_notified_at == at(10, 7)


@pytest.mark.asyncio
async def test_9_after_a_restart_nothing_is_told_for_three_minutes(db, told):
    hall = Hall(db, told)
    await hall.pc("station-1")
    dead = await hall.pc("station-2")
    dead.silent_from = at(9, 0, 1)
    await hall.run(at(9, 0), at(9, 1))
    # The deploy: a new process, neither witness has looked.
    station_watch._reset_witness()
    uplink._reset()

    assert await hall.run(at(10, 10), at(10, 12)) == 0
    assert await hall.run(at(10, 13), at(10, 13)) == 1
    assert "з 09:00" in hall.sent[0][1]


@pytest.mark.asyncio
async def test_10_devices_switched_off_at_different_evening_hours_are_told_singly(db, told):
    hall = Hall(db, told)
    devices = [
        await hall.pc("station-1"),
        await hall.pc("station-2"),
        # A PC, not a tablet: the screens' default plan keeps tablets dark until 07:00.
        await hall.pc("station-3"),
    ]
    # Switched off after the watch hours, each at its own time.
    for device, moment in zip(devices, (at(19, 10), at(20, 0), at(21, 30)), strict=True):
        device.silent_from = moment + timedelta(seconds=1)

    # Monday evening: the server stays on the air all night.
    assert await hall.run(at(18, 50), at(22, 0)) == 0
    await uplink.check(at(23), ping=True)
    for hour in range(0, 6):
        await uplink.check(at(hour, day=1), ping=True)

    assert await hall.run(at(5, 55, day=1), at(6, 5, day=1)) == 3

    assert [minute for minute, _ in hall.sent] == [at(6, day=1)] * 3
    texts = sorted(text for _, text in hall.sent)
    assert not any(text.startswith("Одночасно") for text in texts)
    assert texts[0].startswith("<b>ПК «station-1» не на зв'язку з 28.09 о 19:10</b>")
    assert texts[1].startswith("<b>ПК «station-2» не на зв'язку з 28.09 о 20:00</b>")
    assert texts[2].startswith("<b>ПК «station-3» не на зв'язку з 28.09 о 21:30</b>")


@pytest.fixture
async def holes_clean():
    keys = [uplink.HOLES_KEY.format(day=(MONDAY + timedelta(days=d)).date()) for d in (-1, 0, 1)]
    await redis_client.delete(*keys)
    yield
    await redis_client.delete(*keys)


@pytest.mark.asyncio
async def test_11_the_holes_are_counted_and_said_once_in_the_backup_message(holes_clean):
    uplink._reset()
    assert await uplink.holes_line(at(18, 10)) is None, "a clean day has no line"

    for minute, ok in ((0, True), (5, False), (10, True), (40, True), (41, False), (43, True)):
        await uplink.check(at(14, minute), ping=ok)
    # A hole that ended more than 24 hours ago is not «за добу».
    stale = json.dumps({"from": at(9, day=-1).isoformat(), "to": at(9, 20, day=-1).isoformat()})
    await redis_client.rpush(uplink.HOLES_KEY.format(day=at(9, day=-1).date()), stale)

    line = await uplink.holes_line(at(18, 10))

    assert line == "⚠️ За добу сервер був без зв'язку 2 рази, разом 7 хв (найдовше - 5 хв о 14:05)."
    assert line in backup_job._report_lines(None, holes=line)
    assert backup_job._report_lines(None, holes=None) == []


@pytest.mark.asyncio
async def test_the_backup_success_message_carries_the_holes_line(db, holes_clean, monkeypatch):
    sent: list[str] = []

    async def capture(_chats, text, *args, **kwargs):
        sent.append(text)

    monkeypatch.setattr(backup_job, "AsyncSessionLocal", lambda: _Handle(db))
    monkeypatch.setattr(backup_job, "notify_chats", capture)
    monkeypatch.setattr(backup_job, "now_kyiv", lambda: at(18, 10))
    uplink._reset()
    await uplink.check(at(14, 0), ping=False)
    await uplink.check(at(14, 3), ping=True)

    await backup_job._notify_backup_success(1024, "https://drive.example/1", "ok", 0)

    assert sent, "the success message went out"
    line = "⚠️ За добу сервер був без зв'язку 1 раз, разом 3 хв (найдовше - 3 хв о 14:00)."
    assert line in sent[0]


@pytest.mark.asyncio
async def test_the_pings_answer_is_the_probe_and_no_second_connection_is_made(monkeypatch):
    """P-172 D2: with HEARTBEAT_URL set the ping's result counts; unset (the plant) the probe runs."""
    calls: list[str] = []

    async def counted() -> bool:
        calls.append("probe")
        return False

    monkeypatch.setattr(uplink, "probe", counted)
    uplink._reset()

    assert await uplink.check(at(10), ping=True) is True
    assert calls == []
    assert uplink.uplink_since() == at(10)

    assert await uplink.check(at(10, 1)) is False
    assert calls == ["probe"]
    assert uplink.uplink_since() is None
    assert not uplink.is_up()
