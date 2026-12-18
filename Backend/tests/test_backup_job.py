"""
The 04:00 backup job's orchestration: how it fails matters more than how it works.

The full dump→encrypt→decrypt→restore chain is proven by
scripts/check_backup_restore.py against real postgres tools; these tests pin
the decisions around that chain — refusing to run without the encryption key,
raising (never quietly returning) when pg_dump or the upload fails, deleting
the plaintext, and pruning old copies only after the new one is safely up.
"""

import json
import os
from pathlib import Path

import pytest

from services import backup_job
from services.gdrive_service import DriveUpload

pytestmark = [pytest.mark.asyncio, pytest.mark.db]


class _Handle:
    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *exc):
        return False


@pytest.fixture(autouse=True)
def spool(tmp_path, monkeypatch) -> Path:
    """«И-13»: the `backup_spool` volume, here a folder of the test's own."""
    folder = tmp_path / "spool"
    folder.mkdir()
    monkeypatch.setattr(backup_job, "BACKUP_SPOOL_DIR", folder)
    return folder


@pytest.fixture(autouse=True)
def backup_redis():
    """`backup:last` and `backup:running` («И-1»), empty around every test.

    The job writes the first and takes the second on every run; the database
    is rolled back between tests and Redis is not.
    """
    import redis as redis_sync

    client = redis_sync.from_url(
        os.getenv("REDIS_URL", "redis://localhost:6379/0"), decode_responses=True
    )
    keys = (backup_job.BACKUP_LAST_KEY, backup_job.BACKUP_RUNNING_KEY)
    client.delete(*keys)
    yield client
    client.delete(*keys)
    client.close()


@pytest.fixture
def pipeline(db, monkeypatch):
    """
    Stub every external arm of the job — pg_dump, crypto, Drive, Telegram —
    and record what the orchestrator did with them, in order.
    """
    state = {"calls": [], "notified": []}

    async def fake_run(args, env):
        state["calls"].append(("run", args[0]))
        if args[0] == "pg_dump":
            # A believable dump: bigger than the 1 KiB suspicion threshold.
            Path(args[args.index("-f") + 1]).write_bytes(b"-- dump --\n" * 200)
        return 0, "", ""

    def fake_encrypt(src, dst, key):
        state["calls"].append(("encrypt", src))
        Path(dst).write_bytes(b"ciphertext")
        return len(b"ciphertext")

    def fake_upload(fileobj, name, folder):
        state["calls"].append(("upload", name))
        # The plaintext must already be gone when the bytes leave the process.
        state["plaintext_gone_at_upload"] = not any(
            p.name.endswith(".sql") for p in Path("/tmp").glob("prometheya_db_backup_*")
        )
        return DriveUpload("https://drive.example/backup", "file-1")

    def fake_prune(folder, keep_days, keep_minimum):
        state["calls"].append(("prune", keep_days))
        return 3

    async def fake_verify(parsed, env, enc_path, key):
        state["calls"].append(("verify", enc_path))
        return "✅ Копію перевірено відновленням: 20 таблиць, 999 рядків."

    async def capture(chat_ids, text, document=None):
        state["notified"].append((set(chat_ids), text))

    import core.backup_crypto as crypto
    import services.gdrive_service as gdrive

    monkeypatch.setattr(backup_job, "_run", fake_run)
    monkeypatch.setattr(backup_job, "_verify_backup_restores", fake_verify)
    monkeypatch.setattr(backup_job, "AsyncSessionLocal", lambda: _Handle(db))
    monkeypatch.setattr(backup_job, "notify_chats", capture)
    monkeypatch.setattr(backup_job, "BACKUP_ENCRYPTION_KEY", "test-passphrase")
    monkeypatch.setattr(crypto, "encrypt_file", fake_encrypt)
    monkeypatch.setattr(gdrive, "upload_backup_to_drive", fake_upload)
    monkeypatch.setattr(gdrive, "prune_old_backups", fake_prune)
    return state


async def test_no_encryption_key_refuses_before_dumping(pipeline, monkeypatch):
    # Without the key the dump would ship the personnel file in the clear;
    # the job must refuse before pg_dump even runs, and refuse loudly.
    monkeypatch.setattr(backup_job, "BACKUP_ENCRYPTION_KEY", None)

    with pytest.raises(RuntimeError, match="BACKUP_ENCRYPTION_KEY"):
        await backup_job.auto_backup_database()

    assert pipeline["calls"] == [], "nothing may run without the encryption key"


