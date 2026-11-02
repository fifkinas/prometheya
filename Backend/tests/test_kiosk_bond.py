"""
The kiosk cookie is bound to the table the password was typed at («СК-28», 31.10.2026).

Plan P-49, card «В-69» ★ a, the automated review of «СК-27» (`4fbd75d6`,
MEDIUM): «СК-27» believes a backdated bench time only from a `tid` the table
saw before the silence, but the table a beat names is the page's own word --
so a holder of any kiosk cookie on the LAN could beat for table X ahead of an
outage, become first-seen there, and backdate into X's next gap. The bond is
the server's: the lock card at a station mints the cookie with `tbl` = that
table, a move from «Пристрої» re-mints it for the new one, and
«Закріпити за столом» re-mints it where the page already stands. What would
go wrong without each rule:

- a cookie unlocked at one table would be first-seen at another by beating
  for it, and would backdate there;
- the wall tablet's or a legacy cookie (no `tbl`) would still be trusted
  anywhere;
- a move from «Пристрої» would leave the cookie bound to the table it left,
  and the PC would lose its bench time at the table it was sent to -- or a
  legacy device would lose its identity, and with it its QR sessions;
- a PC minted before «СК-28» could not be bound without somebody walking to
  it with the password;
- a `tbl` claim the server never signed would be believed.
"""

import contextlib
import json
import uuid
from datetime import timedelta

import jwt
import pytest
import pytest_asyncio
from sqlalchemy import select

from api.routers.production import bench_tid
from core.errors import ValidationError
from core.redis_client import redis_client
from core.security import (
    ALGORITHM,
    create_access_token,
    create_kiosk_token,
    kiosk_device_id,
    kiosk_password_fingerprint,
    kiosk_table,
)
from core.timeutils import now_kyiv
from database.models import AdminActionLog, Workplace
from services import device_admin, station_pages

pytestmark = pytest.mark.db

KIOSK_PASSWORD = "стіл-закріплено"
UNLOCK = "/api/v1/auth/kiosk-unlock"
DEVICES = "/api/v1/admin/devices"
PAGE = "b0nd1234abcd5678"
HERE = "127.0.0.1"


@pytest.fixture(autouse=True)
def kiosk_password(monkeypatch):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)


@pytest_asyncio.fixture(autouse=True)
async def clean_keys():
    async def wipe() -> None:
        with contextlib.suppress(RuntimeError):
            await redis_client.connection_pool.disconnect()
        for pattern in (
            "rl:kiosk_unlock:*",
            "rl:pc_beat*",
            "rl:station_command*",
            "rl:printer_admin*",
            "pc:*",
            "station:lastbeat:bd_*",
            "station:gaps:bd_*",
            "station:declared:bd_*",
            "station:seen:bd_*",
        ):
            async for key in redis_client.scan_iter(pattern):
                await redis_client.delete(key)

    await wipe()
    yield
    await wipe()


async def a_table(db, label: str = "Стіл закріплення") -> Workplace:
    table = Workplace(code=f"bd_{uuid.uuid4().hex[:10]}", station_kind="welding", label_uk=label)
    db.add(table)
    await db.flush()
    return table


def cookie(token: str) -> dict:
    return {"Cookie": f"kiosk_token={token}"}


def legacy_token() -> str:
    """A kiosk cookie minted before `tid` (and so before `tbl`) existed."""
    return create_access_token(
        {"sub": "kiosk", "typ": "kiosk", "kiosk_ver": kiosk_password_fingerprint()},
        expires_delta=timedelta(hours=1),
    )


async def unlock_lines(db) -> list[str]:
    rows = await db.execute(
        select(AdminActionLog.description)
        .where(AdminActionLog.action_type == "Планшет")
        .order_by(AdminActionLog.id)
    )
    return list(rows.scalars())


async def beat(client, table: Workplace, token: str, **body):
    return await client.post(
        f"/api/v1/production/station/{table.code}/pc-beat",
        json={"device_id": PAGE, **body},
        headers=cookie(token),
    )


# --------------------------------------------------------------------------
# The lock card binds
# --------------------------------------------------------------------------


