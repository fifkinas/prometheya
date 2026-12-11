"""A password's date: `workers.password_set_at` («СК-52», plan P-187.2).

`core.passwords.store_password` hashes, clears the legacy pin and stamps;
`drop_password` takes all three. Every writer of a worker's password goes
through them, and the legacy rehash inside `verify_and_upgrade_secret` does not
(the password is the same, so its date is not today). A structural pin holds the
rule, and the CHECK refuses a date without a password in Ukrainian.

Nothing reaches Telegram: the conftest stub. People are fictional.
"""

import ast
import hashlib
import uuid
from datetime import timedelta
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from starlette.requests import Request

from core.passwords import drop_password, hash_secret, store_password, verify_secret
from core.redis_client import redis_client
from core.security import create_session_token, session_expire_minutes
from core.sessions import open_session
from core.timeutils import as_aware, now_kyiv
from database.models import Worker, WorkerJournalEntry
from main import CONSTRAINT_MESSAGES
from services import telegram_binding
from services.admin_roles import PASSWORD_RESET_LINE
from services.auth_service import PERSON_CHANGED_THE_PASSWORD
from services.foreman_service import PASSWORD_UNDONE_BY_THE_PERSON, undo_promotion_password

BACKEND = Path(__file__).resolve().parent.parent
SKIPPED_DIRS = {"tests", "alembic"}
COLUMN = "password_hash"
# The one module allowed to write a worker's password.
OWNER = "core/passwords.py"
# Another table's column of the same name: the kiosk's shell password lives in
# `kiosk_settings.password_hash`, written by the kiosk service and read by the
# shell, never by a person's sign-in.
OTHER_TABLES = {"services/kiosk_service.py"}

OLD = "стара-таємниця-52"
NEW = "нова-таємниця-52"


def _writes(tree: ast.AST):
    """Line numbers of every write of a `password_hash` this tree makes.

    An assignment to an attribute of that name, a `setattr` naming it, and a
    call keyword (`Worker(password_hash=...)`, `.values(password_hash=...)`).
    A dict key is not a write: `worker_merge.CARD_FATES` names the column.
    """
    for node in ast.walk(tree):
        targets: list[ast.expr] = []
        if isinstance(node, ast.Assign):
            targets = list(node.targets)
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
            targets = [node.target]
        for target in targets:
            elements = target.elts if isinstance(target, (ast.Tuple, ast.List)) else [target]
            for element in elements:
                if isinstance(element, ast.Attribute) and element.attr == COLUMN:
                    yield node.lineno
        if isinstance(node, ast.Call):
            if any(keyword.arg == COLUMN for keyword in node.keywords):
                yield node.lineno
            if (
                isinstance(node.func, ast.Name)
                and node.func.id == "setattr"
                and len(node.args) == 3
                and isinstance(node.args[1], ast.Constant)
                and node.args[1].value == COLUMN
            ):
                yield node.lineno


def _sources():
    for path in sorted(BACKEND.rglob("*.py")):
        relative = path.relative_to(BACKEND)
        if relative.parts[0] in SKIPPED_DIRS or "site-packages" in relative.parts:
            continue
        yield relative.as_posix(), ast.parse(path.read_text(encoding="utf-8"))


def test_only_core_passwords_writes_a_workers_password():
    offenders = [
        f"{name}:{line}"
        for name, tree in _sources()
        if name != OWNER and name not in OTHER_TABLES
        for line in _writes(tree)
    ]
    assert offenders == [], (
        "a worker's password is written through core.passwords.store_password or "
        f"drop_password, which keep its date: {offenders}"
    )


def test_the_scan_sees_the_writes_it_allows():
    """A renamed column or a new spelling must fail here, not pass with nothing to check."""
    seen = {name for name, tree in _sources() if any(True for _ in _writes(tree))}
    assert {OWNER, *OTHER_TABLES} <= seen


# ---------------------------------------------------------------------------
# The helpers, and the rehash that leaves the date alone
# ---------------------------------------------------------------------------


def test_store_stamps_and_clears_the_pin_drop_takes_all_three():
    worker = Worker(full_name="Тест", unique_code="S52", pin_code="1234")
    worker.password_reset_required = True
    store_password(worker, NEW)
    assert verify_secret(NEW, worker.password_hash)
    assert worker.pin_code is None
    assert abs(now_kyiv() - as_aware(worker.password_set_at)) < timedelta(seconds=5)
    assert worker.password_reset_required is True, "the caller's own line is not touched"

    drop_password(worker)
    assert (worker.password_hash, worker.pin_code, worker.password_set_at) == (None, None, None)
    assert worker.password_reset_required is True


@pytest_asyncio.fixture(autouse=True)
async def clean_buckets():
    await redis_client.connection_pool.disconnect()
    for pattern in ("rl:worker_password*", "rl:auth_request:*", "fails:*", "rate:*", "lockout:*"):
        async for key in redis_client.scan_iter(pattern):
            await redis_client.delete(key)
    yield
    await redis_client.connection_pool.disconnect()


async def _reload(db, worker_id: int) -> Worker:
    return (
        await db.execute(
            select(Worker).where(Worker.id == worker_id).execution_options(populate_existing=True)
        )
    ).scalar_one()


