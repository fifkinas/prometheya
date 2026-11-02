"""
A move or «Закріпити» goes to the kiosk identity the admin saw («СК-29», 01.11.2026).

Plan P-51, card «В-71» ★ a, the security reviews of «СК-28» (`6a23c88a`).
The command `pc:<device_id>:command` was addressed to the page's own id --
random, minted by the page, printed on «Пристрої» -- and taken by a blind
GETDEL. Any holder of a valid kiosk cookie on the LAN who knew a PC's id and
beat under it within a minute of the admin's press took the command, and the
beat that takes a move re-mints its cookie bound to the move's table. What
would go wrong without each rule:

- the line would not say which cookie beats under the id, so the admin could
  not tell the PC from an impostor, and the command could name nobody;
- a beat under another identity would take the command (and the bond);
- a check in two trips (GET, then DEL) would hand one command to two beats;
- a press made on a row that changed since it was read would be addressed
  to whatever device beats there now;
- a command written before the rule would never be delivered.
"""

import asyncio
import json
import logging

import pytest
from sqlalchemy import select

from core.errors import ValidationError
from core.redis_client import redis_client
from core.security import create_kiosk_token, kiosk_device_id, kiosk_table
from core.timeutils import now_kyiv
from database.models import AdminActionLog, Workplace
from services import device_admin, station_pages

pytestmark = pytest.mark.db

KIOSK_PASSWORD = "адресат-команди"
DEVICES = "/api/v1/admin/devices"
UNSEATED_URL = "/api/v1/production/station/pc-beat"
PAGE = "addr1234abcd5678"
HERE = "127.0.0.1"
A = "aaaa11-kiosk-01"
B = "bbbb22-kiosk-02"


@pytest.fixture(autouse=True)
def kiosk_password(monkeypatch):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)


@pytest.fixture(autouse=True)
async def clean_keys():
    async def wipe() -> None:
        for pattern in ("pc:*", "rl:pc_beat*", "rl:station_command*", "rl:printer_admin*"):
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


def cookie(tid: str, table: str | None = None) -> dict:
    return {"Cookie": f"kiosk_token={create_kiosk_token(tid=tid, table=table)}"}


async def beat(client, code: str, headers: dict):
    return await client.post(
        f"/api/v1/production/station/{code}/pc-beat", json={"device_id": PAGE}, headers=headers
    )


async def command() -> dict | None:
    raw = await redis_client.get(station_pages.command_key(PAGE))
    return json.loads(raw) if raw else None


# --------------------------------------------------------------------------
# The line knows the cookie
# --------------------------------------------------------------------------


async def test_the_line_carries_the_kiosk_identity_and_the_panel_draws_it(db, client):
    table = await a_table(db, "ca_1", "Зварка адресата")
    resp = await beat(client, table.code, cookie(A))
    assert resp.status_code == 200, resp.text

    line = json.loads(await redis_client.get(f"pc:{PAGE}"))
    assert line["kid"] == A
    page = await station_pages.load_page(PAGE)
    assert page is not None and page.kiosk_id == A
    assert station_pages.page_dict(page, {}, now_kyiv())["kiosk_id"] == A


async def test_the_beat_answers_its_own_kiosk_identity_on_both_routes(db, client):
    table = await a_table(db, "ca_2", "Зварка відповіді")
    seated = await beat(client, table.code, cookie(A))
    assert seated.json()["data"] == {"command": None, "kiosk_id": A}

    bare = await client.post(UNSEATED_URL, json={"device_id": PAGE}, headers=cookie(A))
    assert bare.json()["data"] == {"command": None, "kiosk_id": A}
    none = await client.post(UNSEATED_URL, json={"device_id": "nocookie12345678"})
    assert none.json()["data"] == {"command": None, "kiosk_id": None}


async def test_a_changed_identity_repaints_the_panel(monkeypatch):
    calls: list[int] = []

    async def counted() -> None:
        calls.append(1)

    monkeypatch.setattr(station_pages, "_repaint", counted)
    await station_pages.record_beat(PAGE, "ca_3", HERE, kid=A)
    calls.clear()
    await station_pages.record_beat(PAGE, "ca_3", HERE, kid=A)
    assert calls == [], "the same line, nothing to repaint"
    await station_pages.record_beat(PAGE, "ca_3", HERE, kid=B)
    assert calls == [1], "another device beats under the id: the row must say so"


# --------------------------------------------------------------------------
# The command is addressed
# --------------------------------------------------------------------------


async def test_a_command_for_a_is_taken_by_a_and_the_cookie_is_rebound(db, client):
    here = await a_table(db, "ca_4", "Стіл звідки")
    there = await a_table(db, "ca_5", "Стіл куди")
    await station_pages.send_move(PAGE, there.code, A)
    assert await command() == {"move_to": there.code, "kid": A}

    resp = await beat(client, here.code, cookie(A, here.code))

    assert resp.json()["data"] == {"command": {"move_to": there.code}, "kiosk_id": A}
    fresh = resp.cookies.get("kiosk_token")
    assert (kiosk_device_id(fresh), kiosk_table(fresh)) == (A, there.code)
    assert await command() is None, "taken once"


