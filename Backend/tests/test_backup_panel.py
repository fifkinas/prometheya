"""
The «Резервна копія» card's three routes («И-1», 18.10.2026).

What is pinned: the door is the programmer's card and nobody else's, the
director and the shift lead included (both hold MANAGE_SYSTEM); a pressed copy
runs the night's job once, under the lock, and leaves `backup:last` behind; a
second press, a quarantined server and a missing key are refused in words; the
download is the night's sealing and nothing else, and leaves no file behind.

The review fixes of 19.10.2026: the download is a POST that seals and answers
a token, then a GET by it (every refusal reaches the card as a sentence, never
as a tab of JSON); the lock is let go when the journal write fails; somebody
else's refused calls spend none of the programmer's buckets; the fetch refuses
under view-as.

Every outbound arm is stubbed exactly as in test_backup_job.py: pg_dump, Drive,
the restore check, Telegram. The download keeps the real crypto, because «it
decrypts back to the dump» is the claim.
"""

import asyncio
import json
import os
import secrets
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import select

from api.routers.director import BACKUP_GONE_REFUSAL, BACKUP_VIEW_AS_REFUSAL
from core.backup_crypto import decrypt_file
from core.security import VIEW_AS_WRITE_REFUSAL
from database.models import AdminActionLog
from services import backup_job, scheduler_service
from services.gdrive_service import DriveUpload

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

STATE = "/api/v1/director/backup"
RUN = "/api/v1/director/backup/run"
DOWNLOAD = "/api/v1/director/backup/download"

DUMP = b"-- dump --\n" * 200
NO_SUCH_TOKEN = "0" * 32


def _leftovers() -> list[Path]:
    return list(Path("/tmp").glob("prometheya_db_backup_*_manual_*"))


class _Handle:
    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *exc):
        return False


@pytest.fixture(autouse=True)
def backup_redis():
    """The job's two keys and the three buckets, empty around every test.

    The database is rolled back between tests, Redis is not; and the run and
    the download allow three a hour, which this file alone spends in a minute.
    """
    import redis as redis_sync

    client = redis_sync.from_url(
        os.getenv("REDIS_URL", "redis://localhost:6379/0"), decode_responses=True
    )

    def clear():
        client.delete(backup_job.BACKUP_LAST_KEY, backup_job.BACKUP_RUNNING_KEY)
        for key in client.scan_iter("rl:backup_*"):
            client.delete(key)

    clear()
    yield client
    clear()
    client.close()


@pytest.fixture
def job(db, monkeypatch):
    """The job with its outside world stubbed; records what it was asked to do."""
    state = {"calls": [], "started_by": []}
    key = secrets.token_urlsafe(24)

    async def fake_run(args, env):
        state["calls"].append(args[0])
        if args[0] == "pg_dump":
            Path(args[args.index("-f") + 1]).write_bytes(DUMP)
        return 0, "", ""

    def fake_upload(fileobj, name, folder):
        state["calls"].append("upload")
        return DriveUpload("https://drive.example/backup", "file-1")

    async def fake_verify(parsed, env, enc_path, passphrase):
        return "✅ Копію перевірено відновленням: 20 таблиць, 999 рядків."

    async def swallow(chat_ids, text, document=None):
        return None

    import services.gdrive_service as gdrive

    real_job = backup_job.auto_backup_database

    async def spy(started_by=None, *, claimed=False):
        state["started_by"].append(started_by)
        return await real_job(started_by, claimed=claimed)

    monkeypatch.setattr(backup_job, "auto_backup_database", spy)
    monkeypatch.setattr(backup_job, "_run", fake_run)
    monkeypatch.setattr(backup_job, "_verify_backup_restores", fake_verify)
    monkeypatch.setattr(backup_job, "AsyncSessionLocal", lambda: _Handle(db))
    monkeypatch.setattr(backup_job, "notify_chats", swallow)
    monkeypatch.setattr(backup_job, "BACKUP_ENCRYPTION_KEY", key)
    monkeypatch.setattr(gdrive, "upload_backup_to_drive", fake_upload)
    monkeypatch.setattr(gdrive, "prune_old_backups", lambda folder, days, minimum: 0)
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://admin:x@db:5432/factory_db")
    state["key"] = key
    return state


