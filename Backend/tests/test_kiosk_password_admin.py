"""The tablets' password, managed from the panel instead of a GitHub secret.

The seams that matter here are the two the migration was built around: the
env floor keeps working until the database has been read once, and the
seeded `version_tag` keeps the three wall tablets' year-long cookies valid
across the cutover. Everything else is the familiar password-route shape —
prove the current one to change it, rank 5 to skip the proof.
"""

import hashlib
import hmac

import pytest
import pytest_asyncio
from sqlalchemy import select

from core import security
from core.passwords import hash_secret
from core.role_registry import refresh_roles
from core.security import (
    SECRET_KEY,
    create_kiosk_token,
    kiosk_password_fingerprint,
    kiosk_password_matches,
    kiosk_token_is_valid,
    refresh_kiosk_settings,
)
from database.models import AdminActionLog, KioskSettings, Role, RolePermission

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture(autouse=True)
async def fresh_redis_connections():
    """See test_worker_sessions.py: the change and reset routes go through the
    rate limiter, so this file dirties the module-level pool — and the next
    file alphabetically would open on connections bound to a closed loop."""
    from core.redis_client import redis_client

    await redis_client.connection_pool.disconnect()
    yield
    await redis_client.connection_pool.disconnect()


async def _seed_row(db, password_hash, version_tag):
    """Put the singleton into a known state, as the migration or a write would."""
    row = (
        await db.execute(select(KioskSettings).where(KioskSettings.id == 1))
    ).scalar_one_or_none()
    if row is None:
        row = KioskSettings(id=1, password_hash=password_hash, version_tag=version_tag)
        db.add(row)
    else:
        row.password_hash = password_hash
        row.version_tag = version_tag
    await db.flush()
    await refresh_kiosk_settings(db)


@pytest.fixture
async def director(make_worker, auth_cookie):
    worker = await make_worker(role="super_admin")
    return worker, auth_cookie(worker)


async def test_an_open_kiosk_takes_its_first_password_without_a_current_one(client, db, director):
    """NULL hash is «кіоск відкритий», and the first set is how it closes."""
    _worker, headers = director

    status = await client.get("/api/v1/admin/kiosk-password", headers=headers)
    assert status.status_code == 200, status.text
    assert status.json()["data"]["configured"] is False

    res = await client.post(
        "/api/v1/admin/kiosk-password/change",
        headers=headers,
        json={"new_password": "Перший-2026"},
    )
    assert res.status_code == 200, res.text

    status = await client.get("/api/v1/admin/kiosk-password", headers=headers)
    assert status.json()["data"]["configured"] is True
    assert kiosk_password_matches("Перший-2026")


async def test_a_change_needs_the_current_password_and_journals_the_wrong_guess(
    client, db, director
):
    _worker, headers = director
    await _seed_row(db, hash_secret("Чинний-2026"), "a" * 16)

    res = await client.post(
        "/api/v1/admin/kiosk-password/change",
        headers=headers,
        json={"current_password": "не той", "new_password": "Новий-2026"},
    )

    assert res.status_code == 403, res.text
    assert res.json()["detail"] == "Поточний пароль планшетів невірний"
    # The password did not move.
    assert kiosk_password_matches("Чинний-2026")
    assert not kiosk_password_matches("Новий-2026")
    # The guess is on the record, with the manager's name rather than a
    # tablet's address: this route is behind a management session.
    lines = (
        (await db.execute(select(AdminActionLog).where(AdminActionLog.action_type == "Планшет")))
        .scalars()
        .all()
    )
    assert any("змінити пароль планшетів" in line.description for line in lines)


async def test_a_change_revokes_every_kiosk_cookie(client, db, director):
    """The year-long cookies name the tag they were bought with — and it moved."""
    _worker, headers = director
    await _seed_row(db, hash_secret("Чинний-2026"), "b" * 16)
    old_cookie = create_kiosk_token()
    assert kiosk_token_is_valid(old_cookie)

    res = await client.post(
        "/api/v1/admin/kiosk-password/change",
        headers=headers,
        json={"current_password": "Чинний-2026", "new_password": "Новий-2026"},
    )

    assert res.status_code == 200, res.text
    assert kiosk_password_matches("Новий-2026")
    assert not kiosk_token_is_valid(old_cookie)
    # A device that unlocks with the new password gets a working cookie.
    assert kiosk_token_is_valid(create_kiosk_token())


