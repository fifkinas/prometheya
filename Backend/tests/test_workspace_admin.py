"""«И-5c»: Google Workspace rotation, the leaver's hand step, the address field, the edit.

The design of 24.10.2026 (the «И-5» block's decision 9 and its two additions).
What these tests hold:

  * the schema refuses an automatic rotation without an account and an
    address that is not name@domain, each with its Ukrainian sentence;
  * the service asks Google in the right order with the right body, generates
    a 20-character password, never logs it, and turns every refusal into its
    typed sentence — no key, 403 (the OU scope, «И-5c-fix»), 404, a protected
    target (the subject, the owner, an admin), a person's own address (the
    belt, before any client is built), an address outside the domain,
    quarantine;
  * the routes: the password once in the response (`no-store`) and nowhere in
    the database or the journal; the step closes «змінено автоматично»; every
    rotation sends the MANAGE_ACCESSES holders one Telegram line without the
    password; a failed sign-out keeps the step open; the leaver's own account
    is a hand step (the address, who last changed it, the console link; the
    suspension route is gone), and a restore says it stays suspended; the
    edit closes «И-5b»'s gap; the shift lead is refused every new door.

No test reaches Google: `tests/conftest.py`'s `no_outbound_workspace` makes
`build` refuse, and the tests that need a client use the fake below.
"""

from datetime import timedelta

import httplib2
import pytest
from googleapiclient.errors import HttpError
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from core.timeutils import now_kyiv
from core.worker_status import DISMISSED
from database.models import (
    AdminActionLog,
    Offboarding,
    OffboardingStep,
    SharedAccess,
    SharedAccessHolder,
    Worker,
    WorkerJournalEntry,
)
from main import CONSTRAINT_MESSAGES
from services import offboarding, workspace_admin
from services.admin_archive import archive, restore_worker
from services.self_profile import update_own_contacts
from services.workspace_admin import WorkspaceRefusalError

BASE = "/api/v1/accesses"
DOMAIN = "prometeya.test"
SUBJECT = f"erp-admin@{DOMAIN}"
MAILBOX = f"sklad@{DOMAIN}"


# --------------------------------------------------------------------------
# The fake Directory client
# --------------------------------------------------------------------------


def http_error(status: int) -> HttpError:
    return HttpError(httplib2.Response({"status": status}), b'{"error": {"code": %d}}' % status)


class FakeRequest:
    def __init__(self, calls, name, kwargs, outcome):
        self.calls, self.name, self.kwargs, self.outcome = calls, name, kwargs, outcome

    def execute(self):
        self.calls.append((self.name, self.kwargs))
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


class FakeUsers:
    def __init__(self, directory):
        self.directory = directory

    def _request(self, name, kwargs):
        outcome = self.directory.outcomes.get(name, {} if name != "get" else self.directory.user)
        return FakeRequest(self.directory.calls, name, kwargs, outcome)

    def get(self, **kwargs):
        return self._request("get", kwargs)

    def update(self, **kwargs):
        return self._request("update", kwargs)

    def signOut(self, **kwargs):  # noqa: N802 -- Google's own method name
        return self._request("signOut", kwargs)


class FakeDirectory:
    """Records every call; `outcomes` makes one method fail; `user` is what `get` reads."""

    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.outcomes: dict[str, object] = {}
        self.user: dict = {"primaryEmail": MAILBOX, "isAdmin": False, "isDelegatedAdmin": False}
        self.built: list[tuple] = []

    def users(self):
        return FakeUsers(self)

    def names(self):
        return [name for name, _ in self.calls]


@pytest.fixture
def directory(monkeypatch, tmp_path):
    """A configured Workspace: a planted key file, the subject, a fake client."""
    key = tmp_path / "workspace.json"
    # A placeholder, never a key: the loader is faked below.
    key.write_text("placeholder for the Workspace key file", encoding="utf-8")
    monkeypatch.setattr(workspace_admin, "KEY_FILE", key)
    monkeypatch.setenv(workspace_admin.SUBJECT_ENV, SUBJECT)
    fake = FakeDirectory()

    def load(path, admin):
        fake.built.append(("credentials", str(path), admin))
        return "fake-credentials"

    def build(service, version, **kwargs):
        fake.built.append((service, version, kwargs.get("credentials")))
        return fake

    monkeypatch.setattr(workspace_admin, "_load_credentials", load)
    monkeypatch.setattr(workspace_admin, "build", build)
    return fake


# --------------------------------------------------------------------------
# The guard and the configuration
# --------------------------------------------------------------------------