async def _journal(db) -> list[str]:
    rows = await db.execute(
        select(AdminActionLog.description).where(AdminActionLog.action_type == "Резервна копія")
    )
    return list(rows.scalars())


@pytest.mark.parametrize("role", ["super_admin", "shift_lead"])
async def test_the_director_and_the_shift_lead_meet_the_programmers_door(
    role, client, db, make_worker, auth_cookie, job
):
    # Both hold MANAGE_SYSTEM, which opens every other card in «Система».
    person = await make_worker(role=role)
    headers = auth_cookie(person)

    for method, url in (
        ("GET", STATE),
        ("POST", RUN),
        ("POST", DOWNLOAD),
        ("GET", f"{DOWNLOAD}/{NO_SUCH_TOKEN}"),
    ):
        res = await client.request(method, url, headers=headers)
        assert res.status_code == 403, (method, url)
        assert res.json()["detail"] == "Резервні копії бази робить і завантажує лише програміст"

    assert job["calls"] == [], "a refused press must not reach pg_dump"
    assert await _journal(db) == []


async def test_the_programmer_reads_the_card_and_an_empty_redis_is_two_nulls(
    client, make_worker, auth_cookie
):
    programmer = await make_worker(role="programmer")

    res = await client.get(STATE, headers=auth_cookie(programmer))

    assert res.status_code == 200
    data = res.json()["data"]
    assert data["running"] is None
    assert data["last"] is None
    # The job's own constants, not a copy of them.
    assert data["schedule"] == ["04:00", "18:10"]
    assert data["keep_days"] == backup_job.BACKUP_KEEP_DAYS
    assert data["keep_minimum"] == backup_job.BACKUP_KEEP_MINIMUM
    assert data["key_set"] is bool(backup_job.BACKUP_ENCRYPTION_KEY)
    # conftest points both credential paths at nothing («И-7a»).
    assert data["drive"] == {"kind": "none", "email": None, "key_id": None}
    # No vault watched here (no VAULT_ALIVE_URL): the card has no vault line.
    assert data["vault_copy"] is None


async def test_the_card_lists_the_copies_that_wait_on_the_server(
    client, make_worker, auth_cookie, monkeypatch, tmp_path
):
    """«И-13», P-170 D10: read from the spool at request time; empty is an empty list."""
    programmer = await make_worker(role="programmer")
    monkeypatch.setattr(backup_job, "BACKUP_SPOOL_DIR", tmp_path)

    data = (await client.get(STATE, headers=auth_cookie(programmer))).json()["data"]
    assert data["kept"] == []

    sealed = tmp_path / "prometheya_db_backup_2026-11-27_18-10.sql.enc"
    sealed.write_bytes(b"x" * 2048)
    (tmp_path / f"{sealed.name}.json").write_text(
        json.dumps(
            {
                "made_at": "2026-11-27T18:10:00+02:00",
                "reason": "Google Диск не відповідає (тайм-аут), спроб: 3",
                "next_try_at": "2026-11-27T18:12:00+02:00",
            }
        ),
        encoding="utf-8",
    )
    data = (await client.get(STATE, headers=auth_cookie(programmer))).json()["data"]
    assert data["kept"] == [
        {
            "name": sealed.name,
            "made_at": "2026-11-27T18:10:00+02:00",
            "size_bytes": 2048,
            "reason": "Google Диск не відповідає (тайм-аут), спроб: 3",
            "next_try_at": "2026-11-27T18:12:00+02:00",
        }
    ]


async def test_the_card_says_the_vault_copy_is_not_configured_before_its_key(
    client, make_worker, auth_cookie, monkeypatch, tmp_path
):
    """«И-5a-quiet»: before «Ш-15» the card reads the step, not an outage."""
    from services import heartbeat, vault_backup

    programmer = await make_worker(role="programmer")
    monkeypatch.setenv("VAULT_ALIVE_URL", "http://vault.invalid/alive")
    monkeypatch.setattr(vault_backup, "VAULT_BACKUPS_DIR", tmp_path)

    data = (await client.get(STATE, headers=auth_cookie(programmer))).json()["data"]
    assert data["vault_copy"] == {
        "state": "not_configured",
        "words": heartbeat.VAULT_COPY_NOT_CONFIGURED,
    }

    # Once the sidecar has run (its start marker is there) a missing copy is down.
    (tmp_path / vault_backup.SIDECAR_STARTED).write_text("x\n", encoding="ascii")
    data = (await client.get(STATE, headers=auth_cookie(programmer))).json()["data"]
    assert data["vault_copy"]["state"] == "down"