async def test_pg_dump_failure_raises_instead_of_returning(pipeline, monkeypatch):
    async def failing_run(args, env):
        return 1, "", "connection refused"

    monkeypatch.setattr(backup_job, "_run", failing_run)

    # A quiet return here once made a failing backup indistinguishable from
    # success; the raise is what lets job_guard reach the director.
    with pytest.raises(RuntimeError, match="pg_dump"):
        await backup_job.auto_backup_database()

    assert all(step != "upload" for step, _ in pipeline["calls"])


async def test_a_suspiciously_small_dump_is_treated_as_broken(pipeline, monkeypatch):
    async def tiny_dump_run(args, env):
        if args[0] == "pg_dump":
            Path(args[args.index("-f") + 1]).write_bytes(b"almost nothing")
        return 0, "", ""

    monkeypatch.setattr(backup_job, "_run", tiny_dump_run)

    with pytest.raises(RuntimeError, match="малий"):
        await backup_job.auto_backup_database()

    assert all(step != "upload" for step, _ in pipeline["calls"])


DEAD_KEY = (
    "ключ сервісного акаунта відхилено Google (invalid_grant) - створіть новий ключ "
    "в IAM і оновіть секрет"
)


async def test_upload_failure_raises_with_its_reason_and_never_prunes(
    pipeline, monkeypatch, backup_redis, spool
):
    """«И-7a»: the upload's own reason follows the job's sentence, everywhere it is read.

    «И-13» (P-170 D6): a refused key cannot heal by itself, so the run still
    raises at once -- and says the copy waits on the server.
    """
    import services.gdrive_service as gdrive

    def no_link(fileobj, name, folder):
        return DriveUpload(None, None, DEAD_KEY, False)

    monkeypatch.setattr(gdrive, "upload_backup_to_drive", no_link)

    expected = (
        f"Дамп створено, але завантажити його на Google Диск не вдалося: {DEAD_KEY}. "
        "Копію збережено на сервері - після виправлення сервер довантажить її сам."
    )
    with pytest.raises(RuntimeError) as raised:
        await backup_job.auto_backup_database()

    # The text job_guard puts in Telegram, and the card's «Остання копія».
    assert str(raised.value) == expected
    last = json.loads(backup_redis.get(backup_job.BACKUP_LAST_KEY))
    assert last["ok"] is False
    assert last["error"] == expected
    assert last["kept"] is True
    # Pruning old copies with no new copy on Drive would eat the safety margin.
    assert all(step != "prune" for step, _ in pipeline["calls"])
    # The copy still waits, told once already: no 20-minute alarm will repeat it.
    (sealed,) = spool.glob("*.sql.enc")
    assert json.loads((spool / f"{sealed.name}.json").read_text("utf-8"))["alerted"] is True


async def test_an_upload_failure_without_a_spool_is_the_old_delete_and_raise(
    pipeline, monkeypatch, spool
):
    """«И-13», P-170 D2/D6: no volume (a local stack) -- /tmp, deleted, and the reason said."""
    import services.gdrive_service as gdrive

    missing = spool / "absent"
    monkeypatch.setattr(backup_job, "BACKUP_SPOOL_DIR", missing)
    monkeypatch.setattr(gdrive, "upload_backup_to_drive", lambda f, n, d: gdrive.NO_UPLOAD)

    with pytest.raises(RuntimeError) as raised:
        await backup_job.auto_backup_database()

    assert str(raised.value) == (
        "Дамп створено, але завантажити його на Google Диск не вдалося. "
        f"Зберегти копію на сервері теж не вдалося: папки {missing} на цьому сервері немає."
    )
    assert list(Path("/tmp").glob("prometheya_db_backup_*")) == []
    assert list(spool.iterdir()) == []


