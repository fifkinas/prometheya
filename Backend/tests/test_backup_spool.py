"""«И-13» (P-170): a copy whose upload failed stays on the server and is sent again.

27.11.2026 18:10: the evening copy was dumped, sealed and verified by restore,
its three upload tries fell inside the server's own five-minute Wi-Fi outage,
and the run deleted both files four seconds before the link came back. The
owner got «ЗБІЙ ФОНОВОЇ ЗАДАЧІ» for an event that healed by itself, and a
verified copy was gone.

These tests pin what replaced that: the sealed file waits in the spool with a
sidecar; the minute job tries it at 2, 5, 10, 20, 40, 60 minutes and then
hourly; one alarm at 20 minutes, never two; a cause that cannot heal alarms at
once; the spool holds six; a copy that reached Drive late says so.
"""

import json
import os
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from core.timeutils import KYIV_TZ
from services import backup_job
from services.gdrive_service import DriveUpload

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

TIMEOUT = "Google Диск не відповідає (тайм-аут), спроб: 3"
DEAD_KEY = "ключ сервісного акаунта відхилено Google - створіть новий ключ в IAM і оновіть секрет"
# Thursday 27.11.2026, 18:10 Kyiv: the run of the night this was written for.
EVENING = datetime(2026, 11, 27, 18, 10, tzinfo=KYIV_TZ)


class _Handle:
    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *exc):
        return False


class Clock:
    """A frozen Kyiv clock the job reads through `backup_job.now_kyiv`."""

    def __init__(self, start: datetime):
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> None:
        self.now += timedelta(**delta)


@pytest.fixture(autouse=True)
def backup_redis():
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
def spool(tmp_path, monkeypatch) -> Path:
    folder = tmp_path / "spool"
    folder.mkdir()
    monkeypatch.setattr(backup_job, "BACKUP_SPOOL_DIR", folder)
    return folder


@pytest.fixture
def clock(monkeypatch) -> Clock:
    frozen = Clock(EVENING)
    monkeypatch.setattr(backup_job, "now_kyiv", frozen)
    return frozen


@pytest.fixture
def drive(db, monkeypatch, spool, clock):
    """pg_dump, crypto, Drive and Telegram stubbed; Drive answers what `answers` holds.

    `answers` is a list consumed one per upload; when it is empty Drive keeps
    giving the last answer. Each upload records its name, its `max_retries`
    and whether any plaintext dump was still in /tmp when the bytes left.
    """
    state: dict = {"uploads": [], "notified": [], "answers": [], "prunes": 0}

    async def fake_run(args, env):
        if args[0] == "pg_dump":
            Path(args[args.index("-f") + 1]).write_bytes(b"-- dump --\n" * 200)
        return 0, "", ""

    def fake_encrypt(src, dst, key):
        Path(dst).write_bytes(b"ciphertext of " + Path(src).name.encode())
        return 20

    def fake_upload(fileobj, name, folder, max_retries=3):
        fileobj.read()
        plaintext = [p.name for p in Path("/tmp").glob("prometheya_db_backup_*.sql")]
        state["uploads"].append({"name": name, "tries": max_retries, "plaintext": plaintext})
        answer = state["answers"].pop(0) if len(state["answers"]) > 1 else state["answers"][0]
        return answer

    def fake_prune(folder, keep_days, keep_minimum, **kwargs):
        state["prunes"] += 1
        return 0

    async def fake_verify(parsed, env, enc_path, key):
        return "✅ Копію перевірено відновленням: 107 таблиць, 29771 рядків."

    async def capture(chat_ids, text, document=None):
        state["notified"].append(text)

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


UP = DriveUpload("https://drive.example/backup", "file-1")
DOWN = DriveUpload(None, None, TIMEOUT, True)
REFUSED = DriveUpload(None, None, DEAD_KEY, False)


def _waiting(spool: Path) -> list[tuple[Path, dict]]:
    return [
        (path, json.loads((spool / f"{path.name}.json").read_text("utf-8")))
        for path in sorted(spool.glob("*.sql.enc"))
    ]