async def test_the_card_names_the_drive_identity_and_never_the_key(
    client, make_worker, auth_cookie, monkeypatch, tmp_path
):
    """«И-7a»: which identity the uploads go out under, read from the file alone."""
    import services.gdrive_service as gdrive

    programmer = await make_worker(role="programmer")
    account = tmp_path / "service-account.json"
    token = tmp_path / "token.json"
    monkeypatch.setattr(gdrive, "SA_FILE", account)
    monkeypatch.setattr(gdrive, "TOKEN_FILE", token)

    token.write_text("{}", encoding="utf-8")
    legacy = (await client.get(STATE, headers=auth_cookie(programmer))).json()["data"]
    # A key made for this run: identity() runs the chooser's loader on the
    # file, so it has to be one the loader accepts.
    material = (
        rsa.generate_private_key(public_exponent=65537, key_size=2048)
        .private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        .decode("ascii")
    )
    account.write_text(
        json.dumps(
            {
                "client_email": "prometheya-backup@plant-project.iam.gserviceaccount.com",
                "private_key_id": "3f9a1c2e7b6d5a4c",
                "private_key": material,
                "token_uri": "https://oauth2.googleapis.com/token",
            }
        ),
        encoding="utf-8",
    )
    res = await client.get(STATE, headers=auth_cookie(programmer))

    assert legacy["drive"] == {"kind": "oauth_token", "email": None, "key_id": None}
    assert res.json()["data"]["drive"] == {
        "kind": "service_account",
        "email": "prometheya-backup@plant-project.iam.gserviceaccount.com",
        "key_id": "3f9a1c2e",
    }
    # The start of the key id, enough to find it in IAM; never the key, never all of the id.
    # One line of the key's body: the response is JSON, so the PEM whole would
    # be escaped and could never match.
    assert material.splitlines()[3] not in res.text
    assert "3f9a1c2e7b6d5a4c" not in res.text


async def test_the_card_learns_whether_the_key_is_there_and_never_the_key(
    client, make_worker, auth_cookie, job, monkeypatch
):
    programmer = await make_worker(role="programmer")

    with_key = await client.get(STATE, headers=auth_cookie(programmer))
    monkeypatch.setattr(backup_job, "BACKUP_ENCRYPTION_KEY", None)
    without = await client.get(STATE, headers=auth_cookie(programmer))

    assert with_key.json()["data"]["key_set"] is True
    assert job["key"] not in with_key.text
    assert without.json()["data"]["key_set"] is False


async def test_the_card_says_the_jobs_own_no_key_sentence():
    """With `key_set` false the card prints the job's refusal word for word."""
    for candidate in Path(__file__).resolve().parents:
        panel = candidate / "Frontend/src/features/control-panel/sections/system/BackupPanel.tsx"
        if panel.is_file():
            break
    else:
        pytest.skip("the frontend is not in the backend image -- run pytest from a checkout")
    assert backup_job.NO_KEY_REFUSAL in panel.read_text(encoding="utf-8")


async def test_a_press_runs_the_job_once_and_leaves_its_outcome(
    client, db, make_worker, auth_cookie, job, backup_redis
):
    programmer = await make_worker(role="programmer", full_name="Програміст Тест")

    res = await client.post(RUN, headers=auth_cookie(programmer))

    assert res.status_code == 202
    assert res.json()["started"] is True
    # The background task has finished by the time the test client returns.
    assert job["started_by"] == ["Програміст Тест"]
    assert job["calls"] == ["pg_dump", "upload"]

    last = json.loads(backup_redis.get(backup_job.BACKUP_LAST_KEY))
    assert last["ok"] is True
    assert last["started_by"] == "Програміст Тест"
    assert last["link"] == "https://drive.example/backup"
    assert last["size_bytes"] == len(DUMP)
    assert last["verify_note"] == "Копію перевірено відновленням: 20 таблиць, 999 рядків."
    assert last["error"] is None
    assert backup_redis.get(backup_job.BACKUP_RUNNING_KEY) is None, "the lock is let go"

    assert await _journal(db) == ["Створив копію вручну"]

    # The card now reads what the run left.
    data = (await client.get(STATE, headers=auth_cookie(programmer))).json()["data"]
    assert data["last"]["ok"] is True
    assert data["running"] is None