async def test_happy_path_orders_the_steps_and_tells_the_admins(pipeline, db, make_worker):
    await make_worker(role="super_admin", tg_chat_id="777")

    await backup_job.auto_backup_database()

    steps = [step for step, _ in pipeline["calls"]]
    assert steps == ["run", "encrypt", "upload", "verify", "prune"], (
        "verify comes after upload (an unverified copy beats no copy), prune last"
    )
    assert pipeline["plaintext_gone_at_upload"], (
        "the plaintext dump must be deleted before anything leaves the process"
    )

    assert len(pipeline["notified"]) == 1
    chat_ids, text = pipeline["notified"][0]
    assert chat_ids == {"777"}
    assert "БЕКАП СИСТЕМИ УСПІШНИЙ" in text
    assert "Копію перевірено відновленням" in text, "the message must carry the restore proof"
    # The trash, not a deletion («И-7a»): the sentence says where the copies went.
    assert "Прибрано в кошик застарілих копій: 3" in text

    # Nothing of the backup may linger in /tmp after the job, nor in the spool.
    leftovers = list(Path("/tmp").glob("prometheya_db_backup_*"))
    assert leftovers == []
    assert list(backup_job.BACKUP_SPOOL_DIR.iterdir()) == []


async def test_the_dump_connects_as_the_backup_role_once_it_is_set(pipeline, monkeypatch):
    # «И-8»: after the window DATABASE_URL is the app's role, which must not be
    # the one reading every table for the dump; BACKUP_DATABASE_URL names the
    # read-only backup role, and the password travels in PGPASSWORD only.
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql+psycopg://prometheya_app:app0@db:5432/factory_db"
    )
    monkeypatch.setenv(
        "BACKUP_DATABASE_URL", "postgresql+psycopg://prometheya_backup:bk0@db:5432/factory_db"
    )
    seen = {}

    async def recording_run(args, env):
        if args[0] == "pg_dump":
            seen["user"] = args[args.index("-U") + 1]
            seen["password"] = env.get("PGPASSWORD")
            seen["argv"] = " ".join(args)
            Path(args[args.index("-f") + 1]).write_bytes(b"-- dump --\n" * 200)
        return 0, "", ""

    monkeypatch.setattr(backup_job, "_run", recording_run)

    await backup_job.auto_backup_database()

    assert seen["user"] == "prometheya_backup"
    assert seen["password"] == "bk0"
    assert "bk0" not in seen["argv"], "the password never goes on the command line"


async def test_an_empty_backup_url_falls_back_to_the_app_url(monkeypatch):
    # deploy.yml writes the line only once the secret exists, but a hand-edited
    # .env may carry `BACKUP_DATABASE_URL=`; empty must read as unset, or the
    # nightly dump would run with no URL at all.
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://admin:x@db:5432/factory_db")
    monkeypatch.setenv("BACKUP_DATABASE_URL", "")
    assert backup_job.backup_database_url() == "postgresql+psycopg://admin:x@db:5432/factory_db"

    monkeypatch.delenv("BACKUP_DATABASE_URL")
    assert backup_job.backup_database_url() == "postgresql+psycopg://admin:x@db:5432/factory_db"


async def test_a_good_night_is_remembered_for_the_card(pipeline, backup_redis):
    # «И-1»: the card's «Остання копія» is this record, not the Telegram chat.
    await backup_job.auto_backup_database()

    last = json.loads(backup_redis.get(backup_job.BACKUP_LAST_KEY))
    assert last["ok"] is True
    assert last["started_by"] is None, "the scheduler is nobody"
    assert last["size_bytes"] == 2200, "the plaintext dump's size, as the report names it"
    assert last["link"] == "https://drive.example/backup"
    # The Telegram mark stays in Telegram; the card draws its own.
    assert last["verify_note"] == "Копію перевірено відновленням: 20 таблиць, 999 рядків."
    assert last["error"] is None
    assert last["at"].endswith("+03:00") or last["at"].endswith("+02:00"), "Kyiv time"
    assert backup_redis.get(backup_job.BACKUP_RUNNING_KEY) is None


async def test_a_failed_night_is_remembered_in_its_own_words_and_still_raises(
    pipeline, monkeypatch, backup_redis
):
    async def failing_run(args, env):
        return 1, "", "connection refused"

    monkeypatch.setattr(backup_job, "_run", failing_run)

    # Invariant 22: the memory is written and the exception still reaches job_guard.
    with pytest.raises(RuntimeError, match="pg_dump"):
        await backup_job.auto_backup_database(started_by="Програміст Тест")

    last = json.loads(backup_redis.get(backup_job.BACKUP_LAST_KEY))
    assert last["ok"] is False
    assert last["started_by"] == "Програміст Тест"
    assert last["error"].startswith("pg_dump завершився з кодом 1")
    assert last["link"] is None
    assert backup_redis.get(backup_job.BACKUP_RUNNING_KEY) is None, "a failure lets the next run in"