async def test_a_dropped_link_keeps_the_copy_and_the_run_does_not_raise(
    drive, spool, clock, backup_redis
):
    drive["answers"] = [DOWN]

    # No raise: the cause can heal, and the retry job owns the alarm.
    await backup_job.auto_backup_database()

    ((sealed, meta),) = _waiting(spool)
    assert sealed.name == "prometheya_db_backup_2026-11-27_18-10.sql.enc"
    assert sealed.read_bytes().startswith(b"ciphertext")
    assert meta["made_at"] == "2026-11-27T18:10:00+02:00"
    assert meta["dump_size"] == 2200
    assert meta["verify_note"].startswith("✅ Копію перевірено відновленням")
    assert meta["reason"] == meta["first_reason"] == TIMEOUT
    assert meta["tries"] == 1
    assert meta["next_try_at"] == "2026-11-27T18:12:00+02:00"
    assert meta["alerted"] is False
    # The plaintext died before anything left the process, and is gone now.
    assert drive["uploads"][0]["plaintext"] == []
    assert list(Path("/tmp").glob("prometheya_db_backup_*")) == []

    last = json.loads(backup_redis.get(backup_job.BACKUP_LAST_KEY))
    assert last["ok"] is False
    assert last["kept"] is True
    assert last["next_try_at"] == "2026-11-27T18:12:00+02:00"
    assert (
        last["error"] == f"Дамп створено, але завантажити його на Google Диск не вдалося: {TIMEOUT}"
    )
    assert drive["notified"] == [] and drive["prunes"] == 0


async def test_the_retry_at_its_step_sends_the_copy_and_says_it_came_late(
    drive, spool, clock, backup_redis
):
    drive["answers"] = [DOWN, UP]
    await backup_job.auto_backup_database()

    clock.advance(minutes=1)
    assert await backup_job.deliver_kept_copies() == 0, "not before its step"
    assert len(drive["uploads"]) == 1

    clock.advance(minutes=1)
    assert await backup_job.deliver_kept_copies() == 1

    retry = drive["uploads"][1]
    assert retry["name"] == "prometheya_db_backup_2026-11-27_18-10.sql.enc"
    assert retry["tries"] == 1, "ONE try a step: the job is the loop"
    assert list(spool.iterdir()) == [], "the file and its sidecar are gone"
    (text,) = drive["notified"]
    assert "БЕКАП СИСТЕМИ УСПІШНИЙ" in text
    assert "Копію перевірено відновленням: 107 таблиць, 29771 рядків." in text
    assert f"⏱ Копію від 18:10 довантажено о 18:12 з 2-ї спроби. Перша спроба: {TIMEOUT}." in text
    assert drive["prunes"] == 1, "the prune follows the late copy as it follows a run's"
    last = json.loads(backup_redis.get(backup_job.BACKUP_LAST_KEY))
    assert last["ok"] is True and last["kept"] is False
    assert last["link"] == UP.link


async def test_a_drive_that_never_answers_is_told_once_at_twenty_minutes(drive, spool, clock):
    """Invariant 22 without a swallowed failure: exactly one alarm, at the deadline."""
    drive["answers"] = [DOWN]
    await backup_job.auto_backup_database()

    alarms: list[tuple[int, str]] = []
    for minute in range(1, 181):
        clock.now = EVENING + timedelta(minutes=minute)
        try:
            await backup_job.retry_kept_copies_job()
        except RuntimeError as exc:
            alarms.append((minute, str(exc)))

    # Tries: the run's, then at 2, 5, 10, 20, 40, 60 minutes, then hourly.
    tried_at = [0, 2, 5, 10, 20, 40, 60, 120, 180]
    assert len(drive["uploads"]) == len(tried_at)
    assert [(minute) for minute, _ in alarms] == [20], "no alarm before 20 minutes, one after"
    assert alarms[0][1] == (
        f"Копія бази від 27.11 18:10 збережена на сервері, але на Google Диск не завантажилась: "
        f"{TIMEOUT}. Спроб: 5. Сервер пробує далі сам - наступна спроба о 18:50."
    )
    ((_, meta),) = _waiting(spool)
    assert meta["alerted"] is True and meta["tries"] == 9