async def test_a_second_press_under_the_lock_says_who_started_the_first(
    client, db, make_worker, auth_cookie, job, backup_redis
):
    programmer = await make_worker(role="programmer")
    backup_redis.set(
        backup_job.BACKUP_RUNNING_KEY,
        json.dumps({"since": "2026-10-18T23:41:00+03:00", "by": "Програміст Перший"}),
        ex=60,
    )

    res = await client.post(RUN, headers=auth_cookie(programmer))

    assert res.status_code == 409
    assert res.json()["detail"] == "Копія вже створюється - почав Програміст Перший о 23:41"
    assert job["started_by"] == []
    assert await _journal(db) == []

    # And the card shows the run in progress.
    data = (await client.get(STATE, headers=auth_cookie(programmer))).json()["data"]
    assert data["running"] == {"since": "2026-10-18T23:41:00+03:00", "by": "Програміст Перший"}


async def test_a_scheduled_run_in_progress_is_named_as_the_schedule(
    client, make_worker, auth_cookie, job, backup_redis
):
    programmer = await make_worker(role="programmer")
    backup_redis.set(
        backup_job.BACKUP_RUNNING_KEY,
        json.dumps({"since": "2026-10-19T04:00:01+03:00", "by": None}),
        ex=60,
    )

    res = await client.post(RUN, headers=auth_cookie(programmer))

    assert res.status_code == 409
    assert res.json()["detail"] == "Копія вже створюється за розкладом - почалася о 04:00"


async def test_the_standby_makes_no_copies(
    client, db, make_worker, auth_cookie, job, monkeypatch, backup_redis
):
    monkeypatch.setenv("QUARANTINE", "1")
    programmer = await make_worker(role="programmer")

    res = await client.post(RUN, headers=auth_cookie(programmer))

    assert res.status_code == 409
    assert res.json()["detail"] == "На резервній машині копій не створюють"
    assert job["started_by"] == []
    assert backup_redis.get(backup_job.BACKUP_RUNNING_KEY) is None
    assert await _journal(db) == []


async def test_no_key_is_refused_in_the_jobs_own_words(
    client, db, make_worker, auth_cookie, job, monkeypatch
):
    monkeypatch.setattr(backup_job, "BACKUP_ENCRYPTION_KEY", None)
    programmer = await make_worker(role="programmer")

    run = await client.post(RUN, headers=auth_cookie(programmer))
    download = await client.post(DOWNLOAD, headers=auth_cookie(programmer))

    assert run.status_code == 409
    assert run.json()["detail"] == backup_job.NO_KEY_REFUSAL
    assert download.status_code == 409
    assert download.json()["detail"] == backup_job.DOWNLOAD_NO_KEY_REFUSAL
    assert job["calls"] == []
    assert await _journal(db) == []


async def test_the_download_is_the_sealed_dump_and_leaves_nothing_behind(
    client, db, make_worker, auth_cookie, job, tmp_path
):
    programmer = await make_worker(role="programmer")

    sealed_res = await client.post(DOWNLOAD, headers=auth_cookie(programmer))

    assert sealed_res.status_code == 200, sealed_res.text
    token = sealed_res.json()["data"]["token"]
    assert sealed_res.json()["data"]["file_name"].endswith("_manual.sql.enc")
    # Sealed and waiting under its token; the plaintext is already gone.
    [waiting] = _leftovers()
    assert waiting.name.endswith(f"_manual_{token}.sql.enc")

    res = await client.get(f"{DOWNLOAD}/{token}", headers=auth_cookie(programmer))

    assert res.status_code == 200
    disposition = res.headers["content-disposition"]
    assert "prometheya_db_backup_" in disposition
    assert disposition.split('filename="')[1].split('"')[0].endswith("_manual.sql.enc")
    assert res.content != DUMP, "the bytes on the wire are the ciphertext"

    sealed = tmp_path / "copy.sql.enc"
    sealed.write_bytes(res.content)
    plain = tmp_path / "copy.sql"
    decrypt_file(str(sealed), str(plain), job["key"])
    assert plain.read_bytes() == DUMP

    # No Drive, no restore check: pg_dump and nothing else.
    assert job["calls"] == ["pg_dump"]
    # Both temporary files are gone once the response is sent.
    assert _leftovers() == []
    assert await _journal(db) == ["Завантажив копію (.sql.enc)"]

    # A token is good for one fetch.
    again = await client.get(f"{DOWNLOAD}/{token}", headers=auth_cookie(programmer))
    assert again.status_code == 404
    assert again.json()["detail"] == BACKUP_GONE_REFUSAL


