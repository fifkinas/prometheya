"""A tablet gets its table from the site, not from the link in its browser («СК-38»).

The owner, 04.11.2026, plan P-62: moving a tablet meant typing a link on it. Now
every tablet starts at the bare `/station`, the server says which table its kiosk
cookie is bound to, and «Пристрої» moves it through the command box. What would
go wrong without each rule:

- a tablet on the bare address would not know its table, or would read it from
  the page's own storage instead of the server's cookie;
- an unbound tablet would sit dark and unlisted, so nobody could seat it;
- a move could land on somebody's work, leave somebody without a screen, go to
  a switched-off table, or wait for a tablet that has gone silent;
- the beat that takes a move would not re-bind the cookie, so the table's bench
  time and its login code would still answer to the old table;
- another device beating under the tablet's id would take the move, and the bond
  with it («СК-29»);
- the journal would say the tablet moved before it had;
- an old start URL `/station/<code>` would stop working on the day this ships.
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update

from core.permissions import Permission
from core.redis_client import redis_client
from core.security import create_kiosk_token, kiosk_device_id, kiosk_table
from core.timeutils import KYIV_TZ, now_kyiv
from database.models import AdminActionLog, StationTablet, Workplace, WorkplaceBinding
from services import device_admin
from services import station_tablets as tablets

pytestmark = pytest.mark.db

DEVICES = "/api/v1/admin/devices"
STATION = "/api/v1/production/station"
HOME_BEAT = f"{STATION}/tablet-beat"
KIOSK_PASSWORD = "стіл-планшета"
DEVICE = "c0ffee0011223344"
MINE = "aaaa11-kiosk-01"
THEIRS = "bbbb22-kiosk-02"


@pytest.fixture(autouse=True)
def kiosk_password(monkeypatch):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)


@pytest.fixture(autouse=True)
async def nothing_is_carried_between_tests():
    """The box and the identities are process memory; a test is a restart."""
    tablets.reset()
    for pattern in ("rl:tablet_*", "rl:printer_admin*", "rl:devices_read*"):
        async for key in redis_client.scan_iter(pattern):
            await redis_client.delete(key)
    yield
    tablets.reset()


def kiosk(tid: str = MINE, table: str | None = None) -> dict:
    return {"Cookie": f"kiosk_token={create_kiosk_token(tid=tid, table=table)}"}


def fields(**over) -> dict:
    return {
        "device_id": DEVICE,
        "model": "SM-X230",
        "app": "Fully 1.56",
        "battery": 80,
        "plugged": True,
        **over,
    }


async def a_table(db, code: str = "w1_0", label: str = "Зварювання 1", **over) -> Workplace:
    table = Workplace(code=code, station_kind="welding", label_uk=label, **over)
    db.add(table)
    await db.flush()
    return table


async def seated_beat(client, code: str, headers: dict):
    return await client.post(f"{STATION}/{code}/tablet", json=fields(), headers=headers)


async def home_beat(client, headers: dict):
    return await client.post(HOME_BEAT, json=fields(), headers=headers)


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


async def a_boss(make_worker, auth_cookie, chat: str) -> dict:
    return auth_cookie(await make_worker(role="super_admin", tg_chat_id=chat))


async def press(client, tablet_id: int, to_code: str, headers: dict, kiosk_id: str | None = MINE):
    return await client.post(
        f"{DEVICES}/tablets/{tablet_id}/move",
        json={"to_code": to_code, "kiosk_id": kiosk_id},
        headers=headers,
    )


# --------------------------------------------------------------------------
# The bare `/station` asks the server
# --------------------------------------------------------------------------


async def test_a_cookie_bound_to_a_table_opening_the_bare_address_lands_on_it(db, client):
    table_id = (await a_table(db)).id

    resp = await home_beat(client, kiosk(table="w1_0"))

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["bound"] == "w1_0"
    assert data["kiosk_id"] == MINE
    assert data["commands"] == []
    assert (await the_row(db)).workplace_id == table_id, "the row reads the table it opens"


async def test_an_unbound_cookie_hears_its_name_and_no_table_and_is_on_the_panel(
    db, client, make_worker, auth_cookie
):
    boss = await a_boss(make_worker, auth_cookie, "3810001")

    first = await home_beat(client, kiosk())
    assert first.status_code == 200, first.text
    assert first.json()["data"]["bound"] is None
    assert first.json()["data"]["name"] == "SM-X230"
    assert (await the_row(db)).workplace_id is None

    # Named on «Пристрої», it says the new name on its next beat.
    row = await the_row(db)
    assert (
        await client.put(
            f"{DEVICES}/tablets/{row.id}", json={"label_uk": "Планшет № 4"}, headers=boss
        )
    ).status_code == 200
    second = await home_beat(client, kiosk())
    assert second.json()["data"]["name"] == "Планшет № 4"

    listed = await client.get(f"{DEVICES}", headers=boss)
    line = next(t for t in listed.json()["data"]["tablets"] if t["device_id"] == DEVICE)
    assert line["workplace"] is None
    assert line["state"] == "online"
    assert line["kiosk_id"] == MINE


async def test_a_bond_to_a_table_that_is_gone_is_no_bond(db, client):
    resp = await home_beat(client, kiosk(table="gone_1"))
    assert resp.json()["data"]["bound"] is None
    assert (await the_row(db)).workplace_id is None


async def test_the_bare_address_needs_the_kiosk_cookie(db, client):
    assert (await client.post(HOME_BEAT, json=fields())).status_code == 401
    assert (await db.execute(select(StationTablet))).scalars().all() == []


async def test_an_old_start_url_works_as_it_did_whatever_the_cookie_is_bound_to(db, client):
    here = (await a_table(db)).id
    await a_table(db, "a1_0", "Збирання 1")

    for cookie in (kiosk(), kiosk(table="a1_0"), kiosk(table="w1_0")):
        resp = await seated_beat(client, "w1_0", cookie)
        assert resp.status_code == 200, resp.text
        assert resp.json()["data"]["commands"] == []
        assert "set-cookie" not in resp.headers
        assert (await the_row(db)).workplace_id == here


# --------------------------------------------------------------------------
# The move
# --------------------------------------------------------------------------


async def test_a_move_lands_on_the_next_beat_with_the_cookie_bound_and_the_journal_line(
    db, client, make_worker, auth_cookie
):
    boss = await a_boss(make_worker, auth_cookie, "3810002")
    await a_table(db)
    new = (await a_table(db, "a1_0", "Збирання 1")).id
    await seated_beat(client, "w1_0", kiosk(table="w1_0"))
    row = await the_row(db)

    sent = await press(client, row.id, "a1_0", boss)
    assert sent.status_code == 200, sent.text
    assert await journal(db) == [
        "Надіслав планшет «SM-X230» (стіл «Зварювання 1») на стіл «Збирання 1»"
    ]
    # The old table's page beats at once: its view says a command waits.
    view = await client.get(f"{STATION}/w1_0", headers=kiosk(table="w1_0"))
    assert view.json()["data"]["tablet_command_waiting"] is True

    took = await seated_beat(client, "w1_0", kiosk(table="w1_0"))
    [command] = took.json()["data"]["commands"]
    assert (command["kind"], command["to_code"]) == ("move_table", "a1_0")
    fresh = took.cookies.get("kiosk_token")
    assert kiosk_table(fresh) == "a1_0"
    assert kiosk_device_id(fresh) == MINE, "the identity survives, as a PC's does"
    assert "max-age=" in took.headers["set-cookie"].lower()

    again = await seated_beat(client, "w1_0", kiosk(table="w1_0"))
    assert again.json()["data"]["commands"] == [], "handed out once"
    assert "set-cookie" not in again.headers

    acked = await client.post(
        f"{STATION}/w1_0/tablet/commands/{command['id']}/ack",
        json={"device_id": DEVICE, "status": "done"},
        headers={"Cookie": f"kiosk_token={fresh}"},
    )
    assert acked.status_code == 200, acked.text
    assert tablets.status_of(row.id)["status"] == "done"
    assert tablets.status_of(row.id)["to_label"] == "Збирання 1"
    assert (await journal(db))[-1] == (
        "Планшет «SM-X230» переставлено зі столу «Зварювання 1» на стіл «Збирання 1»"
    )

    # The page navigates; its first beat there puts the row at the new table,
    # and a reboot on the bare address opens the new table too.
    await seated_beat(client, "a1_0", {"Cookie": f"kiosk_token={fresh}"})
    assert (await the_row(db)).workplace_id == new
    home = await home_beat(client, {"Cookie": f"kiosk_token={fresh}"})
    assert home.json()["data"]["bound"] == "a1_0"


async def test_the_journal_says_moved_only_when_the_page_has_answered(
    db, client, make_worker, auth_cookie
):
    boss = await a_boss(make_worker, auth_cookie, "3810003")
    await a_table(db)
    await a_table(db, "a1_0", "Збирання 1")
    await seated_beat(client, "w1_0", kiosk(table="w1_0"))
    row = await the_row(db)
    await press(client, row.id, "a1_0", boss)
    await seated_beat(client, "w1_0", kiosk(table="w1_0"))

    assert not [line for line in await journal(db) if "переставлено" in line]


async def test_an_unbound_tablet_is_put_on_a_table_from_the_bare_address(
    db, client, make_worker, auth_cookie
):
    boss = await a_boss(make_worker, auth_cookie, "3810004")
    await a_table(db)
    await home_beat(client, kiosk())
    row = await the_row(db)

    assert (await press(client, row.id, "w1_0", boss)).status_code == 200
    took = await home_beat(client, kiosk())
    data = took.json()["data"]
    [command] = data["commands"]
    assert command["to_code"] == "w1_0"
    assert kiosk_table(took.cookies.get("kiosk_token")) == "w1_0"

    acked = await client.post(
        f"{HOME_BEAT}/commands/{command['id']}/ack",
        json={"device_id": DEVICE, "status": "done"},
        headers=kiosk(table="w1_0"),
    )
    assert acked.status_code == 200, acked.text
    assert (await journal(db))[-1] == "Планшет «SM-X230» поставлено на стіл «Зварювання 1»"


async def test_the_two_acts_reach_a_tablet_with_no_table_too(db, client, make_worker, auth_cookie):
    boss = await a_boss(make_worker, auth_cookie, "3810005")
    await home_beat(client, kiosk())
    row = await the_row(db)

    sent = await client.post(
        f"{DEVICES}/tablets/{row.id}/command", json={"kind": "reload_page"}, headers=boss
    )
    assert sent.status_code == 200, sent.text
    [command] = (await home_beat(client, kiosk())).json()["data"]["commands"]
    assert command == {"id": command["id"], "kind": "reload_page"}
    acked = await client.post(
        f"{HOME_BEAT}/commands/{command['id']}/ack",
        json={"device_id": DEVICE, "status": "done"},
        headers=kiosk(),
    )
    assert acked.status_code == 200, acked.text


async def test_the_command_route_never_takes_a_move_by_name(db, client, make_worker, auth_cookie):
    boss = await a_boss(make_worker, auth_cookie, "3810006")
    await home_beat(client, kiosk())
    row = await the_row(db)

    sent = await client.post(
        f"{DEVICES}/tablets/{row.id}/command", json={"kind": "move_table"}, headers=boss
    )
    assert sent.status_code == 422


# --------------------------------------------------------------------------
# The PC page's refusals
# --------------------------------------------------------------------------


async def test_an_occupied_target_is_refused(db, client, make_worker, auth_cookie):
    boss = await a_boss(make_worker, auth_cookie, "3810007")
    await a_table(db)
    target = await a_table(db, "a1_0", "Збирання 1")
    sitter = await make_worker(tg_chat_id="3810107")
    db.add(WorkplaceBinding(workplace_id=target.id, worker_id=sitter.id, bound_at=now_kyiv()))
    await db.flush()
    await seated_beat(client, "w1_0", kiosk(table="w1_0"))

    resp = await press(client, (await the_row(db)).id, "a1_0", boss)

    assert resp.status_code == 409
    assert resp.json()["detail"] == tablets.MOVE_OCCUPIED.format(label="Збирання 1")
    assert tablets.status_of((await the_row(db)).id) is None, "nothing went into the box"


async def test_the_table_it_leaves_while_somebody_holds_it_is_refused(
    db, client, make_worker, auth_cookie
):
    boss = await a_boss(make_worker, auth_cookie, "3810008")
    source = await a_table(db)
    await a_table(db, "a1_0", "Збирання 1")
    sitter = await make_worker(tg_chat_id="3810108")
    db.add(WorkplaceBinding(workplace_id=source.id, worker_id=sitter.id, bound_at=now_kyiv()))
    await db.flush()
    await seated_beat(client, "w1_0", kiosk(table="w1_0"))

    resp = await press(client, (await the_row(db)).id, "a1_0", boss)

    assert resp.status_code == 409
    assert resp.json()["detail"] == tablets.MOVE_OCCUPIED.format(label="Зварювання 1")


async def test_a_tablet_put_on_an_off_table_switches_it_on_in_one_journal_line(
    db, client, make_worker, auth_cookie
):
    """«Я-19» D2: putting a device on a table is the decision that it works."""
    boss = await a_boss(make_worker, auth_cookie, "3810009")
    await a_table(db)
    target = await a_table(db, "a1_0", "Збирання 1", is_active=False, first_on_at=None)
    await seated_beat(client, "w1_0", kiosk(table="w1_0"))
    before = len(await journal(db))

    resp = await press(client, (await the_row(db)).id, "a1_0", boss)

    assert resp.status_code == 200, resp.text
    on, first = (
        await db.execute(
            select(Workplace.is_active, Workplace.first_on_at).where(Workplace.id == target.id)
        )
    ).one()
    assert on is True
    assert first is not None
    lines = (await journal(db))[before:]
    assert len(lines) == 1
    assert lines[0].endswith("на стіл «Збирання 1» і ввімкнув цей стіл")


async def test_the_table_it_already_shows_and_a_table_nobody_has_are_refused(
    db, client, make_worker, auth_cookie
):
    boss = await a_boss(make_worker, auth_cookie, "3810010")
    await a_table(db)
    await seated_beat(client, "w1_0", kiosk(table="w1_0"))
    row = await the_row(db)

    here = await press(client, row.id, "w1_0", boss)
    assert here.status_code == 422
    assert here.json()["detail"] == tablets.MOVE_ALREADY_THERE.format(label="Зварювання 1")
    assert (await press(client, row.id, "nobody", boss)).status_code == 404


async def test_a_tablet_silent_for_three_minutes_is_refused(db, client, make_worker, auth_cookie):
    boss = await a_boss(make_worker, auth_cookie, "3810011")
    await a_table(db)
    await a_table(db, "a1_0", "Збирання 1")
    await seated_beat(client, "w1_0", kiosk(table="w1_0"))
    row = await the_row(db)
    await db.execute(
        update(StationTablet)
        .where(StationTablet.id == row.id)
        .values(last_seen_at=datetime.now(UTC) - timedelta(minutes=3))
    )
    await db.flush()

    resp = await press(client, row.id, "a1_0", boss)

    assert resp.status_code == 409
    assert resp.json()["detail"] == tablets.TABLET_NOT_ONLINE.format(name="SM-X230")


async def test_a_second_command_waits_for_the_first(db, client, make_worker, auth_cookie):
    boss = await a_boss(make_worker, auth_cookie, "3810012")
    await a_table(db)
    await a_table(db, "a1_0", "Збирання 1")
    await seated_beat(client, "w1_0", kiosk(table="w1_0"))
    row = await the_row(db)

    assert (await press(client, row.id, "a1_0", boss)).status_code == 200
    busy = await press(client, row.id, "a1_0", boss)
    assert busy.status_code == 409
    until = tablets.busy_until(tablets._latest[row.id]).astimezone(KYIV_TZ).strftime("%H:%M")
    assert busy.json()["detail"] == tablets.TABLET_BUSY.format(name="SM-X230", until=until)


# --------------------------------------------------------------------------
# The addressee («СК-29»)
# --------------------------------------------------------------------------


async def test_a_beat_under_another_identity_leaves_the_move_for_its_addressee(
    db, client, make_worker, auth_cookie
):
    boss = await a_boss(make_worker, auth_cookie, "3810013")
    await a_table(db)
    await a_table(db, "a1_0", "Збирання 1")
    await seated_beat(client, "w1_0", kiosk(table="w1_0"))
    row = await the_row(db)
    assert (await press(client, row.id, "a1_0", boss)).status_code == 200

    stranger = await seated_beat(client, "w1_0", kiosk(tid=THEIRS))
    assert stranger.json()["data"]["commands"] == []
    assert "set-cookie" not in stranger.headers

    mine = await seated_beat(client, "w1_0", kiosk(table="w1_0"))
    assert mine.json()["data"]["commands"][0]["to_code"] == "a1_0"
    assert kiosk_table(mine.cookies.get("kiosk_token")) == "a1_0"


async def test_a_press_on_a_row_that_changed_is_refused(db, client, make_worker, auth_cookie):
    boss = await a_boss(make_worker, auth_cookie, "3810014")
    await a_table(db)
    await a_table(db, "a1_0", "Збирання 1")
    await seated_beat(client, "w1_0", kiosk(table="w1_0"))
    row = await the_row(db)

    other = await press(client, row.id, "a1_0", boss, kiosk_id=THEIRS)
    assert other.status_code == 422
    assert other.json()["detail"] == device_admin.TABLET_CHANGED

    unsaid = await client.post(
        f"{DEVICES}/tablets/{row.id}/move", json={"to_code": "a1_0"}, headers=boss
    )
    assert unsaid.status_code == 422
    assert unsaid.json()["detail"] == device_admin.PAGE_STALE
    assert tablets.status_of(row.id) is None


async def test_a_tablet_not_heard_since_the_restart_names_nobody_and_is_refused(
    db, client, make_worker, auth_cookie
):
    boss = await a_boss(make_worker, auth_cookie, "3810015")
    await a_table(db)
    await a_table(db, "a1_0", "Збирання 1")
    await seated_beat(client, "w1_0", kiosk(table="w1_0"))
    row = await the_row(db)
    tablets.reset()

    listed = await client.get(f"{DEVICES}", headers=boss)
    line = next(t for t in listed.json()["data"]["tablets"] if t["device_id"] == DEVICE)
    assert "kiosk_id" not in line

    resp = await press(client, row.id, "a1_0", boss)
    assert resp.status_code == 422
    assert resp.json()["detail"] == device_admin.PAGE_STALE


# --------------------------------------------------------------------------
# The gates
# --------------------------------------------------------------------------


async def test_a_move_is_the_device_keepers_alone(db, client, make_worker, auth_cookie):
    await a_table(db)
    await home_beat(client, kiosk())
    row = await the_row(db)
    worker = await make_worker(role="worker", tg_chat_id="3810016")

    resp = await press(client, row.id, "w1_0", auth_cookie(worker))

    assert resp.status_code == 403
    assert tablets.status_of(row.id) is None


def test_the_move_carries_the_command_routes_gates():
    from api.routers import devices

    def gates(path: str) -> list:
        route = next(r for r in devices.router.routes if getattr(r, "path", None) == path)
        found: list = []
        stack = list(route.dependant.dependencies)
        while stack:
            dep = stack.pop()
            call = dep.call
            if getattr(call, "required_permission", None) is not None:
                found.append(("right", call.required_permission))
            elif getattr(call, "bucket", None) is not None:
                found.append(("rate", call.bucket, call.limit, call.window, call.key_by))
            stack.extend(dep.dependencies)
        return sorted(found, key=repr)

    base = devices.router.prefix
    move = gates(f"{base}/devices/tablets/{{tablet_id}}/move")
    assert move == gates(f"{base}/devices/tablets/{{tablet_id}}/command")
    assert ("right", Permission.MANAGE_DEVICES) in move