def test_the_conftest_guard_keeps_google_out():
    assert not workspace_admin.KEY_FILE.exists()
    assert workspace_admin.subject() is None
    with pytest.raises(AssertionError):
        workspace_admin.build("admin", "directory_v1")
    assert workspace_admin.ready() is False


def test_the_scopes_are_the_two_and_the_key_is_not_the_drive_one():
    from services import gdrive_service

    assert workspace_admin.SCOPES == [
        "https://www.googleapis.com/auth/admin.directory.user",
        "https://www.googleapis.com/auth/admin.directory.user.security",
    ]
    assert workspace_admin.KEY_FILE.name == "workspace.json"
    assert workspace_admin.KEY_FILE.name != gdrive_service.SA_FILE.name


def test_ready_needs_the_key_the_subject_and_no_quarantine(directory, monkeypatch):
    assert workspace_admin.ready() is True
    assert workspace_admin.domain() == DOMAIN
    monkeypatch.setenv("QUARANTINE", "1")
    assert workspace_admin.ready() is False
    monkeypatch.delenv("QUARANTINE")
    monkeypatch.setenv(workspace_admin.SUBJECT_ENV, "not-an-address")
    assert workspace_admin.ready() is False
    assert workspace_admin.domain() is None


def test_the_password_is_twenty_characters_of_every_class():
    seen = {workspace_admin.generate_password() for _ in range(50)}
    assert len(seen) == 50
    for password in seen:
        assert len(password) == 20
        assert any(c.islower() for c in password)
        assert any(c.isupper() for c in password)
        assert any(c.isdigit() for c in password)
        assert any(c in "!#%+-=?@_" for c in password)
        assert not any(c in "'\"\\ " for c in password)


# --------------------------------------------------------------------------
# The service
# --------------------------------------------------------------------------


async def test_rotate_reads_sets_and_signs_out_in_that_order(directory, caplog):
    result = await workspace_admin.rotate("  SKLAD@Prometeya.test ")

    assert result.signed_out is True
    assert len(result.password) == 20
    assert directory.names() == ["get", "update", "signOut"]
    assert directory.calls[1][1] == {
        "userKey": MAILBOX,
        "body": {"password": result.password, "changePasswordAtNextLogin": False},
    }
    assert directory.calls[2][1] == {"userKey": MAILBOX}
    assert ("credentials", str(workspace_admin.KEY_FILE), SUBJECT) in directory.built
    assert ("admin", "directory_v1", "fake-credentials") in directory.built
    assert result.password not in caplog.text


async def test_a_persons_own_address_is_refused_before_any_client(directory):
    """The belt («И-5c-fix»): an address on a worker's card never reaches Google."""
    with pytest.raises(WorkspaceRefusalError) as refused:
        await workspace_admin.rotate(MAILBOX, personal=[f" Sklad@{DOMAIN.upper()} "])
    assert refused.value.code == "workspace_personal"
    assert refused.value.detail == "Це адреса людини, не спільної скриньки"
    assert directory.calls == []
    assert directory.built == [], "not even a client is built"


def test_the_suspension_left_the_module():
    assert not hasattr(workspace_admin, "suspend")
    assert not hasattr(offboarding, "suspend_leaver")


def test_the_console_link_searches_for_the_address():
    assert workspace_admin.console_url(f"petro@{DOMAIN}") == (
        f"https://admin.google.com/ac/users?q=petro@{DOMAIN}"
    )


async def test_no_key_is_refused_before_any_client(monkeypatch):
    monkeypatch.setenv(workspace_admin.SUBJECT_ENV, SUBJECT)
    with pytest.raises(WorkspaceRefusalError) as refused:
        await workspace_admin.rotate(MAILBOX)
    assert refused.value.code == "workspace_no_key"
    assert "ключ Workspace не налаштовано" in refused.value.detail


@pytest.mark.parametrize(
    ("failing", "status", "code", "words"),
    [
        ("update", 403, "workspace_outside_scope", "адреса не в підрозділі «Спільні скриньки»"),
        ("get", 403, "workspace_outside_scope", "пароль особистої скриньки ERP не змінює"),
        ("get", 404, "workspace_not_found", "акаунт sklad@prometeya.test не знайдено"),
        ("update", 500, "workspace_failed", "Google не відповів (HTTP 500)"),
    ],
)
async def test_googles_refusals_are_typed(directory, failing, status, code, words):
    directory.outcomes[failing] = http_error(status)
    with pytest.raises(WorkspaceRefusalError) as refused:
        await workspace_admin.rotate(MAILBOX)
    assert refused.value.code == code
    assert words in refused.value.detail
    assert "signOut" not in directory.names()