async def test_a_beat_under_another_identity_leaves_the_command_and_gets_none(db, client, caplog):
    here = await a_table(db, "ca_6", "Стіл ПК")
    there = await a_table(db, "ca_7", "Стіл цілі")
    await station_pages.send_move(PAGE, there.code, A)

    with caplog.at_level(logging.WARNING, logger="prometheya"):
        resp = await beat(client, here.code, cookie(B, here.code))

    assert resp.json()["data"] == {"command": None, "kiosk_id": B}
    assert "set-cookie" not in resp.headers, "no re-mint without a delivered command"
    assert await command() == {"move_to": there.code, "kid": A}, "left for its addressee"
    said = f"command for page addr12 at {there.code} is addressed to kiosk aaaa11, a beat came from bbbb22"
    assert f"[ПРИСТРОЇ] {said}" in [
        r.getMessage() for r in caplog.records if r.levelno == logging.WARNING
    ]
    line = json.loads(await redis_client.get(f"pc:{PAGE}"))
    assert "moving_to" not in line

    # The addressee still gets it.
    taken = await beat(client, here.code, cookie(A, here.code))
    assert taken.json()["data"]["command"] == {"move_to": there.code}


async def test_a_command_for_no_cookie_is_not_taken_by_a_cookie(db, client):
    await station_pages.send_move(PAGE, "ca_8", None)
    resp = await client.post(UNSEATED_URL, json={"device_id": PAGE}, headers=cookie(B))
    assert resp.json()["data"]["command"] is None
    assert await command() == {"move_to": "ca_8", "kid": None}

    bare = await client.post(UNSEATED_URL, json={"device_id": PAGE})
    assert bare.json()["data"]["command"] == {"move_to": "ca_8"}


async def test_a_command_with_no_addressee_is_handed_to_no_beat(db, client):
    """«В-76»: written before the rule, it addresses nobody, and it does not linger."""
    table = await a_table(db, "ca_9", "Стіл старої команди")
    await redis_client.set(
        station_pages.command_key(PAGE), json.dumps({"move_to": "ca_10"}), ex=180
    )
    resp = await beat(client, table.code, cookie(B))
    assert resp.json()["data"] == {"command": None, "kiosk_id": B}
    assert await command() is None


# --------------------------------------------------------------------------
# The admin binds what they saw
# --------------------------------------------------------------------------


async def test_move_page_with_a_stale_identity_is_refused_and_writes_nothing(db, make_worker):
    actor = await make_worker(role="programmer", tg_chat_id="3529101")
    await a_table(db, "ca_11", "Стіл ПК")
    await a_table(db, "ca_12", "Стіл цілі")
    await station_pages.record_beat(PAGE, "ca_11", HERE, kid=B)

    with pytest.raises(ValidationError) as refused:
        await device_admin.move_page(db, PAGE, "ca_12", actor, kiosk_id=A)
    assert str(refused.value.detail) == device_admin.PAGE_CHANGED
    assert await command() is None

    # An explicit null is a statement too: the admin saw a page with no cookie.
    with pytest.raises(ValidationError):
        await device_admin.move_page(db, PAGE, "ca_12", actor, kiosk_id=None)
    assert await command() is None


async def test_bind_page_with_a_stale_table_is_refused_and_writes_nothing(db, make_worker):
    actor = await make_worker(role="programmer", tg_chat_id="3529102")
    await a_table(db, "ca_13", "Стіл тепер")
    await station_pages.record_beat(PAGE, "ca_13", HERE, kid=A)

    with pytest.raises(ValidationError) as refused:
        await device_admin.bind_page(db, PAGE, actor, kiosk_id=A, code="ca_14")
    assert str(refused.value.detail) == device_admin.PAGE_CHANGED
    with pytest.raises(ValidationError):
        await device_admin.bind_page(db, PAGE, actor, kiosk_id=B, code="ca_13")
    assert await command() is None


async def test_a_press_that_names_no_identity_is_refused_and_writes_nothing(db, make_worker):
    """«В-76»: a tab from before «СК-29» reads the sentence and refreshes."""
    actor = await make_worker(role="programmer", tg_chat_id="3529103")
    await a_table(db, "ca_15", "Стіл ПК")
    await a_table(db, "ca_16", "Стіл цілі")
    await station_pages.record_beat(PAGE, "ca_15", HERE, kid=A)

    with pytest.raises(ValidationError) as moved:
        await device_admin.move_page(db, PAGE, "ca_16", actor)
    assert str(moved.value.detail) == device_admin.PAGE_STALE
    assert await command() is None

    with pytest.raises(ValidationError) as bound:
        await device_admin.bind_page(db, PAGE, actor)
    assert str(bound.value.detail) == device_admin.PAGE_STALE
    assert await command() is None


