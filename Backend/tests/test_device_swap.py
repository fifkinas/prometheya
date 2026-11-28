"""Two devices of one kind swap their tables in one press («Щ-8», plan P-176 D6, card «В-138»).

The picker «Поставити на стіл…» names the device already standing at a table
(`occupants`), and the option there offers «Поміняти місцями з «…»». One route
moves both, under the guards each single move passes. What would go wrong
without each rule:

- one PC would move and the other would not, leaving two at one table and
  none at the other;
- a refusal found on the second device would come after the first was sent;
- a swap would skip the person check of either table, or the stale-row check
  of the device pressed;
- the journal would say one thing where two devices moved;
- somebody without MANAGE_DEVICES could rearrange the floor;
- a table with no device of the kind (or two) would offer a swap with nobody.
"""

import json
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update

from core.redis_client import redis_client
from core.security import create_kiosk_token
from database.models import AdminActionLog, StationTablet, Workplace, WorkplaceBinding
from services import device_admin, station_pages
from services import station_tablets as tablets

pytestmark = pytest.mark.db

DEVICES = "/api/v1/admin/devices"
STATION = "/api/v1/production/station"
KIOSK_PASSWORD = "обмін-місцями"
PAGE_A = "swap1111aaaa2222"
PAGE_B = "swap3333bbbb4444"
KID_A = "aaaa11-kiosk-sw"
KID_B = "bbbb22-kiosk-sw"


@pytest.fixture(autouse=True)
def kiosk_password(monkeypatch):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)


@pytest.fixture(autouse=True)
async def clean_keys():
    async def wipe() -> None:
        tablets.reset()
        for pattern in ("pc:*", "rl:station_command*", "rl:printer_admin*", "rl:tablet_*"):
            async for key in redis_client.scan_iter(pattern):
                await redis_client.delete(key)

    await wipe()
    yield
    await wipe()


async def a_table(db, code: str, label: str) -> Workplace:
    table = Workplace(code=code, station_kind="welding", label_uk=label)
    db.add(table)
    await db.flush()
    return table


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


async def command(device_id: str) -> dict | None:
    raw = await redis_client.get(station_pages.command_key(device_id))
    return json.loads(raw) if raw else None


async def two_pcs(db) -> tuple[Workplace, Workplace]:
    left = await a_table(db, "sw_1", "Зварка ліва")
    right = await a_table(db, "sw_2", "Зварка права")
    await station_pages.record_beat(PAGE_A, left.code, "192.0.2.11", kid=KID_A)
    await station_pages.record_beat(PAGE_B, right.code, "192.0.2.12", kid=KID_B)
    return left, right


async def a_boss(make_worker, auth_cookie, chat: str) -> dict:
    return auth_cookie(await make_worker(role="super_admin", tg_chat_id=chat))


def swap_body(**over) -> dict:
    return {
        "kind": "pc",
        "device_id": PAGE_A,
        "with_id": PAGE_B,
        "to_code": "sw_2",
        "kiosk_id": KID_A,
        **over,
    }


# ── PCs ──────────────────────────────────────────────────────────────────────


async def test_two_pcs_swap_in_one_press_with_two_journal_lines(
    db, client, make_worker, auth_cookie
):
    boss = await a_boss(make_worker, auth_cookie, "7200001")
    await two_pcs(db)

    resp = await client.post(f"{DEVICES}/swap", json=swap_body(), headers=boss)

    assert resp.status_code == 200, resp.text
    assert await command(PAGE_A) == {"move_to": "sw_2", "kid": KID_A}
    assert await command(PAGE_B) == {"move_to": "sw_1", "kid": KID_B}
    assert await journal(db) == [
        "Переніс ПК «192.0.2.11» зі столу «Зварка ліва» на стіл «Зварка права»",
        "Переніс ПК «192.0.2.12» зі столу «Зварка права» на стіл «Зварка ліва»",
    ]


async def test_a_refusal_on_the_second_table_leaves_both_pcs_where_they_are(
    db, client, make_worker, auth_cookie
):
    boss = await a_boss(make_worker, auth_cookie, "7200002")
    _left, right = await two_pcs(db)
    holder = await make_worker(role="worker")
    db.add(WorkplaceBinding(worker_id=holder.id, workplace_id=right.id))
    await db.flush()

    resp = await client.post(f"{DEVICES}/swap", json=swap_body(), headers=boss)

    assert resp.status_code == 409, resp.text
    assert await command(PAGE_A) is None and await command(PAGE_B) is None
    assert await journal(db) == []


async def test_redis_failing_mid_write_writes_neither_command(
    db, client, make_worker, auth_cookie, monkeypatch
):
    boss = await a_boss(make_worker, auth_cookie, "7200003")
    await two_pcs(db)

    class Broken:
        def __init__(self) -> None:
            self.calls = 0

        def set(self, *args, **kwargs):
            self.calls += 1

        async def execute(self):
            raise ConnectionError("redis went away between the two commands")

    monkeypatch.setattr(station_pages.redis_client, "pipeline", lambda transaction: Broken())

    resp = await client.post(f"{DEVICES}/swap", json=swap_body(), headers=boss)

    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"] == station_pages.PAGES_UNAVAILABLE
    monkeypatch.undo()
    assert await command(PAGE_A) is None and await command(PAGE_B) is None
    assert await journal(db) == []


