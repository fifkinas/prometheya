"""«В-131» (P-159 amendment 2, E1–E6, E8): a merge never moves a way to sign in.

A duplicate made with somebody's own password and chat, merged into a real
card without them, used to sign that somebody in as the kept card; and a
moved phone row hashed the duplicate's id, so it never matched again and took
the kept card's first-use slot. Here: nothing of the duplicate's sign-in
reaches the kept card, phone and e-mail still fill a gap, the preview says
how both cards sign in, and the tombstone lists the phones and badges without
a single hash. Every person here is invented.
"""

import json
import re
import uuid
from datetime import timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select
from starlette.requests import Request

from core.badges import badge_hash, new_badge_code
from core.passwords import hash_secret, verify_secret
from core.timeutils import now_kyiv
from database.models import (
    HomeSession,
    Worker,
    WorkerBadge,
    WorkerDevice,
    WorkerJournalEntry,
    WorkerRemoval,
    WorkerSession,
)
from main import CONSTRAINT_MESSAGES
from services import worker_devices, worker_merge
from services.worker_badges import authenticate_badge

pytestmark = pytest.mark.db

ANDROID = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/120 Mobile"
DUP_PASSWORD = "dup-own-password-1"
DUP_CHAT = "777000555"
HEX64 = re.compile(r"[0-9a-f]{64}")


def _request() -> Request:
    return Request({"type": "http", "headers": [(b"user-agent", ANDROID.encode())]})


async def merged(db, removed: Worker, kept: Worker, actor: Worker) -> dict:
    seen = await worker_merge.preview(db, removed.id, kept.id, actor)
    assert seen["blockers"] == [], seen["blockers"]
    return await worker_merge.merge(db, removed.id, kept.id, seen["digest"], actor)


def _phone(worker: Worker, cookie: str, *, trusted: bool = True) -> WorkerDevice:
    return WorkerDevice(
        worker_id=worker.id,
        token_hash=worker_devices.token_hash(worker.id, cookie),
        label="Android · Chrome",
        place="Стіл «Пайка 1»",
        trusted_at=now_kyiv() if trusted else None,
        trusted_by="first" if trusted else None,
    )


def _badge(worker: Worker, code: str) -> WorkerBadge:
    return WorkerBadge(worker_id=worker.id, token_hash=badge_hash(code), issued_by_name="Кадри")


@pytest.fixture
def pair(make_worker):
    async def _make(**removed_fields):
        actor = await make_worker("programmer")
        kept = await make_worker(full_name="Мельничук Тарас Іванович")
        removed = await make_worker(full_name="Мельничук Тарас", **removed_fields)
        return actor, kept, removed

    return _make


async def test_a_duplicates_password_and_chat_never_reach_a_kept_card_without_them(db, pair):
    actor, kept, removed = await pair(
        password_hash=hash_secret(DUP_PASSWORD), tg_chat_id=DUP_CHAT, tg_bound_at=now_kyiv()
    )
    assert kept.password_hash is None and kept.tg_chat_id is None

    result = await merged(db, removed, kept, actor)
    await db.refresh(kept)

    assert kept.password_hash is None
    assert kept.pin_code is None
    assert kept.tg_chat_id is None and kept.tg_bound_at is None
    assert not verify_secret(DUP_PASSWORD, kept.password_hash)
    assert "Пароль" not in result["gained"] and "Telegram" not in result["gained"]


async def test_no_phone_row_moves_and_the_kept_cards_next_login_is_a_first_use(db, pair):
    actor, kept, removed = await pair()
    cookie = worker_devices.new_token()
    db.add(_phone(removed, cookie))
    await db.flush()

    await merged(db, removed, kept, actor)

    rows = await db.execute(
        select(func.count()).select_from(WorkerDevice).where(WorkerDevice.worker_id == kept.id)
    )
    assert rows.scalar_one() == 0, "the duplicate's phone row must not move"
    # The same handset signs in as the kept card: no trusted phone yet, so it
    # is trusted on first use — not «a new phone» waiting for a vouch.
    admission = await worker_devices.admit(db, kept, cookie, _request(), "Стіл «Пайка 1»")
    assert admission.state == worker_devices.TRUSTED
    assert admission.device.trusted_by == worker_devices.BY_FIRST
    assert admission.device.worker_id == kept.id