async def test_a_cause_that_cannot_heal_alarms_at_once_and_the_copy_still_waits(
    drive, spool, clock
):
    drive["answers"] = [REFUSED]

    with pytest.raises(RuntimeError) as raised:
        await backup_job.auto_backup_database()
    assert str(raised.value) == (
        f"Дамп створено, але завантажити його на Google Диск не вдалося: {DEAD_KEY}. "
        "Копію збережено на сервері - після виправлення сервер довантажить її сам."
    )

    # Told already: the 20-minute mark is silent, and the steps go on.
    for minute in range(1, 31):
        clock.now = EVENING + timedelta(minutes=minute)
        await backup_job.retry_kept_copies_job()
    assert len(_waiting(spool)) == 1
    assert len(drive["uploads"]) == 5, "the run's try and the steps at 2, 5, 10 and 20"

    # The key is fixed; the copy goes up at its next step, 40 minutes after the run.
    drive["answers"] = [UP]
    clock.now = EVENING + timedelta(minutes=40)
    await backup_job.retry_kept_copies_job()
    assert list(spool.iterdir()) == []


async def test_an_unwritable_spool_is_the_old_delete_and_raise(drive, spool, clock, monkeypatch):
    drive["answers"] = [DOWN]

    def refuse(path, meta):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(backup_job, "_write_meta", refuse)

    with pytest.raises(RuntimeError) as raised:
        await backup_job.auto_backup_database()

    assert str(raised.value) == (
        f"Дамп створено, але завантажити його на Google Диск не вдалося: {TIMEOUT}. "
        f"Зберегти копію на сервері теж не вдалося: запис у {spool} не вдався "
        "(PermissionError: Permission denied)."
    )
    assert list(spool.iterdir()) == []
    assert list(Path("/tmp").glob("prometheya_db_backup_*")) == []


async def test_the_seventh_copy_deletes_the_oldest_and_says_so(drive, spool, clock):
    drive["answers"] = [DOWN]
    for run in range(6):
        clock.now = EVENING + timedelta(hours=12 * run)
        await backup_job.auto_backup_database()
    assert len(_waiting(spool)) == 6

    drive["answers"] = [REFUSED]
    clock.now = EVENING + timedelta(hours=72)
    with pytest.raises(RuntimeError) as raised:
        await backup_job.auto_backup_database()

    assert str(raised.value).endswith(
        "Копію збережено на сервері - після виправлення сервер довантажить її сам. "
        "Найстарішу збережену копію від 27.11 18:10 видалено: на сервері лишаються останні 6."
    )
    names = [path.name for path, _ in _waiting(spool)]
    assert len(names) == 6
    assert "prometheya_db_backup_2026-11-27_18-10.sql.enc" not in names
    assert names[-1] == "prometheya_db_backup_2026-11-30_18-10.sql.enc"


async def test_an_eviction_by_a_copy_that_can_heal_is_said_in_its_alarm(drive, spool, clock):
    drive["answers"] = [DOWN]
    for run in range(7):
        clock.now = EVENING + timedelta(hours=12 * run)
        await backup_job.auto_backup_database()

    newest = _waiting(spool)[-1][1]
    assert newest["evicted"] == ["27.11 18:10"]

    # Every older copy has had its own alarm by now; the newest's says what went.
    for path, meta in _waiting(spool)[:-1]:
        meta["alerted"] = True
        (spool / f"{path.name}.json").write_text(json.dumps(meta), encoding="utf-8")
    clock.advance(minutes=20)
    with pytest.raises(RuntimeError) as raised:
        await backup_job.retry_kept_copies_job()
    assert str(raised.value).endswith(
        "Найстарішу збережену копію від 27.11 18:10 видалено: на сервері лишаються останні 6."
    )