@pytest.mark.parametrize(
    ("address", "protected", "code"),
    [
        (SUBJECT, [], "workspace_protected"),
        (f"owner@{DOMAIN}", [f"Owner@{DOMAIN}"], "workspace_protected"),
        ("sklad@gmail.com", [], "workspace_outside_domain"),
        ("not an address", [], "workspace_bad_address"),
    ],
)
async def test_targets_that_are_never_asked_about(directory, address, protected, code):
    with pytest.raises(WorkspaceRefusalError) as refused:
        await workspace_admin.rotate(address, protected=protected)
    assert refused.value.code == code
    assert directory.calls == []


async def test_an_admin_account_is_read_and_left_alone(directory):
    directory.user = {"primaryEmail": MAILBOX, "isAdmin": True}
    with pytest.raises(WorkspaceRefusalError) as refused:
        await workspace_admin.rotate(MAILBOX)
    assert refused.value.code == "workspace_protected"
    assert "цей акаунт не змінюється автоматично" in refused.value.detail
    assert directory.names() == ["get"]


async def test_a_failed_sign_out_still_hands_back_the_password(directory):
    directory.outcomes["signOut"] = http_error(503)
    result = await workspace_admin.rotate(MAILBOX)
    assert result.signed_out is False
    assert len(result.password) == 20


async def test_quarantine_refuses_before_google(directory, monkeypatch):
    monkeypatch.setenv("QUARANTINE", "1")
    with pytest.raises(WorkspaceRefusalError) as refused:
        await workspace_admin.rotate(MAILBOX)
    assert refused.value.code == "workspace_quarantine"
    assert directory.calls == []


# --------------------------------------------------------------------------
# The schema
# --------------------------------------------------------------------------


def test_the_two_new_checks_have_their_sentences():
    assert CONSTRAINT_MESSAGES["ck_shared_accesses_api_google_address"] == (
        "Для автоматичної зміни пароля вкажіть адресу акаунта Google"
    )
    assert CONSTRAINT_MESSAGES["ck_shared_accesses_address_format"] == (
        "Адреса акаунта має вигляд name@domain"
    )


async def _refused(db, sql: str, params: dict) -> str:
    try:
        async with db.begin_nested():
            await db.execute(text(sql), params)
    except IntegrityError as error:
        return error.orig.diag.constraint_name  # type: ignore[union-attr]
    raise AssertionError(f"not refused: {sql}")


@pytest.mark.db
async def test_the_schema_refuses_a_rotation_without_its_account(db, make_worker):
    owner = await make_worker("super_admin")
    insert = (
        "INSERT INTO shared_accesses (name, kind, rotation, owner_worker_id, account_address) "
        "VALUES (:name, 'mailbox', :rotation, :owner, :address)"
    )
    base = {"name": "Пошта складу", "rotation": "api_google", "owner": owner.id}
    assert await _refused(db, insert, base | {"address": None}) == (
        "ck_shared_accesses_api_google_address"
    )
    assert await _refused(db, insert, base | {"address": "sklad at prometeya"}) == (
        "ck_shared_accesses_address_format"
    )
    assert await _refused(db, insert, base | {"address": "a b@c"}) == (
        "ck_shared_accesses_address_format"
    )
    await db.execute(text(insert), base | {"address": MAILBOX})
    await db.execute(text(insert), base | {"name": "Ключ", "rotation": "retrieve", "address": None})


# --------------------------------------------------------------------------
# The routes
# --------------------------------------------------------------------------


class _EmailEdit:
    """What «Мій профіль» sends when only the e-mail changes."""

    def __init__(self, email):
        self.phone = None
        self.email = email
        self.model_fields_set = {"email"}


async def _leaver_holding_a_mailbox(db, make_worker, *, email=None, edited_to=None, boss=None):
    boss = boss or await make_worker("super_admin")
    owner = await make_worker("sub_admin", full_name="Власник Скриньки")
    leaver = await make_worker(full_name="Пішов Петро", email=email)
    if edited_to is not None:
        # The person's own edit in «Мій профіль», journaled as it is on the plant.
        await update_own_contacts(db, leaver, _EmailEdit(edited_to))
    access = SharedAccess(
        name="Пошта складу",
        kind="mailbox",
        rotation="api_google",
        account_address=MAILBOX,
        owner_worker_id=owner.id,
    )
    db.add(access)
    await db.flush()
    db.add(SharedAccessHolder(access_id=access.id, worker_id=leaver.id, granted_at=now_kyiv()))
    await db.flush()
    await archive(db, leaver, actor=boss, reason=DISMISSED)
    await db.commit()
    row = (
        await db.execute(select(Offboarding).where(Offboarding.worker_id == leaver.id))
    ).scalar_one()
    steps = list(
        (
            await db.execute(
                select(OffboardingStep)
                .where(OffboardingStep.offboarding_id == row.id)
                .order_by(OffboardingStep.id)
            )
        )
        .scalars()
        .all()
    )
    return boss, leaver, access, row, steps