async def test_a_copy_nobody_fetched_is_swept_after_its_time(
    client, make_worker, auth_cookie, job, monkeypatch
):
    programmer = await make_worker(role="programmer")
    token = (await client.post(DOWNLOAD, headers=auth_cookie(programmer))).json()["data"]["token"]
    [waiting] = _leftovers()
    old = waiting.stat().st_mtime - backup_job.SEALED_COPY_TTL_SECONDS - 5
    os.utime(waiting, (old, old))

    res = await client.get(f"{DOWNLOAD}/{token}", headers=auth_cookie(programmer))

    assert res.status_code == 404
    assert res.json()["detail"] == BACKUP_GONE_REFUSAL
    assert _leftovers() == []


async def test_a_malformed_token_names_no_file(client, make_worker, auth_cookie, job):
    programmer = await make_worker(role="programmer")

    res = await client.get(f"{DOWNLOAD}/..%2F..%2Fetc%2Fpasswd", headers=auth_cookie(programmer))

    assert res.status_code == 404


async def test_a_failed_dump_leaves_no_file_and_no_journal_line(
    client, db, make_worker, auth_cookie, job, monkeypatch
):
    async def failing_run(args, env):
        return 1, "", "connection refused"

    monkeypatch.setattr(backup_job, "_run", failing_run)
    programmer = await make_worker(role="programmer")

    res = await client.post(DOWNLOAD, headers=auth_cookie(programmer))

    # A sentence for the card, not a file and not a tab of JSON.
    assert res.status_code == 409
    assert "pg_dump" in res.json()["detail"]
    assert "token" not in res.text
    assert _leftovers() == []
    assert await _journal(db) == []


async def test_the_lock_is_let_go_when_the_journal_write_fails(
    client, db, make_worker, auth_cookie, job, backup_redis, monkeypatch
):
    programmer = await make_worker(role="programmer")
    headers = auth_cookie(programmer)

    async def failing_commit():
        raise RuntimeError("the journal could not be written")

    monkeypatch.setattr(db, "commit", failing_commit)
    try:
        res = await client.post(RUN, headers=headers)
    except RuntimeError:
        pass
    else:
        assert res.status_code == 500

    assert backup_redis.get(backup_job.BACKUP_RUNNING_KEY) is None, "no run, no lock"
    assert job["started_by"] == []


async def test_a_pressed_run_that_fails_is_remembered_and_told_once(
    client, make_worker, auth_cookie, job, backup_redis, monkeypatch
):
    programmer = await make_worker(role="programmer", full_name="Програміст Тест")
    alerts = []

    async def failing_run(args, env):
        job["calls"].append(args[0])
        return 1, "", "connection refused"

    async def record_alert(job_name, exc):
        alerts.append((job_name, str(exc)))

    monkeypatch.setattr(backup_job, "_run", failing_run)
    monkeypatch.setattr(scheduler_service, "_alert_admins_job_failed", record_alert)

    res = await client.post(RUN, headers=auth_cookie(programmer))

    assert res.status_code == 202
    last = json.loads(backup_redis.get(backup_job.BACKUP_LAST_KEY))
    assert last["ok"] is False
    assert last["started_by"] == "Програміст Тест"
    assert "pg_dump" in last["error"]
    assert backup_redis.get(backup_job.BACKUP_RUNNING_KEY) is None
    assert [name for name, _ in alerts] == ["Резервна копія вручну"]