async def test_the_lock_card_at_a_table_binds_the_cookie_and_the_journal_names_it(client, db):
    table = await a_table(db, "Зварка закріплена")
    await db.commit()

    resp = await client.post(
        UNLOCK, json={"password": KIOSK_PASSWORD, "code": f"  {table.code.upper()} "}
    )

    assert resp.status_code == 200, resp.text
    token = resp.cookies.get("kiosk_token")
    assert kiosk_table(token) == table.code
    tid = kiosk_device_id(token)
    assert (await unlock_lines(db))[-1] == (
        f"Екран QR розблоковано на столі «Зварка закріплена» (пристрій {tid})."
    )


async def test_the_wall_tablets_unlock_sends_no_code_and_stays_unbound(client, db):
    resp = await client.post(UNLOCK, json={"password": KIOSK_PASSWORD})

    assert resp.status_code == 200, resp.text
    token = resp.cookies.get("kiosk_token")
    assert kiosk_device_id(token) is not None
    assert kiosk_table(token) is None
    assert (await unlock_lines(db))[-1] == (
        f"Екран QR розблоковано (пристрій {kiosk_device_id(token)})."
    )


async def test_an_unknown_table_is_refused_with_no_cookie(client, db):
    resp = await client.post(UNLOCK, json={"password": KIOSK_PASSWORD, "code": "bd_nowhere"})

    assert resp.status_code == 404
    assert resp.json()["detail"] == "Стіл «bd_nowhere» не знайдено. Перевірте QR на столі."
    assert "set-cookie" not in resp.headers


# --------------------------------------------------------------------------
# The trust follows the bond
# --------------------------------------------------------------------------


def test_bench_tid_is_handed_down_only_at_the_bound_table():
    token = create_kiosk_token(tid="bond-tid-0001", table="bd_a")

    assert bench_tid(token, "bd_a") == "bond-tid-0001"
    assert bench_tid(token, " BD_A ") == "bond-tid-0001", "the code as the server stores it"
    assert bench_tid(token, "bd_b") is None
    assert bench_tid(token, None) is None
    assert bench_tid(create_kiosk_token(tid="bond-tid-0002"), "bd_a") is None, "the wall tablet"


def test_a_legacy_cookie_is_trusted_nowhere():
    token = legacy_token()

    assert kiosk_device_id(token).startswith("legacy-")
    assert kiosk_table(token) is None
    assert bench_tid(token, "bd_a") is None


def test_a_tbl_signed_with_another_secret_is_not_believed():
    forged = jwt.encode(
        {
            "sub": "kiosk",
            "typ": "kiosk",
            "tid": "forged-tid-01",
            "tbl": "bd_a",
            "kiosk_ver": kiosk_password_fingerprint(),
        },
        "not-the-servers-secret-but-long-enough-for-hs256",
        algorithm=ALGORITHM,
    )

    assert kiosk_table(forged) is None
    assert bench_tid(forged, "bd_a") is None


async def test_a_beat_under_a_cookie_bound_elsewhere_declares_nothing_and_notes_nobody(client, db):
    bound_to, beaten_for = await a_table(db), await a_table(db)
    await db.commit()
    token = create_kiosk_token(tid="bond-tid-0003", table=bound_to.code)

    resp = await beat(client, beaten_for, token, outbox=1, outbox_ids=[str(uuid.uuid4())])

    assert resp.status_code == 200, resp.text
    assert await redis_client.hgetall(f"station:declared:{beaten_for.code}") == {}
    assert await redis_client.hgetall(f"station:seen:{beaten_for.code}") == {}
    # The line says the truth: the cookie is bound to the other table.
    line = json.loads(await redis_client.get(f"pc:{PAGE}"))
    assert (line["code"], line["bound"]) == (beaten_for.code, bound_to.code)


# --------------------------------------------------------------------------
# A server-authored seat re-binds the cookie
# --------------------------------------------------------------------------


async def test_the_beat_that_takes_a_move_rebinds_the_cookie_under_the_same_identity(client, db):
    here, there = await a_table(db), await a_table(db)
    await db.commit()
    token = create_kiosk_token(tid="bond-tid-0004", table=here.code)
    await station_pages.send_move(PAGE, there.code, "bond-tid-0004")

    resp = await beat(client, here, token)

    assert resp.json()["data"] == {"command": {"move_to": there.code}, "kiosk_id": "bond-tid-0004"}
    fresh = resp.cookies.get("kiosk_token")
    assert kiosk_device_id(fresh) == "bond-tid-0004"
    assert kiosk_table(fresh) == there.code
    assert "max-age=" in resp.headers["set-cookie"].lower()

    # An ordinary beat sets no cookie.
    quiet = await beat(client, there, fresh)
    assert quiet.json()["data"] == {"command": None, "kiosk_id": "bond-tid-0004"}
    assert "set-cookie" not in quiet.headers