async def test_the_other_pc_must_still_stand_at_the_table(db, client, make_worker, auth_cookie):
    boss = await a_boss(make_worker, auth_cookie, "7200004")
    await two_pcs(db)
    await a_table(db, "sw_3", "Зварка третя")
    await station_pages.record_beat(PAGE_B, "sw_3", "192.0.2.12", kid=KID_B)

    resp = await client.post(f"{DEVICES}/swap", json=swap_body(), headers=boss)

    assert resp.status_code == 409, resp.text
    assert "уже не стоїть за столом «Зварка права»" in resp.json()["detail"]
    assert await command(PAGE_A) is None and await command(PAGE_B) is None


async def test_a_press_on_a_stale_row_is_refused(db, client, make_worker, auth_cookie):
    boss = await a_boss(make_worker, auth_cookie, "7200005")
    await two_pcs(db)

    resp = await client.post(
        f"{DEVICES}/swap", json=swap_body(kiosk_id="someone-else-01"), headers=boss
    )

    assert resp.status_code in (400, 422), resp.text
    assert resp.json()["detail"] == device_admin.PAGE_CHANGED
    assert await command(PAGE_A) is None and await command(PAGE_B) is None


async def test_a_swap_is_the_device_keepers_alone(db, client, make_worker, auth_cookie):
    worker = auth_cookie(await make_worker(role="worker"))
    await two_pcs(db)

    resp = await client.post(f"{DEVICES}/swap", json=swap_body(), headers=worker)

    assert resp.status_code == 403
    assert await command(PAGE_A) is None and await command(PAGE_B) is None


# ── The table read names the occupant ────────────────────────────────────────


async def test_the_table_read_names_the_one_device_of_a_kind_and_nobody_else(db):
    left, right = await two_pcs(db)
    empty = await a_table(db, "sw_4", "Зварка порожня")
    await station_pages.record_beat("swap5555cccc6666", left.code, "192.0.2.13", kid="cc-kiosk-sw")

    read = await device_admin.tables_with_devices(db, with_ids=True)
    by_code = {table["code"]: table for table in read["tables"]}

    assert by_code[right.code]["occupants"]["pc"] == {
        "kind": "pc",
        "id": PAGE_B,
        "label": "192.0.2.12",
    }
    assert by_code[right.code]["occupants"]["tablet"] is None
    # Two PCs at one table: no single device to swap with.
    assert by_code[left.code]["occupants"]["pc"] is None
    assert by_code[empty.code]["occupants"] == {"tablet": None, "pc": None}

    hidden = await device_admin.tables_with_devices(db, with_ids=False)
    right_hidden = next(t for t in hidden["tables"] if t["code"] == right.code)
    assert right_hidden["occupants"]["pc"]["id"] is None


# ── Tablets ──────────────────────────────────────────────────────────────────


def kiosk(tid: str, table: str) -> dict:
    return {"Cookie": f"kiosk_token={create_kiosk_token(tid=tid, table=table)}"}


async def a_tablet_at(client, db, code: str, device: str, kid: str) -> int:
    resp = await client.post(
        f"{STATION}/{code}/tablet",
        json={"device_id": device, "model": f"TAB-{device[-2:]}", "app": "Fully 1.56"},
        headers=kiosk(kid, code),
    )
    assert resp.status_code == 200, resp.text
    return (
        await db.execute(select(StationTablet.id).where(StationTablet.device_id == device))
    ).scalar_one()


async def test_two_tablets_swap_with_two_journal_lines(db, client, make_worker, auth_cookie):
    boss = await a_boss(make_worker, auth_cookie, "7200011")
    await a_table(db, "sw_5", "Пайка ліва")
    await a_table(db, "sw_6", "Пайка права")
    mine = await a_tablet_at(client, db, "sw_5", "tab0000000000a1", "kid-tab-a1")
    theirs = await a_tablet_at(client, db, "sw_6", "tab0000000000b2", "kid-tab-b2")

    resp = await client.post(
        f"{DEVICES}/swap",
        json={
            "kind": "tablet",
            "device_id": str(mine),
            "with_id": str(theirs),
            "to_code": "sw_6",
            "kiosk_id": "kid-tab-a1",
        },
        headers=boss,
    )

    assert resp.status_code == 200, resp.text
    assert tablets.status_of(mine)["to_label"] == "Пайка права"
    assert tablets.status_of(theirs)["to_label"] == "Пайка ліва"
    assert await journal(db) == [
        "Надіслав планшет «TAB-a1» (стіл «Пайка ліва») на стіл «Пайка права»",
        "Надіслав планшет «TAB-b2» (стіл «Пайка права») на стіл «Пайка ліва»",
    ]


async def test_a_silent_second_tablet_refuses_the_swap_and_queues_nothing(
    db, client, make_worker, auth_cookie
):
    boss = await a_boss(make_worker, auth_cookie, "7200012")
    await a_table(db, "sw_7", "Пайка ліва")
    await a_table(db, "sw_8", "Пайка права")
    mine = await a_tablet_at(client, db, "sw_7", "tab0000000000c3", "kid-tab-c3")
    theirs = await a_tablet_at(client, db, "sw_8", "tab0000000000d4", "kid-tab-d4")
    await db.execute(
        update(StationTablet)
        .where(StationTablet.id == theirs)
        .values(last_seen_at=datetime.now(UTC) - timedelta(minutes=3))
    )
    await db.flush()

    resp = await client.post(
        f"{DEVICES}/swap",
        json={
            "kind": "tablet",
            "device_id": str(mine),
            "with_id": str(theirs),
            "to_code": "sw_8",
            "kiosk_id": "kid-tab-c3",
        },
        headers=boss,
    )

    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"] == tablets.TABLET_NOT_ONLINE.format(name="TAB-d4")
    assert tablets.status_of(mine) is None and tablets.status_of(theirs) is None
    assert await journal(db) == []