async def test_the_emergency_reset_is_rank_five_and_up(
    client, db, make_worker, auth_cookie, director
):
    """MANAGE_SYSTEM opens the route; the service narrows it to rank 5.

    Rank 6 until 07.10.2026, when «Керівник зміни» took the director's keys one
    rung lower («Х-2») and the owner opened this plant-wide door to him too.
    The permission is editable data, so the narrowing is tested with what it
    exists for: a plant-invented bundle that holds MANAGE_SYSTEM below rank 5
    must still be refused.
    """
    await _seed_row(db, hash_secret("Забутий-2026"), "c" * 16)

    db.add(
        Role(
            code="sys_clerk",
            label_uk="Сисадмін-стажер",
            rank=4,
            display_order=90,
            is_builtin=False,
            is_management=True,
            long_session=True,
        )
    )
    db.add(RolePermission(role_code="sys_clerk", permission_code="manage_system"))
    await db.flush()
    await refresh_roles(db)
    clerk = await make_worker(role="sys_clerk", tg_chat_id="1000001")

    refused = await client.post(
        "/api/v1/admin/kiosk-password/reset",
        headers=auth_cookie(clerk),
        json={"new_password": "Свавілля-2026"},
    )
    assert refused.status_code == 403, refused.text
    assert "керівник зміни, директор і програміст" in refused.json()["detail"]
    assert kiosk_password_matches("Забутий-2026")

    lead = await make_worker(role="shift_lead")
    allowed = await client.post(
        "/api/v1/admin/kiosk-password/reset",
        headers=auth_cookie(lead),
        json={"new_password": "Новий-2026"},
    )
    assert allowed.status_code == 200, allowed.text
    # The reset SET a password — «скинути» must never mean «відкрити всім».
    assert kiosk_password_matches("Новий-2026")
    assert not kiosk_password_matches("Забутий-2026")

    _boss, headers = director
    again = await client.post(
        "/api/v1/admin/kiosk-password/reset",
        headers=headers,
        json={"new_password": "Третій-2026"},
    )
    assert again.status_code == 200, again.text
    assert kiosk_password_matches("Третій-2026")


async def test_cookies_bought_under_the_env_password_survive_the_migration(db, monkeypatch):
    """The seeded version_tag IS the legacy fingerprint, so nothing re-asks.

    A cookie minted while the env variable governed carries the derived HMAC
    fingerprint. The migration writes that same value into the row, byte for
    byte — this test replays both halves and would catch either side drifting.
    """
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", "Планшет-2026")
    monkeypatch.setattr(security, "_kiosk_snapshot", None)
    cookie_from_before = create_kiosk_token()

    # What the migration seeds: bcrypt of the env password, and the same
    # derivation its _legacy_fingerprint inlines.
    legacy_tag = hmac.new(
        SECRET_KEY.encode("utf-8"), "Планшет-2026".encode(), hashlib.sha256
    ).hexdigest()[:16]
    await _seed_row(db, hash_secret("Планшет-2026"), legacy_tag)

    assert kiosk_token_is_valid(cookie_from_before)


async def test_the_database_beats_the_env_after_the_first_read(db, monkeypatch):
    """Once the snapshot is loaded, the variable is history — even if still set."""
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", "Старий-env")
    monkeypatch.setattr(security, "_kiosk_snapshot", None)

    # Until the database has been read, the variable answers.
    assert kiosk_password_matches("Старий-env")

    await _seed_row(db, hash_secret("Новий-із-бази"), "d" * 16)

    assert kiosk_password_matches("Новий-із-бази")
    assert not kiosk_password_matches("Старий-env")
    # The fingerprint is the stored tag now, not a derivation of anything.
    assert kiosk_password_fingerprint() == "d" * 16