async def _texts(db) -> list[str]:
    plant = (await db.execute(select(AdminActionLog.description))).scalars().all()
    person = (await db.execute(select(WorkerJournalEntry.details))).scalars().all()
    return [*plant, *person]


@pytest.mark.db
async def test_rotate_hands_the_password_once_and_writes_it_nowhere(
    db, client, make_worker, auth_cookie, directory
):
    boss, leaver, access, _, steps = await _leaver_holding_a_mailbox(db, make_worker)
    step = next(s for s in steps if s.kind == "access")

    listed = await client.get(f"{BASE}/offboardings", headers=auth_cookie(boss))
    shown = next(s for s in listed.json()["data"][0]["steps"] if s["id"] == step.id)
    assert shown["auto"] == "rotate" and shown["account"] == MAILBOX

    response = await client.post(
        f"{BASE}/{access.id}/rotate", json={"step_id": step.id}, headers=auth_cookie(boss)
    )
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    data = response.json()["data"]
    password = data["password"]
    assert len(password) == 20
    assert data["signed_out"] is True and data["step_closed"] is True
    assert data["checklist_closed"] is True

    closed = await db.get(OffboardingStep, step.id, populate_existing=True)
    assert closed.status == "done" and closed.note == "змінено автоматично"
    assert (await db.get(SharedAccess, access.id, populate_existing=True)).last_rotated_at
    holder = (
        await db.execute(
            select(SharedAccessHolder)
            .where(SharedAccessHolder.worker_id == leaver.id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    assert holder.revoked_at is not None

    said = await _texts(db)
    assert any(t.startswith(f"Пароль акаунта {MAILBOX} змінено автоматично") for t in said)
    assert not [t for t in said if password in t]
    dump = (
        await db.execute(
            text(
                "SELECT row_to_json(a)::text FROM shared_accesses a "
                "UNION ALL SELECT row_to_json(s)::text FROM offboarding_steps s"
            )
        )
    ).scalars()
    assert not [line for line in dump if password in line]

    again = await client.post(
        f"{BASE}/{access.id}/rotate", json={"step_id": step.id}, headers=auth_cookie(boss)
    )
    assert again.status_code == 409
    assert directory.names().count("update") == 1, "a closed step never asks Google again"


@pytest.fixture
def outbox(monkeypatch):
    sent: list[tuple[str, str]] = []

    async def record(chat_id, text, **kwargs):
        sent.append((chat_id, text))
        return True

    monkeypatch.setattr(offboarding, "send_message", record)
    return sent


@pytest.mark.db
async def test_every_rotation_tells_the_director_without_the_password(
    db, client, make_worker, auth_cookie, directory, outbox
):
    boss = await make_worker("super_admin", full_name="Директор Іван", tg_chat_id="5100001")
    _, _, access, _, steps = await _leaver_holding_a_mailbox(db, make_worker, boss=boss)
    step = next(s for s in steps if s.kind == "access")

    response = await client.post(
        f"{BASE}/{access.id}/rotate", json={"step_id": step.id}, headers=auth_cookie(boss)
    )
    assert response.status_code == 200, response.text
    password = response.json()["data"]["password"]
    lines = [text for chat, text in outbox if chat == "5100001"]
    assert len(lines) == 1
    assert lines[0].startswith(f"Пароль скриньки {MAILBOX} змінено - Директор Іван, ")
    hhmm = lines[0].rsplit(", ", 1)[1]
    assert len(hhmm) == 5 and hhmm[2] == ":"
    assert not [text for _, text in outbox if password in text]


@pytest.mark.db
async def test_a_refused_rotation_tells_nobody(
    db, client, make_worker, auth_cookie, directory, outbox
):
    boss = await make_worker("super_admin", tg_chat_id="5100002")
    _, _, access, _, steps = await _leaver_holding_a_mailbox(db, make_worker, boss=boss)
    step = next(s for s in steps if s.kind == "access")
    directory.outcomes["update"] = http_error(403)
    response = await client.post(
        f"{BASE}/{access.id}/rotate", json={"step_id": step.id}, headers=auth_cookie(boss)
    )
    assert response.status_code == 409
    assert outbox == []


@pytest.mark.db
async def test_the_belt_refuses_a_persons_address_before_google(
    db, client, make_worker, auth_cookie, directory
):
    boss, _, access, _, steps = await _leaver_holding_a_mailbox(db, make_worker)
    # Somebody typed a colleague's personal mailbox into a shared access.
    await make_worker(full_name="Колега Ольга", email=f"Olha@{DOMAIN}")
    access.account_address = f"olha@{DOMAIN}"
    await db.commit()
    step = next(s for s in steps if s.kind == "access")

    response = await client.post(
        f"{BASE}/{access.id}/rotate", json={"step_id": step.id}, headers=auth_cookie(boss)
    )
    assert response.status_code == 409
    assert response.json()["detail"] == "Це адреса людини, не спільної скриньки"
    assert directory.calls == [] and directory.built == []
    assert (await db.get(OffboardingStep, step.id, populate_existing=True)).status == "open"


@pytest.mark.db
async def test_without_the_key_the_step_stays_manual(db, client, make_worker, auth_cookie):
    boss, _, access, _, steps = await _leaver_holding_a_mailbox(db, make_worker)
    step = next(s for s in steps if s.kind == "access")

    listed = await client.get(f"{BASE}/offboardings", headers=auth_cookie(boss))
    shown = next(s for s in listed.json()["data"][0]["steps"] if s["id"] == step.id)
    assert shown["auto"] is None and shown["can_act"] is True

    response = await client.post(
        f"{BASE}/{access.id}/rotate", json={"step_id": step.id}, headers=auth_cookie(boss)
    )
    assert response.status_code == 409
    assert "ключ Workspace не налаштовано" in response.json()["detail"]
    assert (await db.get(OffboardingStep, step.id, populate_existing=True)).status == "open"
    assert (await db.get(SharedAccess, access.id, populate_existing=True)).last_rotated_at is None


@pytest.mark.db
async def test_googles_403_leaves_everything_as_it_was(
    db, client, make_worker, auth_cookie, directory
):
    boss, _, access, _, steps = await _leaver_holding_a_mailbox(db, make_worker)
    step = next(s for s in steps if s.kind == "access")
    directory.outcomes["update"] = http_error(403)

    response = await client.post(
        f"{BASE}/{access.id}/rotate", json={"step_id": step.id}, headers=auth_cookie(boss)
    )
    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Google відмовив: адреса не в підрозділі «Спільні скриньки» - пароль особистої "
        "скриньки ERP не змінює"
    )
    assert (await db.get(OffboardingStep, step.id, populate_existing=True)).status == "open"
    assert (await db.get(SharedAccess, access.id, populate_existing=True)).last_rotated_at is None


@pytest.mark.db
async def test_a_failed_sign_out_keeps_the_step_open(
    db, client, make_worker, auth_cookie, directory
):
    boss, _, access, _, steps = await _leaver_holding_a_mailbox(db, make_worker)
    step = next(s for s in steps if s.kind == "access")
    directory.outcomes["signOut"] = http_error(500)

    response = await client.post(
        f"{BASE}/{access.id}/rotate", json={"step_id": step.id}, headers=auth_cookie(boss)
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["signed_out"] is False and data["step_closed"] is False
    assert len(data["password"]) == 20
    assert (await db.get(OffboardingStep, step.id, populate_existing=True)).status == "open"
    assert (await db.get(SharedAccess, access.id, populate_existing=True)).last_rotated_at


@pytest.mark.db
async def test_a_step_of_another_access_is_refused(db, client, make_worker, auth_cookie, directory):
    boss, _, access, _, steps = await _leaver_holding_a_mailbox(db, make_worker)
    sessions = next(s for s in steps if s.kind == "sessions")
    response = await client.post(
        f"{BASE}/{access.id}/rotate", json={"step_id": sessions.id}, headers=auth_cookie(boss)
    )
    assert response.status_code == 409  # a done step is closed before anything else
    access_step = next(s for s in steps if s.kind == "access")
    response = await client.post(
        f"{BASE}/{access.id + 9999}/rotate",
        json={"step_id": access_step.id},
        headers=auth_cookie(boss),
    )
    assert response.status_code == 422
    assert directory.calls == []


@pytest.mark.db
async def test_the_leavers_own_account_is_a_hand_step_with_its_provenance(
    db, client, make_worker, auth_cookie, directory
):
    boss, leaver, _, row, steps = await _leaver_holding_a_mailbox(
        db, make_worker, email=f"old@{DOMAIN}", edited_to=f"Petro@{DOMAIN}"
    )
    google = next(s for s in steps if s.kind == "google")
    assert google.title == f"Призупинити акаунт Google: petro@{DOMAIN}"
    assert google.status == "open"

    listed = await client.get(f"{BASE}/offboardings", headers=auth_cookie(boss))
    shown = next(s for s in listed.json()["data"][0]["steps"] if s["id"] == google.id)
    assert shown["auto"] is None, "no automatic button, with the key in place"
    assert shown["can_act"] is True
    facts = shown["google_account"]
    assert facts["address"] == f"petro@{DOMAIN}"
    assert facts["console_url"] == f"https://admin.google.com/ac/users?q=petro@{DOMAIN}"
    assert facts["changed_by"] == "Пішов Петро", "he changed it himself in «Мій профіль»"
    assert facts["changed_at"]

    gone = await client.post(f"{BASE}/steps/{google.id}/suspend", headers=auth_cookie(boss))
    assert gone.status_code == 404
    assert directory.calls == [] and directory.built == []

    done = await client.post(f"{BASE}/steps/{google.id}/done", headers=auth_cookie(boss))
    assert done.status_code == 200, done.text
    await restore_worker(db, leaver.id, boss)
    assert directory.calls == [], "a restore never un-suspends"
    said = await _texts(db)
    assert any("акаунт Google лишається призупиненим" in t for t in said)
    assert (await db.get(Offboarding, row.id, populate_existing=True)).status == "cancelled"


@pytest.mark.db
async def test_an_address_never_edited_says_so(db, client, make_worker, auth_cookie, directory):
    boss, _, _, _, steps = await _leaver_holding_a_mailbox(db, make_worker, email=f"petro@{DOMAIN}")
    google = next(s for s in steps if s.kind == "google")
    listed = await client.get(f"{BASE}/offboardings", headers=auth_cookie(boss))
    shown = next(s for s in listed.json()["data"][0]["steps"] if s["id"] == google.id)
    assert shown["google_account"]["changed_by"] is None
    assert shown["google_account"]["changed_at"] is None
    access_step = next(s for s in listed.json()["data"][0]["steps"] if s["kind"] == "access")
    assert access_step["google_account"] is None


@pytest.mark.db
async def test_a_hidden_leavers_own_edit_is_masked_below_the_stealth_gate(db, make_worker):
    leaver = await make_worker(full_name="Прихований Петро", is_hidden=True, email=f"a@{DOMAIN}")
    await update_own_contacts(db, leaver, _EmailEdit(f"b@{DOMAIN}"))

    below = await offboarding._email_provenance(db, leaver, visible=False)
    assert below["changed_by"] == offboarding.HIDDEN_NAME
    assert below["changed_at"], "the time is never masked"
    above = await offboarding._email_provenance(db, leaver, visible=True)
    assert above["changed_by"] == "Прихований Петро"


@pytest.mark.db
async def test_a_hidden_actor_named_in_the_line_is_masked_too(db, make_worker):
    leaver = await make_worker(full_name="Видимий Петро", email=f"a@{DOMAIN}")
    await make_worker("super_admin", full_name="Прихований Директор", is_hidden=True)
    db.add(
        WorkerJournalEntry(
            worker_id=leaver.id,
            actor_name="Прихований Директор",
            action_type="profile",
            details=f"Змінено картку: пошту: 'a@{DOMAIN}' на 'b@{DOMAIN}'",
        )
    )
    await db.flush()

    below = await offboarding._email_provenance(db, leaver, visible=False)
    assert below["changed_by"] == offboarding.HIDDEN_NAME
    above = await offboarding._email_provenance(db, leaver, visible=True)
    assert above["changed_by"] == "Прихований Директор"


@pytest.mark.db
async def test_a_visible_actor_is_named_to_every_reader(db, make_worker):
    leaver = await make_worker(full_name="Видимий Петро", email=f"a@{DOMAIN}")
    await update_own_contacts(db, leaver, _EmailEdit(f"b@{DOMAIN}"))

    below = await offboarding._email_provenance(db, leaver, visible=False)
    assert below["changed_by"] == "Видимий Петро"


# «Ж-15c»: the step's title is stored with the address in it, and the person may
# be hidden after the archive. Whoever reads it is told what he may read now.
ADDRESS = f"petro@{DOMAIN}"


@pytest.fixture
def outbox(monkeypatch):
    sent: list[tuple[str, str]] = []

    async def record(chat_id, text, **kwargs):
        sent.append((str(chat_id), text))
        return True

    monkeypatch.setattr(offboarding, "send_message", record)
    return sent


async def _an_hr_officer(make_worker, chat):
    return await make_worker("hr", tg_chat_id=chat, granted_permissions=["manage_accesses"])


async def _google_titles(client, auth_cookie, reader) -> list[str]:
    listed = await client.get(f"{BASE}/offboardings", headers=auth_cookie(reader))
    assert listed.status_code == 200, listed.text
    return [
        step["title"]
        for row in listed.json()["data"]
        for step in row["steps"]
        if step["kind"] == "google"
    ]


@pytest.mark.db
@pytest.mark.parametrize("hidden", [False, True])
async def test_the_address_of_a_leaver_hidden_afterwards_leaves_the_title(
    db, client, make_worker, auth_cookie, directory, hidden
):
    boss, leaver, _, _, _ = await _leaver_holding_a_mailbox(db, make_worker, email=ADDRESS)
    officer = await _an_hr_officer(make_worker, "5100001")
    leaver.is_hidden = hidden
    await db.commit()

    named, bare = f"Призупинити акаунт Google: {ADDRESS}", "Призупинити акаунт Google"
    assert await _google_titles(client, auth_cookie, boss) == [named]
    assert await _google_titles(client, auth_cookie, officer) == [bare if hidden else named]


@pytest.mark.db
@pytest.mark.parametrize("hidden", [False, True])
async def test_the_morning_messages_leave_out_the_address_of_a_hidden_leaver(
    db, make_worker, directory, outbox, hidden
):
    """The step's assignee and the keepers' summary, each below the gate and above it."""
    boss = await make_worker("super_admin", tg_chat_id="5100002")
    officer = await _an_hr_officer(make_worker, "5100003")
    keeper = await make_worker("sub_admin", tg_chat_id="5100004")
    _, leaver, _, _, steps = await _leaver_holding_a_mailbox(
        db, make_worker, email=ADDRESS, boss=boss
    )
    google = next(step for step in steps if step.kind == "google")
    google.assignee_worker_id = keeper.id
    leaver.is_hidden = hidden
    await db.commit()

    counts = await offboarding.send_overdue_reminders(db, moment=now_kyiv() + timedelta(hours=36))

    assert (counts["assignees"], counts["summaries"]) == (2, 2), counts
    to_keeper = [text for chat, text in outbox if chat == "5100004"]
    to_officer = [text for chat, text in outbox if chat == "5100003"]
    to_boss = [text for chat, text in outbox if chat == "5100002"]
    assert (len(to_keeper), len(to_officer)) == (1, 1)
    for text in (*to_keeper, *to_officer):
        assert "Призупинити акаунт Google" in text
        assert (ADDRESS in text) is not hidden
    assert any(ADDRESS in text for text in to_boss), "rank 5 reads the address as before"


@pytest.mark.db
async def test_an_address_outside_the_domain_gets_no_step(db, make_worker, directory):
    *_, steps = await _leaver_holding_a_mailbox(db, make_worker, email="petro@gmail.com")
    assert "google" not in [s.kind for s in steps]


@pytest.mark.db
async def test_no_subject_means_no_google_step(db, make_worker):
    *_, steps = await _leaver_holding_a_mailbox(db, make_worker, email=f"petro@{DOMAIN}")
    assert "google" not in [s.kind for s in steps]


@pytest.mark.db
async def test_the_owner_is_never_rotated(db, make_worker, directory):
    boss = await make_worker("super_admin")
    if await db.get(Worker, offboarding.OWNER_WORKER_ID) is None:
        # An empty test database has no card 1; the plant's always does.
        db.add(
            Worker(
                id=offboarding.OWNER_WORKER_ID,
                full_name="Власник",
                unique_code="I5C-OWNER",
                system_role="super_admin",
                email=f"owner@{DOMAIN}",
            )
        )
        await db.flush()
    owner = await db.get(Worker, offboarding.OWNER_WORKER_ID)
    if not owner.email:
        owner.email = f"owner@{DOMAIN}"
        await db.flush()
    leaver = await make_worker(full_name="Пішов Петро")
    access = SharedAccess(
        name="Пошта власника",
        kind="mailbox",
        rotation="api_google",
        account_address=owner.email,
        owner_worker_id=boss.id,
    )
    db.add(access)
    await db.flush()
    row = Offboarding(worker_id=leaver.id, archived_at=now_kyiv())
    db.add(row)
    await db.flush()
    step = OffboardingStep(
        offboarding_id=row.id,
        title="Змінити пароль: Пошта власника",
        kind="access",
        access_id=access.id,
        assignee_worker_id=boss.id,
        status="open",
        due_at=now_kyiv(),
    )
    db.add(step)
    await db.flush()
    with pytest.raises(WorkspaceRefusalError):
        await offboarding.rotate_access(db, boss, access.id, step.id)
    assert directory.calls == []
    assert await offboarding._protected_addresses(db) == [owner.email]


@pytest.mark.db
async def test_the_shift_lead_is_refused_every_new_door(
    db, client, make_worker, auth_cookie, directory
):
    _, _, access, _, steps = await _leaver_holding_a_mailbox(
        db, make_worker, email=f"petro@{DOMAIN}"
    )
    lead = await make_worker("shift_lead")
    headers = auth_cookie(lead)
    step = next(s for s in steps if s.kind == "access")

    assert (
        await client.post(f"{BASE}/{access.id}/rotate", json={"step_id": step.id}, headers=headers)
    ).status_code == 403
    assert (
        await client.patch(f"{BASE}/{access.id}", json={"notes": "x"}, headers=headers)
    ).status_code == 403
    assert directory.calls == []


@pytest.mark.db
async def test_the_address_field_and_the_edit(db, client, make_worker, auth_cookie):
    director = await make_worker("super_admin")
    keeper = await make_worker("sub_admin", full_name="Комірник Олег")
    other = await make_worker("sub_admin", full_name="Бухгалтер Ірина")
    headers = auth_cookie(director)
    body = {"name": "Пошта складу", "kind": "mailbox", "owner_worker_id": keeper.id}

    missing = await client.post(BASE, json=body | {"rotation": "api_google"}, headers=headers)
    assert missing.status_code == 422
    assert missing.json()["detail"] == (
        "Для автоматичної зміни пароля вкажіть адресу акаунта Google"
    )
    bad = await client.post(
        BASE,
        json=body | {"rotation": "api_google", "account_address": "sklad"},
        headers=headers,
    )
    assert bad.json()["detail"] == "Адреса акаунта має вигляд name@domain"
    created = await client.post(
        BASE,
        json=body | {"rotation": "api_google", "account_address": " SKLAD@Prometeya.test "},
        headers=headers,
    )
    assert created.status_code == 200, created.text
    access_id = created.json()["data"]["id"]

    registry = (await client.get(BASE, headers=headers)).json()["data"]
    assert registry["accesses"][0]["account_address"] == MAILBOX
    assert registry["workspace"] == {"ready": False, "domain": None}

    edited = await client.patch(
        f"{BASE}/{access_id}",
        json={"name": "Пошта складу (Дніпро)", "owner_worker_id": other.id, "notes": "з 01.11"},
        headers=headers,
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["data"]["changed"] == ["name", "owner_worker_id", "notes"]
    row = await db.get(SharedAccess, access_id, populate_existing=True)
    assert row.name == "Пошта складу (Дніпро)" and row.owner_worker_id == other.id
    assert row.account_address == MAILBOX, "a field not sent is left as it was"
    said = await _texts(db)
    assert (
        "Змінено доступ «Пошта складу»: назва «Пошта складу» → «Пошта складу (Дніпро)»; "
        "відповідальний - Бухгалтер Ірина; примітка"
    ) in said
    assert "Призначено відповідальною особою за доступ «Пошта складу (Дніпро)»" in said

    cleared = await client.patch(
        f"{BASE}/{access_id}", json={"account_address": ""}, headers=headers
    )
    assert cleared.status_code == 422, "an automatic rotation keeps its account"
    manual = await client.patch(
        f"{BASE}/{access_id}", json={"rotation": "manual", "account_address": None}, headers=headers
    )
    assert manual.status_code == 200, manual.text
    same = await client.patch(f"{BASE}/{access_id}", json={"rotation": "manual"}, headers=headers)
    assert same.status_code == 422
    assert same.json()["detail"] == "Нічого не змінено - поля такі самі, як були"

    await client.post(BASE, json=body | {"name": "Друга", "rotation": "manual"}, headers=headers)
    taken = await client.patch(f"{BASE}/{access_id}", json={"name": "Друга"}, headers=headers)
    assert taken.status_code == 409
    assert taken.json()["detail"] == "Доступ з такою назвою вже є"