async def test_somebody_elses_refused_calls_spend_none_of_the_programmers_buckets(
    client, make_worker, auth_cookie, job, backup_redis
):
    director = await make_worker(role="super_admin")
    for _ in range(5):
        assert (await client.post(RUN, headers=auth_cookie(director))).status_code == 403
        assert (await client.post(DOWNLOAD, headers=auth_cookie(director))).status_code == 403
        assert (await client.get(STATE, headers=auth_cookie(director))).status_code == 403

    assert list(backup_redis.scan_iter("rl:backup_*")) == []

    programmer = await make_worker(role="programmer")
    assert (await client.post(RUN, headers=auth_cookie(programmer))).status_code == 202


async def test_the_door_refuses_under_view_as(client, make_worker, device_cookie, job):
    """A programmer wearing another programmer's screen passes `RequireProgrammer`
    as that person; the writes are the mode's own refusal, the fetch is ours."""
    actor = await make_worker(role="programmer")
    target = await make_worker(role="programmer")
    headers = await device_cookie(actor)
    sealed = await client.post(DOWNLOAD, headers=headers)
    token = sealed.json()["data"]["token"]

    entered = await client.post(f"/api/v1/admin/view-as/{target.id}", headers=headers)
    assert entered.status_code == 200, entered.text
    worn = {"Cookie": f"{headers['Cookie']}; view_as={entered.cookies.get('view_as')}"}

    for url in (RUN, DOWNLOAD):
        res = await client.post(url, headers=worn)
        assert res.status_code == 403
        assert res.json()["detail"] == VIEW_AS_WRITE_REFUSAL

    fetch = await client.get(f"{DOWNLOAD}/{token}", headers=worn)
    assert fetch.status_code == 403
    assert fetch.json()["detail"] == BACKUP_VIEW_AS_REFUSAL
    # Refused, not spent: the actor still fetches it outside the mode.
    own = await client.get(f"{DOWNLOAD}/{token}", headers=headers)
    assert own.status_code == 200
    assert _leftovers() == []


async def test_the_scheduled_job_skips_under_the_lock(job, backup_redis):
    held = json.dumps({"since": "2026-10-18T23:41:00+03:00", "by": "Програміст Тест"})
    backup_redis.set(backup_job.BACKUP_RUNNING_KEY, held, ex=60)

    await backup_job.auto_backup_database()

    assert job["calls"] == [], "the pressed copy is already making what this run would make"
    assert backup_redis.get(backup_job.BACKUP_LAST_KEY) is None
    assert backup_redis.get(backup_job.BACKUP_RUNNING_KEY) == held, "and its lock is not ours"


def _age(path: Path, seconds: float) -> None:
    """Pretend `path` was written `seconds` ago."""
    then = path.stat().st_mtime - seconds
    os.utime(path, (then, then))


async def _seal(client, headers) -> tuple[str, Path]:
    res = await client.post(DOWNLOAD, headers=headers)
    assert res.status_code == 200, res.text
    token = res.json()["data"]["token"]
    [sealed] = [p for p in _leftovers() if p.name.endswith(f"_{token}.sql.enc")]
    return token, sealed


async def test_the_sweep_job_takes_expired_sealed_and_claimed_copies_and_leaves_fresh_ones():
    """The five-minute job: a copy nobody fetched, and a claimed one whose send
    never finished, go once the TTL has passed; a fresh copy stays."""
    stale_sealed = Path(
        "/tmp/prometheya_db_backup_2026-10-19_09-00_manual_" + "a" * 32 + ".sql.enc"
    )
    stale_claimed = Path(
        "/tmp/prometheya_db_backup_2026-10-19_09-00_manual_" + "b" * 32 + ".sql.enc.sending"
    )
    fresh = Path("/tmp/prometheya_db_backup_2026-10-19_09-00_manual_" + "c" * 32 + ".sql.enc")
    try:
        for path in (stale_sealed, stale_claimed, fresh):
            path.write_bytes(b"sealed")
        _age(stale_sealed, backup_job.SEALED_COPY_TTL_SECONDS + 5)
        _age(stale_claimed, backup_job.SEALED_COPY_TTL_SECONDS + 5)

        await backup_job.sweep_sealed_copies_job()

        assert not stale_sealed.exists()
        assert not stale_claimed.exists()
        assert fresh.exists(), "a copy inside its ten minutes is somebody's download"
    finally:
        for path in (stale_sealed, stale_claimed, fresh):
            path.unlink(missing_ok=True)