async def test_a_pressed_copy_sends_the_waiting_ones_after_its_own_oldest_first(
    drive, spool, clock
):
    drive["answers"] = [DOWN]
    await backup_job.auto_backup_database()
    clock.now = EVENING + timedelta(hours=10)  # 04:10, Drive still down
    await backup_job.auto_backup_database()
    assert len(_waiting(spool)) == 2

    # 06:00: somebody presses «Зробити копію зараз»; next_try_at is ignored.
    drive["answers"] = [UP]
    clock.now = datetime(2026, 11, 28, 6, 0, tzinfo=KYIV_TZ)
    await backup_job.auto_backup_database(started_by="Програміст Тест")

    names = [upload["name"] for upload in drive["uploads"][-3:]]
    assert names == [
        "prometheya_db_backup_2026-11-28_06-00.sql.enc",
        "prometheya_db_backup_2026-11-27_18-10.sql.enc",
        "prometheya_db_backup_2026-11-28_04-10.sql.enc",
    ]
    assert list(spool.iterdir()) == []
    assert len(drive["notified"]) == 3
    assert "⏱ Копію від 18:10 довантажено о 06:00 з 2-ї спроби." in drive["notified"][1]
    assert all(not upload["plaintext"] for upload in drive["uploads"])


async def test_a_copy_that_fails_its_restore_check_is_kept_and_said_now(
    drive, spool, clock, monkeypatch
):
    drive["answers"] = [DOWN]

    async def broken(parsed, env, enc_path, key):
        raise RuntimeError("Дамп не відновлюється: ERROR: syntax error")

    monkeypatch.setattr(backup_job, "_verify_backup_restores", broken)

    with pytest.raises(RuntimeError) as raised:
        await backup_job.auto_backup_database()

    assert str(raised.value).startswith("Дамп не відновлюється: ERROR: syntax error Дамп створено")
    ((_, meta),) = _waiting(spool)
    assert meta["verify_note"] == (
        "⚠️ Перевірка відновлення не пройшла: Дамп не відновлюється: ERROR: syntax error"
    )
    assert meta["alerted"] is True


async def test_the_standby_never_sends_the_plants_copies(drive, spool, clock, monkeypatch):
    drive["answers"] = [DOWN]
    await backup_job.auto_backup_database()
    monkeypatch.setenv("QUARANTINE", "1")

    clock.advance(minutes=30)
    assert await backup_job.deliver_kept_copies() == 0
    assert len(drive["uploads"]) == 1
    assert len(_waiting(spool)) == 1


async def test_a_sealed_file_a_killed_run_left_joins_the_queue(drive, spool, clock):
    orphan = spool / "prometheya_db_backup_2026-11-27_04-00.sql.enc"
    orphan.write_bytes(b"ciphertext")
    young = spool / "prometheya_db_backup_2026-11-27_18-10.sql.enc"
    young.write_bytes(b"ciphertext")
    old = (EVENING - timedelta(hours=14)).timestamp()
    os.utime(orphan, (old, old))
    drive["answers"] = [UP]

    assert await backup_job.deliver_kept_copies() == 1

    # The old one went up; the young one may be a run still sealing -- left alone.
    assert [upload["name"] for upload in drive["uploads"]] == [orphan.name]
    assert sorted(path.name for path in spool.iterdir()) == [young.name]


def test_the_steps_are_the_designs():
    failed = EVENING
    offsets = [
        int((backup_job._next_try(failed, tries) - failed).total_seconds() // 60)
        for tries in range(1, 10)
    ]
    assert offsets == [2, 5, 10, 20, 40, 60, 120, 180, 240]
    assert backup_job.BACKUP_SPOOL_KEEP == 6
    assert backup_job.LATE_ALARM_MINUTES == 20


def test_the_card_reads_what_waits_and_nothing_else(spool):
    assert backup_job.waiting_copies() == []
    sealed = spool / "prometheya_db_backup_2026-11-27_18-10.sql.enc"
    sealed.write_bytes(b"x" * 44_642)
    meta = {
        "made_at": "2026-11-27T18:10:00+02:00",
        "reason": TIMEOUT,
        "next_try_at": "2026-11-27T18:12:00+02:00",
    }
    (spool / f"{sealed.name}.json").write_text(json.dumps(meta), encoding="utf-8")
    # A file still being sealed (no sidecar) is not on the card.
    (spool / "prometheya_db_backup_2026-11-28_04-00.sql.enc").write_bytes(b"y")

    assert backup_job.waiting_copies() == [
        {
            "name": sealed.name,
            "made_at": "2026-11-27T18:10:00+02:00",
            "size_bytes": 44_642,
            "reason": TIMEOUT,
            "next_try_at": "2026-11-27T18:12:00+02:00",
        }
    ]