async def _journal(db, worker_id: int) -> list[str]:
    return list(
        (
            await db.execute(
                select(WorkerJournalEntry.details).where(WorkerJournalEntry.worker_id == worker_id)
            )
        )
        .scalars()
        .all()
    )


def _request() -> Request:
    return Request(
        {
            "type": "http",
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": "/",
            "raw_path": b"/",
            "query_string": b"",
            "root_path": "",
            "headers": [(b"user-agent", b"Mozilla/5.0 (Windows NT 10.0) Chrome/120.0.0.0")],
            "client": ("192.168.0.55", 51234),
            "server": ("testserver", 80),
        }
    )


def _chat() -> str:
    return str(3_300_000_000 + uuid.uuid4().int % 1_000_000_000)


@pytest.mark.asyncio
@pytest.mark.db
async def test_the_legacy_rehash_keeps_the_date(client, db, make_worker):
    legacy = hashlib.sha256(OLD.encode()).hexdigest()
    boss = await make_worker("super_admin", password_hash=None, pin_code=legacy, tg_chat_id=_chat())
    await db.flush()

    answer = await client.post(
        "/api/v1/foreman/request-auth",
        json={"foreman_code": boss.unique_code, "pin_code": OLD},
        headers={"X-Forwarded-For": "198.51.100.54"},
    )
    assert answer.status_code == 200, answer.text
    row = await _reload(db, boss.id)
    assert verify_secret(OLD, row.password_hash) and row.pin_code is None
    assert row.password_set_at is None, "the rehash stamped a date the password never had"


@pytest.mark.asyncio
@pytest.mark.db
async def test_the_own_cabinet_change_stamps_and_says_so(client, db, make_worker):
    boss = await make_worker("super_admin", password_hash=hash_secret(OLD))
    minutes = session_expire_minutes(boss.system_role)
    jti = await open_session(db, boss, _request(), timedelta(minutes=minutes))
    await db.flush()
    token = create_session_token(boss, timedelta(minutes=minutes), session_id=jti)

    answer = await client.post(
        "/api/v1/foreman/change-pin",
        json={"current_pin": OLD, "new_pin": NEW},
        headers={"Cookie": f"worker_code={token}"},
    )

    assert answer.status_code == 200, answer.text
    row = await _reload(db, boss.id)
    assert verify_secret(NEW, row.password_hash)
    assert abs(now_kyiv() - as_aware(row.password_set_at)) < timedelta(minutes=1)
    assert PERSON_CHANGED_THE_PASSWORD in await _journal(db, boss.id)


@pytest.mark.asyncio
@pytest.mark.db
async def test_a_managers_change_stamps(client, db, make_worker, auth_cookie):
    director = await make_worker("super_admin", tg_chat_id=_chat())
    person = await make_worker("hr", password_hash=hash_secret(OLD))
    answer = await client.post(
        f"/api/v1/admin/worker/{person.id}/change-password",
        json={"current_password": OLD, "new_password": NEW},
        headers=auth_cookie(director),
    )
    assert answer.status_code == 200, answer.text
    row = await _reload(db, person.id)
    assert verify_secret(NEW, row.password_hash)
    assert row.password_set_at is not None


@pytest.mark.asyncio
@pytest.mark.db
async def test_the_reset_clears_the_date_and_says_so(client, db, make_worker, auth_cookie):
    director = await make_worker("super_admin", tg_chat_id=_chat())
    person = await make_worker("hr", password_hash=hash_secret(OLD))
    person.password_set_at = now_kyiv()
    await db.flush()

    answer = await client.post(
        f"/api/v1/admin/worker/{person.id}/reset-password", headers=auth_cookie(director)
    )

    assert answer.status_code == 200, answer.text
    row = await _reload(db, person.id)
    assert (row.password_hash, row.pin_code, row.password_set_at) == (None, None, None)
    assert PASSWORD_RESET_LINE in await _journal(db, person.id)


@pytest.mark.asyncio
@pytest.mark.db
async def test_this_is_not_me_clears_the_date_and_says_so(db, make_worker):
    chat = _chat()
    person = await make_worker("senior", password_hash=hash_secret(NEW), tg_chat_id=None)
    person.password_set_at = now_kyiv()
    await db.flush()
    await telegram_binding.remember_previous_chat(person.id, chat)
    try:
        assert await undo_promotion_password(db, person.id, chat) is True
        await db.flush()
    finally:
        await telegram_binding.forget_previous_chat(person.id)

    row = await _reload(db, person.id)
    assert (row.password_hash, row.password_set_at) == (None, None)
    assert PASSWORD_UNDONE_BY_THE_PERSON in await _journal(db, person.id)


@pytest.mark.asyncio
@pytest.mark.db
async def test_the_check_refuses_a_date_without_a_password(db, make_worker):
    person = await make_worker("hr")
    with pytest.raises(IntegrityError) as refused:
        async with db.begin_nested():
            await db.execute(
                text(
                    "UPDATE workers SET password_hash = NULL, password_set_at = now() "
                    "WHERE id = :id"
                ),
                {"id": person.id},
            )
    assert "ck_workers_password_stamp_needs_password" in str(refused.value)
    assert (
        CONSTRAINT_MESSAGES["ck_workers_password_stamp_needs_password"]
        == "Дата пароля не може стояти без пароля."
    )