async def test_the_duplicates_badge_seats_nobody_and_the_kept_cards_badge_is_untouched(db, pair):
    actor, kept, removed = await pair()
    dup_code, kept_code = new_badge_code(), new_badge_code()
    kept_badge = _badge(kept, kept_code)
    db.add_all([_badge(removed, dup_code), kept_badge])
    await db.flush()
    kept_badge_id = kept_badge.id

    await merged(db, removed, kept, actor)

    with pytest.raises(HTTPException) as refused:
        await authenticate_badge(db, dup_code, holder=f"kiosk-{uuid.uuid4().hex[:6]}")
    assert refused.value.status_code == 401
    holder = await authenticate_badge(db, kept_code, holder=f"kiosk-{uuid.uuid4().hex[:6]}")
    assert holder.worker.id == kept.id
    badges = (
        await db.execute(select(WorkerBadge).where(WorkerBadge.worker_id == kept.id))
    ).scalars()
    assert [(b.id, b.revoked_at) for b in badges] == [(kept_badge_id, None)]


async def test_phone_and_email_still_fill_a_gap(db, pair):
    actor, kept, removed = await pair()
    phone = f"+38050{uuid.uuid4().int % 10**7:07d}"
    email = f"dup-{uuid.uuid4().hex[:6]}@example.test"
    removed.phone, removed.email = phone, email
    await db.flush()

    result = await merged(db, removed, kept, actor)
    await db.refresh(kept)

    assert (kept.phone, kept.email) == (phone, email)
    assert result["gained"] == ["Телефон", "Пошта"]


async def test_the_preview_says_how_both_cards_sign_in_and_names_no_secret_among_the_gains(
    db, pair
):
    actor, kept, removed = await pair(
        password_hash=hash_secret(DUP_PASSWORD), tg_chat_id=DUP_CHAT, tg_bound_at=now_kyiv()
    )
    removed.phone = f"+38066{uuid.uuid4().int % 10**7:07d}"
    seen_at = now_kyiv() - timedelta(days=2)
    db.add(_phone(removed, worker_devices.new_token()))
    db.add(
        WorkerSession(
            worker_id=removed.id,
            jti=uuid.uuid4().hex,
            device_label="Телефон",
            created_at=seen_at,
            last_seen_at=seen_at,
            expires_at=now_kyiv() + timedelta(days=1),
        )
    )
    await db.flush()

    seen = await worker_merge.preview(db, removed.id, kept.id, actor)

    assert seen["removed"]["sign_in"]["password"] is True
    assert seen["removed"]["sign_in"]["telegram"] is True
    assert seen["removed"]["sign_in"]["trusted_phones"] == 1
    assert seen["removed"]["sign_in"]["last_seen"] is not None
    assert seen["kept"]["sign_in"] == {
        "password": False,
        "telegram": False,
        "trusted_phones": 0,
        "last_seen": None,
    }
    assert seen["gains"] == ["Телефон"]
    assert not {"Пароль", "Telegram"} & set(seen["gains"])
    assert seen["gain_lines"] == [
        f"Телефон {removed.phone} перейде на картку № {kept.unique_code}: за цим номером "
        "людина входитиме з телефона. Перевірте, що це її номер."
    ]
    assert seen["sign_in_note"] == (
        "Вхід картки-дубля не переноситься: її пароль, Telegram і довірені телефони "
        "стираються, а її бейдж перестає діяти. Людині потрібен бейдж картки "
        f"№ {kept.unique_code}."
    )
    assert seen["sign_in_warning"] == (
        f"Увага: на картці-дублі № {removed.unique_code} налаштовано вхід (пароль, Telegram, "
        f"довірений телефон), а на картці № {kept.unique_code}, що залишається, - ні. Якщо "
        f"людина користується карткою № {removed.unique_code}, залиште її."
    )
    raw = json.dumps(seen, ensure_ascii=False)
    for secret in (DUP_CHAT, "$2b$"):
        assert secret not in raw
    assert not HEX64.search(raw.replace(seen["digest"], ""))


