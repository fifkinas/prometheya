"""The PC page's beat and the move from «Пристрої» («О-4b», door 2, 18.10.2026).

A station page on a PC says once a minute which table it shows; «Пристрої»
matches it to its PC row by address and may send it to another table, which
the page takes on its next beat. What these tests hold the code to: the beat
stores the page's line for three minutes and answers; a move is delivered once
and only once; the move refuses a table somebody holds with the bench's own
sentence, is the device keeper's alone, writes one journal line and shares the
PC commands' three a minute; and Redis down costs the line, never the beat.
"""

import json
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select, text

from core.netpolicy import STATION_OFF_LAN_DETAIL
from core.redis_client import redis_client
from core.security import create_kiosk_token
from core.serials import mint_serial
from core.timeutils import now_kyiv, start_of_day_kyiv
from database.models import (
    AdminActionLog,
    BatteryConfig,
    BatteryUnit,
    PrintAgent,
    ScanRefusal,
    StageEvent,
    Workplace,
    WorkplaceBinding,
)
from services import device_admin, station_pages
from services import print_agent_service as agents

pytestmark = pytest.mark.db

DEVICES = "/api/v1/admin/devices"
KIOSK_PASSWORD = "пк-тест"
PAGE = "0a1b2c3d4e5f6a7b"
OTHER_PAGE = "f7e6d5c4b3a29180"
# What `client_ip` reads from the test transport.
HERE = "127.0.0.1"
# «СК-29»: the kiosk identity every test beat comes under -- a move is
# addressed to it, so the cookie must be the same device's across beats.
TID = "pcbeat-tid-0001"


def beat_url(code: str) -> str:
    return f"/api/v1/production/station/{code}/pc-beat"


def station() -> dict:
    return {"Cookie": f"kiosk_token={create_kiosk_token(tid=TID)}"}


@pytest.fixture(autouse=True)
def kiosk_password(monkeypatch):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)


@pytest.fixture(autouse=True)
async def nothing_is_carried_between_tests():
    async def wipe():
        for pattern in ("pc:*", "rl:pc_beat*", "rl:station_command*", "rl:printer_admin*"):
            async for key in redis_client.scan_iter(pattern):
                await redis_client.delete(key)
        async for key in redis_client.scan_iter("rl:devices_read*"):
            await redis_client.delete(key)

    await wipe()
    yield
    await wipe()


async def a_table(db, code: str, label: str, *, active: bool = True) -> Workplace:
    table = Workplace(code=code, station_kind="assembly", label_uk=label, is_active=active)
    db.add(table)
    await db.flush()
    return table


async def a_pc(db, address: str | None = HERE, hostname: str = "station-7") -> PrintAgent:
    now = datetime.now(UTC)
    agent = PrintAgent(
        label_uk="",
        hostname=hostname,
        registered_at=now,
        registered_by_name="Тест Директор",
        key_hash=agents._hash_key(agents.new_key()),
        enrolled_at=now,
        last_seen_at=now,
        agent_version="1.1",
        address=address,
        last_report={"present": True, "device": "", "uptime_seconds": 60, "kiosk_units": []},
    )
    db.add(agent)
    await db.flush()
    return agent


async def beat(client, code: str = "pb_1", device: str = PAGE):
    return await client.post(beat_url(code), json={"device_id": device}, headers=station())


async def keeper(make_worker, auth_cookie, chat: str) -> dict:
    return auth_cookie(await make_worker(role="programmer", tg_chat_id=chat))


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


# --------------------------------------------------------------------------
# The beat
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_beat_stores_the_pages_line_for_three_minutes_and_answers(db, client):
    await a_table(db, "pb_1", "Пайка 1")

    resp = await beat(client, "PB_1")
    assert resp.status_code == 200
    assert resp.json()["data"] == {"command": None, "kiosk_id": TID}

    line = json.loads(await redis_client.get(f"pc:{PAGE}"))
    assert (line["code"], line["address"]) == ("pb_1", HERE), "the code as the server stores it"
    assert await redis_client.get(f"pc:addr:{HERE}") == PAGE
    ttl = await redis_client.ttl(f"pc:{PAGE}")
    assert station_pages.PAGE_TTL_SECONDS - 5 <= ttl <= station_pages.PAGE_TTL_SECONDS
    assert 0 < await redis_client.ttl(f"pc:addr:{HERE}") <= station_pages.PAGE_TTL_SECONDS