async def test_a_line_no_beat_has_stamped_says_the_sentence_rather_than_failing_silently(
    db, make_worker
):
    """«В-76»: a page line written before beats carried an identity.

    `kiosk_id` reads None there, so the row says «без кука» and a press with an
    explicit null used to pass. The command then waited for a beat with no cookie
    that never came, and expired with nobody told. The next beat stamps the line.
    """
    actor = await make_worker(role="programmer", tg_chat_id="3529105")
    await a_table(db, "ca_19", "Стіл ПК")
    await a_table(db, "ca_20", "Стіл цілі")
    await redis_client.set(
        station_pages.page_key(PAGE),
        json.dumps({"code": "ca_19", "address": HERE, "seen_at": now_kyiv().isoformat()}),
        ex=180,
    )

    with pytest.raises(ValidationError) as refused:
        await device_admin.move_page(db, PAGE, "ca_20", actor, kiosk_id=None)
    assert str(refused.value.detail) == device_admin.PAGE_STALE
    assert await command() is None

    await station_pages.record_beat(PAGE, "ca_19", HERE, kid=A)
    await device_admin.move_page(db, PAGE, "ca_20", actor, kiosk_id=A)
    assert await command() == {"move_to": "ca_20", "kid": A}


async def test_a_page_with_no_cookie_is_still_moved_by_an_explicit_null(db, make_worker):
    actor = await make_worker(role="programmer", tg_chat_id="3529106")
    await a_table(db, "ca_21", "Стіл ПК")
    await a_table(db, "ca_22", "Стіл цілі")
    await station_pages.record_beat(PAGE, "ca_21", HERE, kid=None)

    await device_admin.move_page(db, PAGE, "ca_22", actor, kiosk_id=None)
    assert await command() == {"move_to": "ca_22", "kid": None}


async def test_the_panels_route_refuses_a_body_without_the_field(
    db, client, make_worker, auth_cookie
):
    headers = auth_cookie(await make_worker(role="programmer", tg_chat_id="3529107"))
    await a_table(db, "ca_23", "Стіл рядка")
    await a_table(db, "ca_24", "Стіл переносу")
    await db.commit()
    await station_pages.record_beat(PAGE, "ca_23", HERE, kid=A)

    moved = await client.post(
        f"{DEVICES}/pages/{PAGE}/move", json={"to_code": "ca_24"}, headers=headers
    )
    assert moved.status_code == 422
    assert moved.json()["detail"] == device_admin.PAGE_STALE

    bound = await client.post(f"{DEVICES}/pages/{PAGE}/bind", headers=headers)
    assert bound.status_code == 422
    assert bound.json()["detail"] == device_admin.PAGE_STALE
    assert await command() is None


async def test_the_panels_routes_take_what_the_row_showed(db, client, make_worker, auth_cookie):
    headers = auth_cookie(await make_worker(role="programmer", tg_chat_id="3529104"))
    await a_table(db, "ca_17", "Стіл рядка")
    await a_table(db, "ca_18", "Стіл переносу")
    await db.commit()
    await station_pages.record_beat(PAGE, "ca_17", HERE, kid=A)

    stale = await client.post(
        f"{DEVICES}/pages/{PAGE}/bind", json={"kiosk_id": B, "code": "ca_17"}, headers=headers
    )
    assert stale.status_code == 422
    assert stale.json()["detail"] == device_admin.PAGE_CHANGED
    moved = await client.post(
        f"{DEVICES}/pages/{PAGE}/move",
        json={"to_code": "ca_18", "kiosk_id": None},
        headers=headers,
    )
    assert moved.status_code == 422, "the row said «без кука», a cookie beats there now"
    assert await command() is None

    bound = await client.post(
        f"{DEVICES}/pages/{PAGE}/bind", json={"kiosk_id": A, "code": "ca_17"}, headers=headers
    )
    assert bound.status_code == 200, bound.text
    assert await command() == {"move_to": "ca_17", "kid": A}
    lines = (
        await db.execute(
            select(AdminActionLog.description).where(AdminActionLog.action_type == "Пристрої")
        )
    ).scalars()
    assert f"Закріпив ПК «{HERE}» за столом «Стіл рядка»" in list(lines)


async def test_two_beats_at_once_take_one_command_once():
    """The take is one Lua step: two beats under the addressee never both get it."""
    await station_pages.send_move(PAGE, "ca_19", A)
    first, second = await asyncio.gather(
        station_pages.record_beat(PAGE, "ca_20", HERE, kid=A),
        station_pages.record_beat(PAGE, "ca_20", HERE, kid=A),
    )
    assert sorted(str(r["command"]) for r in (first, second)) == [
        "None",
        "{'move_to': 'ca_19'}",
    ]