async def test_the_warning_is_silent_when_the_kept_card_signs_in_too(db, pair, make_worker):
    actor, kept, removed = await pair(tg_chat_id=DUP_CHAT)
    kept.password_hash = hash_secret("kept-own-password-1")
    await db.flush()
    assert (await worker_merge.preview(db, removed.id, kept.id, actor))["sign_in_warning"] is None

    plain = await make_worker(full_name="Мельничук Тарас І.")
    assert (await worker_merge.preview(db, plain.id, kept.id, actor))["sign_in_warning"] is None


async def test_the_digest_ignores_last_seen_but_not_a_new_trusted_phone(db, pair):
    actor, kept, removed = await pair()
    first = await worker_merge.preview(db, removed.id, kept.id, actor)
    db.add(
        HomeSession(
            worker_id=kept.id,
            jti=uuid.uuid4().hex,
            device_label="Ноутбук",
            last_seen_at=now_kyiv(),
            expires_at=now_kyiv() + timedelta(days=90),
        )
    )
    await db.flush()
    assert (await worker_merge.preview(db, removed.id, kept.id, actor))["digest"] == first["digest"]

    db.add(_phone(removed, worker_devices.new_token()))
    await db.flush()
    assert (await worker_merge.preview(db, removed.id, kept.id, actor))["digest"] != first["digest"]


async def test_the_tombstone_lists_the_sign_in_without_a_hash(db, pair):
    actor, kept, removed = await pair(
        password_hash=hash_secret(DUP_PASSWORD),
        tg_chat_id=DUP_CHAT,
        tg_bound_at=now_kyiv(),
        station_pin_hash=hash_secret("4321"),
        station_pin_set_at=now_kyiv(),
    )
    code = removed.unique_code
    db.add_all(
        [
            _phone(removed, worker_devices.new_token()),
            _phone(removed, worker_devices.new_token(), trusted=False),
            _badge(removed, new_badge_code()),
        ]
    )
    await db.flush()

    await merged(db, removed, kept, actor)

    filed = (
        await db.execute(select(WorkerRemoval).where(WorkerRemoval.unique_code == code))
    ).scalar_one()
    plan = filed.plan
    assert plan["sign_in"] == {
        "had_password": True,
        "had_telegram": True,
        "trusted_phones": 1,
        "badges": 1,
    }
    assert [p["trusted_by"] for p in plan["phones"]] == ["first", None]
    assert set(plan["phones"][0]) == {
        "label",
        "place",
        "trusted_by",
        "created_at",
        "last_seen_at",
        "revoked_at",
    }
    assert set(plan["badges"][0]) == {"issued_at", "issued_by_name", "revoked_at", "revoked_reason"}
    assert plan["badges"][0]["issued_by_name"] == "Кадри"
    raw = json.dumps(plan, ensure_ascii=False)
    assert not HEX64.search(raw), "a 64-hex string (a device or badge hash) in the tombstone"
    assert "$2b$" not in raw and "$2a$" not in raw, "a bcrypt hash in the tombstone"
    assert DUP_CHAT not in raw
    for column, fate in worker_merge.CARD_FATES.items():
        if fate == worker_merge.Fate.SECRET:
            assert column not in plan["card"], column

    line = (
        await db.execute(
            select(WorkerJournalEntry.details).where(WorkerJournalEntry.worker_id == kept.id)
        )
    ).scalars()
    assert any(
        d.endswith("Вхід картки-дубля стерто: пароль, Telegram, довірені телефони (1), бейдж.")
        for d in line
    )


async def test_an_empty_cards_tombstone_keeps_its_badges_without_a_hash(db, make_worker):
    actor = await make_worker("programmer")
    empty = await make_worker(full_name="Гнатюк Лука")
    db.add(_badge(empty, new_badge_code()))
    await db.flush()
    worker_id = empty.id

    await worker_merge.remove_empty(db, worker_id, actor)

    filed = (
        await db.execute(select(WorkerRemoval).where(WorkerRemoval.removed_worker_id == worker_id))
    ).scalar_one()
    assert filed.plan["sign_in"]["badges"] == 1
    assert len(filed.plan["badges"]) == 1
    assert not HEX64.search(json.dumps(filed.plan, ensure_ascii=False))


def test_one_sentence_for_a_card_that_is_gone():
    """E8: the same key fails after a merge and after an empty-card removal."""
    assert CONSTRAINT_MESSAGES["attendances_worker_id_fkey"] == (
        "Картку цієї людини щойно об’єднано з іншою або видалено - оновіть сторінку"
    )