@pytest.mark.asyncio
async def test_a_beat_needs_a_real_table_a_sane_id_and_the_kiosk_cookie(db, client):
    await a_table(db, "pb_1", "Пайка 1")
    assert (await beat(client, "pb_404")).status_code == 404
    assert (await beat(client, device="bad id with spaces")).status_code == 422
    assert (await beat(client, device="has:colon:1")).status_code == 422
    locked = await client.post(beat_url("pb_1"), json={"device_id": PAGE})
    assert locked.status_code == 401


@pytest.mark.asyncio
async def test_a_move_is_delivered_once_and_the_line_says_moving_until_the_next_beat(db, client):
    await a_table(db, "pb_1", "Пайка 1")
    await beat(client)
    await station_pages.send_move(PAGE, "pb_2", TID)

    first = await beat(client)
    assert first.json()["data"] == {"command": {"move_to": "pb_2"}, "kiosk_id": TID}
    assert json.loads(await redis_client.get(f"pc:{PAGE}"))["moving_to"] == "pb_2"

    second = await beat(client)
    assert second.json()["data"] == {"command": None, "kiosk_id": TID}, "never delivered twice"
    assert "moving_to" not in json.loads(await redis_client.get(f"pc:{PAGE}"))


@pytest.mark.asyncio
async def test_redis_down_costs_the_line_never_the_beat(db, client, monkeypatch):
    await a_table(db, "pb_1", "Пайка 1")

    def broken(*_args, **_kwargs):
        raise ConnectionError("redis is down")

    monkeypatch.setattr(station_pages.redis_client, "pipeline", broken)
    resp = await beat(client)
    assert resp.status_code == 200
    assert resp.json()["data"] == {"command": None, "kiosk_id": TID}
    monkeypatch.undo()


@pytest.mark.asyncio
async def test_the_pc_beat_has_its_own_rate_class_per_page(db, client):
    await a_table(db, "pb_1", "Пайка 1")
    for _ in range(60):
        assert (await beat(client)).status_code == 200
    assert (await beat(client)).status_code == 429
    assert (await beat(client, device=OTHER_PAGE)).status_code == 200, "per page, not per address"


# --------------------------------------------------------------------------
# «Пристрої»
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_page_lists_each_pcs_table_and_the_pages_no_pc_claims(
    db, client, make_worker, auth_cookie
):
    headers = await keeper(make_worker, auth_cookie, "3530001")
    await a_table(db, "pb_1", "Пайка 1")
    await a_table(db, "pb_2", "Пайка 2")
    await a_table(db, "pb_off", "Вимкнений", active=False)
    agent = await a_pc(db)
    lonely = await a_pc(db, address="192.168.0.77", hostname="station-8")
    await beat(client, "pb_1")
    # A page from an address no PC row holds.
    await redis_client.set(
        f"pc:{OTHER_PAGE}",
        json.dumps(
            {"code": "pb_2", "address": "192.168.0.99", "seen_at": datetime.now(UTC).isoformat()}
        ),
        ex=180,
    )

    data = (await client.get(DEVICES, headers=headers)).json()["data"]
    by_id = {pc["agent_id"]: pc for pc in data["pcs"]}
    page = by_id[agent.id]["page"]
    assert (page["device_id"], page["code"], page["label_uk"]) == (PAGE, "pb_1", "Пайка 1")
    assert page["seconds_ago"] <= 5 and page["move_to"] is None
    assert by_id[lonely.id]["page"] is None
    assert data["pages"]["available"] is True
    assert [(p["device_id"], p["label_uk"], p["address"]) for p in data["pages"]["without_pc"]] == [
        (OTHER_PAGE, "Пайка 2", "192.168.0.99")
    ]
    codes = [t["code"] for t in data["tables"]]
    assert "pb_1" in codes and "pb_2" in codes and "pb_off" not in codes