# --- the password vault's part («И-5a», «В-32») ------------------------------


def _sidecar_signer(folder: Path):
    """The sidecar's signing key, made in tmp; its public half in the copies' folder."""
    from core import vault_seal

    keys = folder.parent / "sign"
    keys.mkdir(exist_ok=True)
    signer = vault_seal.ensure_sign_key(keys)
    (folder / vault_seal.SIGN_PUB_FILE).write_text(
        vault_seal.sign_public_text(signer.public_key()) + "\n", encoding="ascii"
    )
    return signer


def _night(folder: Path, stamp: str, body: bytes, *, users: int = 1, items: int = 2) -> Path:
    """A night's sealed copy as the sidecar leaves it: the .full.enc, its .sig and its meta."""
    import hashlib

    from core import vault_seal

    full = folder / f"vault_{stamp}.full.enc"
    full.write_bytes(body)
    vault_seal.sign_file(full, _sidecar_signer(folder))
    meta = {
        "stamp": stamp,
        "sealed_at": f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]}T{stamp[9:11]}:{stamp[11:13]}:00+03:00",
        "kind": "nightly",
        "users": users,
        "items": items,
        "files": 3,
        "size_bytes": 2 * 1048576,
        "copies": {
            "full": {"file": full.name, "sha256": hashlib.sha256(body).hexdigest()},
            "core": {"file": f"vault_{stamp}.core.enc", "sha256": "0" * 64},
        },
    }
    (folder / f"vault_{stamp}.meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return full


@pytest.fixture
def vault_dir(tmp_path, monkeypatch, pipeline):
    """/vault-backups with two nights; Drive records the bytes of every upload."""
    import services.gdrive_service as gdrive
    from services import vault_backup

    folder = tmp_path / "vault-backups"
    folder.mkdir()
    _night(folder, "20261023-0220", b"older night", users=9, items=9)
    _night(folder, "20261024-0220", b"sealed night")
    monkeypatch.setattr(vault_backup, "VAULT_BACKUPS_DIR", folder)

    def upload(fileobj, name, folder_id):
        pipeline["calls"].append(("upload", name))
        pipeline.setdefault("bytes", {})[name] = fileobj.read()
        return DriveUpload("https://drive.example/backup", "file-1")

    def prune(folder_id, keep_days, keep_minimum, *, prefix=gdrive.BACKUP_NAME_PREFIX):
        pipeline["calls"].append(("prune", prefix))
        pipeline.setdefault("keep_minimum", {})[prefix] = keep_minimum
        return 1

    monkeypatch.setattr(gdrive, "upload_backup_to_drive", upload)
    monkeypatch.setattr(gdrive, "prune_old_backups", prune)
    return folder


async def test_no_vault_copies_keep_the_night_exactly_as_it_was(pipeline, tmp_path, monkeypatch):
    """A laptop, the tests, the e2e stack: no /vault-backups, nothing changes."""
    from services import vault_backup

    monkeypatch.setattr(vault_backup, "VAULT_BACKUPS_DIR", tmp_path / "missing")

    await backup_job.auto_backup_database()

    steps = [step for step, _ in pipeline["calls"]]
    assert steps == ["run", "encrypt", "upload", "verify", "prune"]


async def test_the_newest_sealed_night_goes_to_drive_as_it_is(pipeline, vault_dir, make_worker):
    """The backend uploads the sidecar's bytes unchanged: it holds no key to open them."""
    await make_worker(role="super_admin", tg_chat_id="778")

    await backup_job.auto_backup_database()

    from core import vault_seal

    uploads = [name for step, name in pipeline["calls"] if step == "upload"]
    assert uploads[0].startswith("prometheya_db_backup_")
    copy, sig, pub = uploads[1:]
    assert copy.startswith(backup_job.VAULT_BACKUP_NAME_PREFIX) and copy.endswith(".tar.enc")
    assert pipeline["bytes"][copy] == b"sealed night"
    # «И-5a-fix-2»: the signature and the key that checks it go up beside the copy.
    assert sig == copy + ".sig"
    assert pub == copy.removesuffix(".tar.enc") + ".sign.pub"
    signer = vault_seal.load_sign_public(pipeline["bytes"][pub].decode("ascii"))
    restored = vault_dir / "restored.enc"
    restored.write_bytes(pipeline["bytes"][copy])
    restored_sig = vault_dir / "restored.enc.sig"
    restored_sig.write_bytes(pipeline["bytes"][sig])
    assert vault_seal.verify_file(restored, restored_sig, signer) == "vault_20261024-0220.full.enc"
    steps = [step for step, _ in pipeline["calls"]]
    assert steps.count("encrypt") == 1, "only the dump is sealed by the backend"
    prunes = [arg for step, arg in pipeline["calls"] if step == "prune"]
    assert prunes == ["prometheya_db_backup_", backup_job.VAULT_BACKUP_NAME_PREFIX]
    # Three files a night under the vault's prefix: the floor keeps as many nights as the dumps'.
    assert pipeline["keep_minimum"][backup_job.VAULT_BACKUP_NAME_PREFIX] == (
        backup_job.BACKUP_KEEP_MINIMUM * 3
    )

    text = pipeline["notified"][0][1]
    assert "БЕКАП СИСТЕМИ УСПІШНИЙ" in text
    assert (
        "🔐 Сховище паролів: копія від 24.10 02:20 - користувачів 1, записів 2, файлів 3, "
        f"2,0 МБ; ключ підпису {vault_seal.fingerprint(signer)}; "
        "перевірку відкриттям робить резервний бокс." in text
    )


async def test_a_copy_without_its_signature_is_said_and_not_uploaded(
    pipeline, vault_dir, make_worker
):
    await make_worker(role="super_admin", tg_chat_id="782")
    (vault_dir / "vault_20261024-0220.full.enc.sig").unlink()

    await backup_job.auto_backup_database()

    text = pipeline["notified"][0][1]
    assert (
        "⚠️ Сховище паролів: копію не вивантажено - vault_20261024-0220.full.enc: "
        "немає підпису vault_20261024-0220.full.enc.sig" in text
    )
    uploads = [name for step, name in pipeline["calls"] if step == "upload"]
    assert len(uploads) == 1, "only the dump went up"


async def test_a_sealed_copy_that_does_not_match_its_meta_is_said_and_not_uploaded(
    pipeline, vault_dir, make_worker
):
    """The dump is on Drive and verified: the director hears «⚠️», not «бекап не вдався»."""
    await make_worker(role="super_admin", tg_chat_id="779")
    (vault_dir / "vault_20261024-0220.full.enc").write_bytes(b"tampered")

    await backup_job.auto_backup_database()

    text = pipeline["notified"][0][1]
    assert "БЕКАП СИСТЕМИ УСПІШНИЙ" in text
    assert "⚠️ Сховище паролів: копію не вивантажено - vault_20261024-0220.full.enc" in text
    uploads = [name for step, name in pipeline["calls"] if step == "upload"]
    assert len(uploads) == 1, "only the dump went up"
    prunes = [arg for step, arg in pipeline["calls"] if step == "prune"]
    assert prunes == ["prometheya_db_backup_"], "no vault copy went up, so none is pruned"


async def test_an_empty_copies_folder_names_the_missing_sidecar(pipeline, vault_dir, make_worker):
    await make_worker(role="super_admin", tg_chat_id="781")
    for path in vault_dir.iterdir():
        path.unlink()

    await backup_job.auto_backup_database()

    text = pipeline["notified"][0][1]
    assert "⚠️ Сховище паролів: копію не вивантажено - запечатаної копії немає" in text
    assert "VAULT_BACKUP_PUBLIC_KEY" in text


async def test_a_vault_copy_drive_refused_keeps_the_old_vault_copies(
    pipeline, vault_dir, monkeypatch, make_worker
):
    import services.gdrive_service as gdrive

    await make_worker(role="super_admin", tg_chat_id="780")

    def dump_only(fileobj, name, folder):
        pipeline["calls"].append(("upload", name))
        if name.startswith(backup_job.VAULT_BACKUP_NAME_PREFIX):
            return DriveUpload(None, None, "quota")
        return DriveUpload("https://drive.example/backup", "file-1")

    monkeypatch.setattr(gdrive, "upload_backup_to_drive", dump_only)

    await backup_job.auto_backup_database()

    text = pipeline["notified"][0][1]
    assert "⚠️ Сховище паролів: копію не вивантажено" in text
    assert [arg for step, arg in pipeline["calls"] if step == "prune"] == ["prometheya_db_backup_"]
    assert (vault_dir / "vault_20261024-0220.full.enc").exists(), "the backend deletes nothing"