async def test_the_sweep_job_reraises_so_job_guard_can_report_it(monkeypatch):
    def broken():
        raise PermissionError("/tmp is not readable")

    monkeypatch.setattr(backup_job, "_sweep_sealed_copies", broken)

    with pytest.raises(PermissionError):
        await backup_job.sweep_sealed_copies_job()


async def test_a_directors_cookie_with_a_real_token_is_refused_and_claims_nothing(
    client, make_worker, auth_cookie, job
):
    programmer = await make_worker(role="programmer")
    director = await make_worker(role="super_admin")
    token, sealed = await _seal(client, auth_cookie(programmer))

    refused = await client.get(f"{DOWNLOAD}/{token}", headers=auth_cookie(director))

    assert refused.status_code == 403
    assert refused.json()["detail"] == "Резервні копії бази робить і завантажує лише програміст"
    # The door answered before the file was touched: still sealed, not claimed.
    assert sealed.exists()
    assert not sealed.with_name(f"{sealed.name}.sending").exists()

    own = await client.get(f"{DOWNLOAD}/{token}", headers=auth_cookie(programmer))
    assert own.status_code == 200
    assert _leftovers() == []


async def test_two_fetches_racing_for_one_token_get_one_file(client, make_worker, auth_cookie, job):
    """Both fetches in flight at once: one file, one refusal, nothing left.

    The door is stood in for during the race only: the test client's one
    database session cannot serve two requests at the same moment (SQLAlchemy
    refuses concurrent use), and the door has its own tests above.
    """
    from api.routers.director import _programmer
    from main import app

    programmer = await make_worker(role="programmer")
    headers = auth_cookie(programmer)
    token, _ = await _seal(client, headers)

    app.dependency_overrides[_programmer] = lambda: programmer
    try:
        first, second = await asyncio.gather(
            client.get(f"{DOWNLOAD}/{token}", headers=headers),
            client.get(f"{DOWNLOAD}/{token}", headers=headers),
        )
    finally:
        app.dependency_overrides.pop(_programmer, None)

    assert sorted((first.status_code, second.status_code)) == [200, 404]
    winner, loser = (first, second) if first.status_code == 200 else (second, first)
    assert winner.content and winner.content != DUMP, "the sealed file, not the dump"
    assert loser.json()["detail"] == BACKUP_GONE_REFUSAL
    assert _leftovers() == []


async def test_two_threads_claiming_one_token_at_once_get_one_claim(
    client, make_worker, auth_cookie, job
):
    """The claim itself, raced on two OS threads released together: the
    rename lets exactly one of them have the file -- what keeps two workers
    of one server from sending it twice."""
    import threading

    programmer = await make_worker(role="programmer")
    token, _ = await _seal(client, auth_cookie(programmer))
    start = threading.Barrier(2)

    def claim():
        start.wait()
        return backup_job.take_sealed_copy(token)

    first, second = await asyncio.gather(asyncio.to_thread(claim), asyncio.to_thread(claim))
    claims = [taken for taken in (first, second) if taken is not None]
    try:
        assert len(claims) == 1
        [(claimed, _name)] = claims
        assert claimed.name.endswith(".sql.enc.sending")
    finally:
        for claimed, _name in claims:
            claimed.unlink(missing_ok=True)
    assert _leftovers() == []


async def test_a_malformed_range_leaves_the_claimed_copy_for_the_sweep(
    client, make_worker, auth_cookie, job
):
    """FileResponse answers an unsatisfiable Range without running its
    background task, so the claimed file outlives the response: the job's TTL
    is what takes it."""
    programmer = await make_worker(role="programmer")
    headers = auth_cookie(programmer)
    token, sealed = await _seal(client, headers)

    res = await client.get(f"{DOWNLOAD}/{token}", headers={**headers, "Range": "bytes=999999999-"})

    assert res.status_code in (400, 416), res.status_code
    claimed = sealed.with_name(f"{sealed.name}.sending")
    assert claimed.exists()
    try:
        await backup_job.sweep_sealed_copies_job()
        assert claimed.exists(), "inside its TTL the claim is a send in progress"

        _age(claimed, backup_job.SEALED_COPY_TTL_SECONDS + 5)
        await backup_job.sweep_sealed_copies_job()

        assert _leftovers() == []
    finally:
        claimed.unlink(missing_ok=True)