@pytest.mark.asyncio
async def test_two_pcs_on_one_address_claim_no_page(db, client, make_worker, auth_cookie):
    headers = await keeper(make_worker, auth_cookie, "3530002")
    await a_table(db, "pb_1", "Пайка 1")
    await a_pc(db)
    await a_pc(db, hostname="station-9")
    await beat(client)

    data = (await client.get(DEVICES, headers=headers)).json()["data"]
    assert all(pc["page"] is None for pc in data["pcs"])
    assert [p["device_id"] for p in data["pages"]["without_pc"]] == [PAGE]


@pytest.mark.asyncio
async def test_redis_down_says_so_on_the_page(db, client, make_worker, auth_cookie, monkeypatch):
    headers = await keeper(make_worker, auth_cookie, "3530003")
    await a_pc(db)

    def broken(*_args, **_kwargs):
        raise ConnectionError("redis is down")

    monkeypatch.setattr(station_pages.redis_client, "scan_iter", broken)
    data = (await client.get(DEVICES, headers=headers)).json()["data"]
    assert data["pages"] == {"available": False, "without_pc": []}
    assert data["pcs"][0]["page"] is None
    # Undone here, before the autouse wipe reads Redis again.
    monkeypatch.undo()


# --------------------------------------------------------------------------
# The move
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_move_writes_the_command_and_one_journal_line(
    db, client, make_worker, auth_cookie
):
    headers = await keeper(make_worker, auth_cookie, "3530004")
    await a_table(db, "pb_1", "Пайка 1")
    await a_table(db, "pb_2", "Пайка 2")
    agent = await a_pc(db)
    await beat(client)

    resp = await client.post(
        f"{DEVICES}/agents/{agent.id}/move",
        json={"to_code": "pb_2", "kiosk_id": TID},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"] == {"device_id": PAGE, "move_to": "pb_2"}
    assert json.loads(await redis_client.get(f"pc:{PAGE}:command")) == {
        "move_to": "pb_2",
        "kid": TID,
    }
    assert await journal(db) == ["Переніс ПК «station-7» зі столу «Пайка 1» на стіл «Пайка 2»"]

    pending = (await client.get(DEVICES, headers=headers)).json()["data"]["pcs"][0]["page"]
    assert (pending["move_to"], pending["move_to_label"]) == ("pb_2", "Пайка 2")
    assert (await beat(client)).json()["data"] == {
        "command": {"move_to": "pb_2"},
        "kiosk_id": TID,
    }


@pytest.mark.asyncio
async def test_a_page_without_a_pc_row_moves_all_the_same(db, client, make_worker, auth_cookie):
    headers = await keeper(make_worker, auth_cookie, "3530005")
    await a_table(db, "pb_1", "Пайка 1")
    await a_table(db, "pb_2", "Пайка 2")
    await beat(client)

    resp = await client.post(
        f"{DEVICES}/pages/{PAGE}/move", json={"to_code": "pb_2", "kiosk_id": TID}, headers=headers
    )
    assert resp.status_code == 200, resp.text
    assert await journal(db) == [f"Переніс ПК «{HERE}» зі столу «Пайка 1» на стіл «Пайка 2»"]
    gone = await client.post(
        f"{DEVICES}/pages/{OTHER_PAGE}/move",
        json={"to_code": "pb_2", "kiosk_id": TID},
        headers=headers,
    )
    assert gone.status_code == 404


@pytest.mark.asyncio
async def test_the_move_refuses_a_table_somebody_holds_with_the_benchs_sentence(
    db, client, make_worker, auth_cookie
):
    headers = await keeper(make_worker, auth_cookie, "3530006")
    await a_table(db, "pb_1", "Пайка 1")
    target = await a_table(db, "pb_2", "Пайка 2")
    agent = await a_pc(db)
    welder = await make_worker(role="worker", tg_chat_id="3530007")
    db.add(WorkplaceBinding(workplace_id=target.id, worker_id=welder.id, bound_at=now_kyiv()))
    await db.flush()
    await beat(client)

    resp = await client.post(
        f"{DEVICES}/agents/{agent.id}/move",
        json={"to_code": "pb_2", "kiosk_id": TID},
        headers=headers,
    )
    assert resp.status_code == 409
    assert resp.json()["detail"] == "Спершу звільніть стіл «Пайка 2», потім переносьте ПК."
    assert await redis_client.get(f"pc:{PAGE}:command") is None
    assert await journal(db) == []


@pytest.mark.asyncio
async def test_the_move_refuses_to_leave_a_table_somebody_holds(
    db, client, make_worker, auth_cookie
):
    headers = await keeper(make_worker, auth_cookie, "3530008")
    source = await a_table(db, "pb_1", "Пайка 1")
    await a_table(db, "pb_2", "Пайка 2")
    agent = await a_pc(db)
    welder = await make_worker(role="worker", tg_chat_id="3530009")
    db.add(WorkplaceBinding(workplace_id=source.id, worker_id=welder.id, bound_at=now_kyiv()))
    await db.flush()
    await beat(client)

    resp = await client.post(
        f"{DEVICES}/agents/{agent.id}/move",
        json={"to_code": "pb_2", "kiosk_id": TID},
        headers=headers,
    )
    assert resp.status_code == 409
    assert resp.json()["detail"] == "Спершу звільніть стіл «Пайка 1», потім переносьте ПК."


@pytest.mark.asyncio
async def test_the_move_says_why_it_cannot_go(db, client, make_worker, auth_cookie, monkeypatch):
    headers = await keeper(make_worker, auth_cookie, "3530010")
    await a_table(db, "pb_1", "Пайка 1")
    await a_table(db, "pb_off", "Вимкнений", active=False)
    agent = await a_pc(db)
    silent = await a_pc(db, address="192.168.0.50", hostname="station-10")

    async def move(agent_id: int, to_code: str):
        # A refusal spends one of the PC's three like a move does; the
        # sentences are the subject here, not the bucket.
        await redis_client.delete(f"rl:station_command:pc:{agent_id}")
        return await client.post(
            f"{DEVICES}/agents/{agent_id}/move",
            json={"to_code": to_code, "kiosk_id": TID},
            headers=headers,
        )

    unseen = await move(silent.id, "pb_1")
    assert (unseen.status_code, unseen.json()["detail"]) == (409, station_pages.PAGE_NOT_SEEN)
    await beat(client)
    assert (await move(agent.id, "pb_1")).status_code == 422, "already there"
    assert (await move(agent.id, "pb_404")).status_code == 404
    assert (await move(agent.id, "PB 1")).status_code == 422, "not a table code"

    def broken(*_args, **_kwargs):
        raise ConnectionError("redis is down")

    monkeypatch.setattr(station_pages.redis_client, "get", broken)
    down = await move(agent.id, "pb_1")
    assert (down.status_code, down.json()["detail"]) == (409, station_pages.PAGES_UNAVAILABLE)
    monkeypatch.undo()

    # «Я-19» D2: a switched-off table is no refusal any more; the PC put on it
    # switches it on, in the move's own journal line.
    assert (await move(agent.id, "pb_off")).status_code == 200, "a switched-off table"
    on = await db.scalar(select(Workplace.is_active).where(Workplace.code == "pb_off"))
    assert on is True


@pytest.mark.asyncio
async def test_the_move_is_the_device_keepers_and_shares_the_pcs_three_a_minute(
    db, client, make_worker, auth_cookie
):
    foreman = auth_cookie(await make_worker(role="sub_admin", tg_chat_id="3530011"))
    headers = await keeper(make_worker, auth_cookie, "3530012")
    await a_table(db, "pb_1", "Пайка 1")
    await a_table(db, "pb_2", "Пайка 2")
    await a_table(db, "pb_3", "Пайка 3")
    agent = await a_pc(db)
    await beat(client)

    refused = await client.post(
        f"{DEVICES}/agents/{agent.id}/move",
        json={"to_code": "pb_2", "kiosk_id": TID},
        headers=foreman,
    )
    assert refused.status_code == 403
    # The bucket counts before the right is asked, so the refusal took one.
    for key in [k async for k in redis_client.scan_iter("rl:station_command*")]:
        await redis_client.delete(key)

    # The PC's restart and reboot count in the same three.
    for target in ("pb_2", "pb_3", "pb_2"):
        resp = await client.post(
            f"{DEVICES}/agents/{agent.id}/move",
            json={"to_code": target, "kiosk_id": TID},
            headers=headers,
        )
        assert resp.status_code == 200, resp.text
    fourth = await client.post(
        f"{DEVICES}/agents/{agent.id}/move",
        json={"to_code": "pb_3", "kiosk_id": TID},
        headers=headers,
    )
    assert fourth.status_code == 429
    reboot = await client.post(
        f"{DEVICES}/agents/{agent.id}/command", json={"kind": "reboot"}, headers=headers
    )
    assert reboot.status_code == 429


# --------------------------------------------------------------------------
# «О-4c»: a page with no table yet, seated from «Пристрої»
# --------------------------------------------------------------------------

UNSEATED_URL = "/api/v1/production/station/pc-beat"
WAN = {"X-Forwarded-For": "203.0.113.7"}


async def unseated_beat(client, device: str = PAGE, headers: dict | None = None):
    return await client.post(UNSEATED_URL, json={"device_id": device}, headers=headers or {})


@pytest.mark.asyncio
async def test_an_unseated_beat_needs_no_cookie_and_keeps_a_line_with_no_table(client):
    resp = await unseated_beat(client)
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"] == {"command": None, "kiosk_id": None}
    assert "set-cookie" not in resp.headers, "the route never mints a credential"

    line = json.loads(await redis_client.get(f"pc:{PAGE}"))
    assert (line["code"], line["address"]) == (None, HERE)
    assert await redis_client.get(f"pc:addr:{HERE}") == PAGE
    ttl = await redis_client.ttl(f"pc:{PAGE}")
    assert station_pages.PAGE_TTL_SECONDS - 5 <= ttl <= station_pages.PAGE_TTL_SECONDS


@pytest.mark.asyncio
async def test_an_unseated_beat_is_refused_off_the_factory_lan(client):
    resp = await unseated_beat(client, headers=WAN)
    assert resp.status_code == 403
    assert resp.json()["detail"] == STATION_OFF_LAN_DETAIL
    assert await redis_client.get(f"pc:{PAGE}") is None


@pytest.mark.asyncio
async def test_an_unseated_beat_answers_only_the_move_for_its_own_id(client):
    await unseated_beat(client)
    await station_pages.send_move(PAGE, "pb_2", None)

    other = await unseated_beat(client, device=OTHER_PAGE)
    nothing = {"command": None, "kiosk_id": None}
    assert other.json()["data"] == nothing, "another page's move is not answered"
    mine = await unseated_beat(client)
    assert mine.json()["data"] == {"command": {"move_to": "pb_2"}, "kiosk_id": None}
    assert (await unseated_beat(client)).json()["data"] == nothing, "once only"
    assert (await unseated_beat(client, device="has:colon:1")).status_code == 422


@pytest.mark.asyncio
async def test_the_unseated_beat_counts_per_page_in_the_pc_beat_class(client):
    for _ in range(60):
        assert (await unseated_beat(client)).status_code == 200
    assert (await unseated_beat(client)).status_code == 429
    # From another address: this one has spent its own sixty as well.
    other = await unseated_beat(client, device=OTHER_PAGE, headers=ELSEWHERE)
    assert other.status_code == 200


@pytest.mark.asyncio
async def test_devices_says_the_pc_knows_no_table_and_seats_it_at_any_active_table(
    db, client, make_worker, auth_cookie
):
    headers = await keeper(make_worker, auth_cookie, "3530013")
    await a_table(db, "pb_1", "Пайка 1")
    await a_table(db, "pb_2", "Пайка 2")
    await a_table(db, "pb_off", "Вимкнений", active=False)
    agent = await a_pc(db)
    await unseated_beat(client)

    data = (await client.get(DEVICES, headers=headers)).json()["data"]
    page = data["pcs"][0]["page"]
    assert (page["device_id"], page["code"], page["label_uk"]) == (PAGE, None, None)
    assert page["state_uk"] == station_pages.PAGE_UNSEATED == "ПК ще не знає свого столу"
    codes = [t["code"] for t in data["tables"]]
    assert "pb_1" in codes and "pb_2" in codes and "pb_off" not in codes

    resp = await client.post(
        f"{DEVICES}/agents/{agent.id}/move",
        json={"to_code": "pb_1", "kiosk_id": None},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    assert json.loads(await redis_client.get(f"pc:{PAGE}:command")) == {
        "move_to": "pb_1",
        "kid": None,
    }
    assert await journal(db) == ["Поставив ПК «station-7» за стіл «Пайка 1» (ПК ще не знав столу)"]
    assert (await unseated_beat(client)).json()["data"] == {
        "command": {"move_to": "pb_1"},
        "kiosk_id": None,
    }


@pytest.mark.asyncio
async def test_an_unseated_page_without_a_pc_row_is_listed_and_still_refuses_a_held_table(
    db, client, make_worker, auth_cookie
):
    headers = await keeper(make_worker, auth_cookie, "3530014")
    target = await a_table(db, "pb_1", "Пайка 1")
    welder = await make_worker(role="worker", tg_chat_id="3530015")
    db.add(WorkplaceBinding(workplace_id=target.id, worker_id=welder.id, bound_at=now_kyiv()))
    await db.flush()
    await unseated_beat(client)

    data = (await client.get(DEVICES, headers=headers)).json()["data"]
    assert [(p["device_id"], p["code"], p["state_uk"]) for p in data["pages"]["without_pc"]] == [
        (PAGE, None, station_pages.PAGE_UNSEATED)
    ]
    resp = await client.post(
        f"{DEVICES}/pages/{PAGE}/move", json={"to_code": "pb_1", "kiosk_id": None}, headers=headers
    )
    assert resp.status_code == 409
    assert resp.json()["detail"] == "Спершу звільніть стіл «Пайка 1», потім переносьте ПК."


# The security review of 24.10.2026: the cookie-less beat proves nothing but an id.

ELSEWHERE = {"X-Forwarded-For": "192.168.0.50"}


@pytest.mark.asyncio
async def test_the_unseated_beat_has_a_ceiling_per_address_whatever_ids_it_mints(client):
    for i in range(60):
        resp = await unseated_beat(client, device=f"minted{i:010d}")
        assert resp.status_code == 200, resp.text
    assert (await unseated_beat(client, device="minted9999999999")).status_code == 429
    elsewhere = await unseated_beat(client, device="minted8888888888", headers=ELSEWHERE)
    assert elsewhere.status_code == 200, "per address, not for the whole LAN"


@pytest.mark.asyncio
async def test_a_table_beat_is_not_counted_against_the_unseated_ceiling(db, client):
    await a_table(db, "pb_1", "Пайка 1")
    for i in range(60):
        assert (await beat(client, device=f"seated{i:010d}")).status_code == 200
    assert (await unseated_beat(client)).status_code == 200


@pytest.mark.asyncio
async def test_a_beat_from_another_address_leaves_a_seated_page_and_its_move_alone(db, client):
    await a_table(db, "pb_1", "Пайка 1")
    await beat(client)
    await station_pages.send_move(PAGE, "pb_2", TID)

    resp = await unseated_beat(client, headers=ELSEWHERE)
    assert resp.status_code == 200
    assert resp.json()["data"] == {}, "nothing to tell the caller"

    line = json.loads(await redis_client.get(f"pc:{PAGE}"))
    assert (line["code"], line["address"]) == ("pb_1", HERE)
    assert json.loads(await redis_client.get(f"pc:{PAGE}:command")) == {
        "move_to": "pb_2",
        "kid": TID,
    }
    assert await redis_client.get("pc:addr:192.168.0.50") is None


@pytest.mark.asyncio
async def test_a_seated_page_that_fell_back_to_the_bare_station_gets_its_move(db, client):
    await a_table(db, "pb_1", "Пайка 1")
    await beat(client)
    await station_pages.send_move(PAGE, "pb_2", TID)

    # The page's kiosk cookie goes with it to the bare `/station` («СК-29»).
    resp = await unseated_beat(client, headers=station())
    assert resp.json()["data"] == {"command": {"move_to": "pb_2"}, "kiosk_id": TID}
    line = json.loads(await redis_client.get(f"pc:{PAGE}"))
    assert (line["code"], line["address"], line["moving_to"]) == (None, HERE, "pb_2")


@pytest.mark.asyncio
async def test_a_fresh_id_beats_from_any_lan_address(client):
    resp = await unseated_beat(client, device=OTHER_PAGE, headers=ELSEWHERE)
    assert resp.json()["data"] == {"command": None, "kiosk_id": None}
    line = json.loads(await redis_client.get(f"pc:{OTHER_PAGE}"))
    assert (line["code"], line["address"]) == (None, "192.168.0.50")


# --------------------------------------------------------------------------
# «СК-26b»: a seated table that scans nothing
# --------------------------------------------------------------------------

QUIET_DAY = date(2026, 9, 7)


def at_noon(minutes: int) -> datetime:
    """A moment `minutes` after noon of a fixed past Kyiv day -- no calendar time bomb."""
    return start_of_day_kyiv(QUIET_DAY) + timedelta(hours=12, minutes=minutes)


async def a_scan(db, table: Workplace, when: datetime, stage: str = "soldered") -> None:
    card = BatteryConfig(name=f"PRO-QUIET-{when.timestamp():.0f}-{stage}", norm=1)
    db.add(card)
    await db.flush()
    n = (await db.execute(text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
    unit = BatteryUnit(serial=mint_serial(n), battery_id=card.id, current_stage="soldered")
    db.add(unit)
    await db.flush()
    db.add(
        StageEvent(
            unit_id=unit.id, stage=stage, workplace_id=table.id, scanned_at=when, source="station"
        )
    )
    await db.flush()


def a_refusal(table: Workplace, when: datetime) -> ScanRefusal:
    return ScanRefusal(
        at=when,
        workplace_id=table.id,
        workplace_code=table.code,
        route="scan",
        reason="duplicate",
        detail="Цей виріб уже відскановано.",
    )


@pytest.mark.asyncio
async def test_quiet_runs_from_the_later_of_the_last_scan_and_the_seat(db, make_worker):
    seated = await a_table(db, "pq_1", "Пайка 1")
    fresh = await a_table(db, "pq_2", "Пайка 2")
    silent = await a_table(db, "pq_3", "Пайка 3")
    free = await a_table(db, "pq_4", "Пайка 4")
    for i, table, bound in ((1, seated, -120), (2, fresh, -10), (3, silent, -50)):
        person = await make_worker(role="worker", tg_chat_id=f"353010{i}")
        db.add(
            WorkplaceBinding(workplace_id=table.id, worker_id=person.id, bound_at=at_noon(bound))
        )
    # Pq_1: an accepted scan an hour ago, a refused one 20 minutes ago -- the refusal is
    # the table answering too. Pq_2: a scan before the person sat down does not count.
    await a_scan(db, seated, at_noon(-60))
    db.add(a_refusal(seated, at_noon(-20)))
    await a_scan(db, fresh, at_noon(-90))
    # A reprint is the label's, and yesterday's scan is not today's.
    await a_scan(db, silent, at_noon(-5), stage="reprint")
    await a_scan(db, silent, at_noon(-24 * 60))
    await a_scan(db, free, at_noon(-30))
    await db.flush()

    quiet = await device_admin._scan_quiet(
        db, {"pq_1", "pq_2", "pq_3", "pq_4", "pq_none"}, at_noon(0)
    )

    assert quiet["pq_1"]["seated"] is True and quiet["pq_1"]["quiet_minutes"] == 20
    assert quiet["pq_1"]["last_scan_at"] == at_noon(-20)
    assert quiet["pq_2"]["quiet_minutes"] == 10
    assert quiet["pq_3"]["last_scan_at"] is None and quiet["pq_3"]["quiet_minutes"] == 50
    assert quiet["pq_4"] == {
        "seated": False,
        "seated_since": None,
        "last_scan_at": at_noon(-30),
        "quiet_minutes": None,
    }
    assert "pq_none" not in quiet


@pytest.mark.asyncio
async def test_devices_carries_the_seat_and_the_quiet_on_every_page_line(
    db, client, make_worker, auth_cookie
):
    headers = await keeper(make_worker, auth_cookie, "3530110")
    held = await a_table(db, "pb_1", "Пайка 1")
    await a_table(db, "pb_2", "Пайка 2")
    agent = await a_pc(db)
    welder = await make_worker(role="worker", tg_chat_id="3530111")
    db.add(WorkplaceBinding(workplace_id=held.id, worker_id=welder.id, bound_at=now_kyiv()))
    await db.flush()
    await beat(client, "pb_1")
    await redis_client.set(
        f"pc:{OTHER_PAGE}",
        json.dumps(
            {"code": "pb_2", "address": "192.168.0.99", "seen_at": datetime.now(UTC).isoformat()}
        ),
        ex=180,
    )

    data = (await client.get(DEVICES, headers=headers)).json()["data"]
    page = {pc["agent_id"]: pc for pc in data["pcs"]}[agent.id]["page"]
    assert page["seated"] is True and page["last_scan_at"] is None
    assert page["quiet_minutes"] == 0 and page["seated_since"] is not None
    [loose] = data["pages"]["without_pc"]
    assert (loose["seated"], loose["quiet_minutes"], loose["last_scan_at"]) == (False, None, None)


@pytest.mark.asyncio
async def test_a_beat_carries_the_outbox_and_the_clock_drift_to_the_line(db, client):
    """«СК-20»: «Пристрої» says how many scans a page still holds and how far its clock is."""
    await a_table(db, "pb_1", "Пайка 1")

    resp = await client.post(
        beat_url("pb_1"),
        json={"device_id": PAGE, "outbox": 3, "clock_drift_seconds": -240},
        headers=station(),
    )

    assert resp.status_code == 200
    line = json.loads(await redis_client.get(f"pc:{PAGE}"))
    assert (line["outbox"], line["clock_drift_seconds"]) == (3, -240)
    page = (await station_pages.read_pages()).by_id[PAGE]
    shown = station_pages.page_dict(page, {"pb_1": "Пайка 1"})
    assert (shown["outbox"], shown["clock_drift_seconds"]) == (3, -240)


@pytest.mark.asyncio
async def test_a_beat_carries_the_storage_answer_and_a_page_that_has_not_said_reads_none(
    db, client
):
    """«СК-56», P-236a D3: «Пристрої» says «сховище: постійне / звичайне» for the page."""
    await a_table(db, "pb_1", "Пайка 1")

    await beat(client)
    page = (await station_pages.read_pages()).by_id[PAGE]
    assert station_pages.page_dict(page, {})["storage_persisted"] is None
    assert "storage_persisted" not in json.loads(await redis_client.get(f"pc:{PAGE}"))

    resp = await client.post(
        beat_url("pb_1"), json={"device_id": PAGE, "storage_persisted": False}, headers=station()
    )
    assert resp.status_code == 200
    page = (await station_pages.read_pages()).by_id[PAGE]
    assert station_pages.page_dict(page, {})["storage_persisted"] is False


@pytest.mark.asyncio
async def test_a_beat_without_them_and_a_strange_count_cost_nothing(db, client):
    await a_table(db, "pb_1", "Пайка 1")

    await beat(client)
    plain = json.loads(await redis_client.get(f"pc:{PAGE}"))
    resp = await client.post(
        beat_url("pb_1"), json={"device_id": PAGE, "outbox": -7}, headers=station()
    )

    assert "outbox" not in plain and "clock_drift_seconds" not in plain
    assert resp.status_code == 200
    page = (await station_pages.read_pages()).by_id[PAGE]
    assert (page.outbox, page.clock_drift_seconds) == (0, 0)