async def test_a_legacy_cookie_rebound_by_a_move_keeps_its_legacy_id_as_the_tid(client, db):
    here, there = await a_table(db), await a_table(db)
    await db.commit()
    legacy = legacy_token()
    legacy_id = kiosk_device_id(legacy)
    await station_pages.send_move(PAGE, there.code, legacy_id)

    resp = await beat(client, here, legacy)

    fresh = resp.cookies.get("kiosk_token")
    assert kiosk_device_id(fresh) == legacy_id
    assert jwt.decode(fresh, options={"verify_signature": False})["tid"] == legacy_id
    assert kiosk_table(fresh) == there.code


# --------------------------------------------------------------------------
# «Закріпити за столом»
# --------------------------------------------------------------------------


async def test_bind_page_refuses_a_page_with_no_table_and_one_already_bound(db, make_worker):
    actor = await make_worker(role="programmer", tg_chat_id="3528001")
    table = await a_table(db, "Пайка закріплена")
    await station_pages.record_beat(PAGE, None, HERE)

    with pytest.raises(ValidationError) as unseated:
        await device_admin.bind_page(db, PAGE, actor, kiosk_id=None)
    assert str(unseated.value.detail) == device_admin.PAGE_NO_TABLE

    await station_pages.record_beat(PAGE, table.code, HERE, bound=table.code)
    with pytest.raises(ValidationError) as bound:
        await device_admin.bind_page(db, PAGE, actor, kiosk_id=None)
    assert str(bound.value.detail) == "ПК уже закріплений за столом «Пайка закріплена»"
    assert await redis_client.get(station_pages.command_key(PAGE)) is None


async def test_bind_then_the_next_beat_rebinds_the_cookie_where_the_page_stands(
    client, db, make_worker, auth_cookie
):
    headers = auth_cookie(await make_worker(role="programmer", tg_chat_id="3528002"))
    table = await a_table(db, "Зварка без закріплення")
    await db.commit()
    unbound = create_kiosk_token(tid="bond-tid-0005")
    assert (await beat(client, table, unbound)).status_code == 200

    resp = await client.post(
        f"{DEVICES}/pages/{PAGE}/bind", json={"kiosk_id": "bond-tid-0005"}, headers=headers
    )

    assert resp.status_code == 200, resp.text
    assert json.loads(await redis_client.get(station_pages.command_key(PAGE))) == {
        "move_to": table.code,
        "kid": "bond-tid-0005",
    }
    lines = (
        await db.execute(
            select(AdminActionLog.description).where(AdminActionLog.action_type == "Пристрої")
        )
    ).scalars()
    assert f"Закріпив ПК «{HERE}» за столом «Зварка без закріплення»" in list(lines)

    taken = await beat(client, table, unbound)
    assert taken.json()["data"] == {"command": {"move_to": table.code}, "kiosk_id": "bond-tid-0005"}
    fresh = taken.cookies.get("kiosk_token")
    assert (kiosk_device_id(fresh), kiosk_table(fresh)) == ("bond-tid-0005", table.code)

    # Bound now: the page's line says so, and a second press is refused.
    await beat(client, table, fresh)
    line = json.loads(await redis_client.get(f"pc:{PAGE}"))
    assert line["bound"] == table.code and "moving_to" not in line
    again = await client.post(
        f"{DEVICES}/pages/{PAGE}/bind", json={"kiosk_id": "bond-tid-0005"}, headers=headers
    )
    assert again.status_code == 422, again.text


async def test_the_line_and_the_panel_carry_the_bond(db):
    table = await a_table(db, "Стіл на панелі")
    await station_pages.record_beat(PAGE, table.code, HERE, bound=table.code)

    page = await station_pages.load_page(PAGE)
    drawn = station_pages.page_dict(page, {table.code: table.label_uk}, now_kyiv())

    assert (drawn["bound_to"], drawn["bound_label"]) == (table.code, "Стіл на панелі")
    await station_pages.record_beat(PAGE, table.code, HERE)
    drawn = station_pages.page_dict(await station_pages.load_page(PAGE), {}, now_kyiv())
    assert (drawn["bound_to"], drawn["bound_label"]) == (None, None)
