# -*- coding: utf-8 -*-
"""
The nightly backup, and the properties that made it unrestorable.

The 04:00 job dumped the database, encrypted it, uploaded it to Drive and
Telegrammed «БЕКАП СИСТЕМИ УСПІШНИЙ» to the director. It had never been
restored, and it did not restore: `psql -v ON_ERROR_STOP=1` stopped on line 13
and left an empty database. Nothing about the file gave that away -- it was the
right size and it decrypted to the right bytes.

The full chain (dump -> encrypt -> decrypt -> restore -> compare row counts)
needs a real Postgres and the client tools, so it lives in
`scripts/check_backup_restore.py` and runs in CI. What is here is what can be
asserted without them, and it is the part most likely to be undone by accident:
the flags.
"""
import pytest

from services import scheduler_service as sched

pytestmark = pytest.mark.asyncio


def _command():
    from urllib.parse import urlparse

    parsed = urlparse("postgresql://admin:secret@db:5432/factory_db")
    return sched.build_pg_dump_command(parsed, "/tmp/backup.sql")


async def test_the_dump_can_be_restored_into_a_database_that_does_not_have_the_tables_yet():
    """
    `pg_dump --clean` alone emits bare `DROP TABLE public.work_logs;`.

    The target of a real restore is a database somebody has just created, where
    none of those objects exist, so the first DROP is an error. Restored
    properly -- with ON_ERROR_STOP, which is the only way to know a restore
    worked -- it stopped on line 21 with nothing restored. Restored without it,
    psql printed 103 errors and exited 0, which is worse: the operator cannot
    tell the expected noise from the failure that matters.
    """
    command = _command()
    assert "--clean" in command
    assert "--if-exists" in command, "a restore into a fresh database fails on the first DROP"


async def test_the_dump_can_be_restored_by_someone_who_is_not_its_owner():
    """
    Without these the dump carries `ALTER TABLE ... OWNER TO admin` and the
    matching GRANTs, so restoring it anywhere that role does not exist -- a
    rented box the morning after a fire, a colleague's laptop, a fresh compose
    stack -- fails on every object. A recovery is exactly the situation where
    the target is not the machine the dump came from.
    """
    command = _command()
    assert "--no-owner" in command
    assert "--no-privileges" in command


async def test_the_password_does_not_go_on_the_command_line():
    """Process arguments are readable by anyone who can run ps in the container."""
    assert "secret" not in " ".join(_command())


async def test_the_verification_refuses_to_touch_the_live_database(monkeypatch):
    """
    The check restores into a throwaway database and drops it afterwards. If
    that name ever equalled the live one, the verification step would drop the
    factory -- from inside the job whose entire purpose is not losing it.
    """
    from urllib.parse import urlparse

    monkeypatch.setattr(sched, "RESTORE_CHECK_DB", "factory_db")
    parsed = urlparse("postgresql://admin:secret@db:5432/factory_db")

    with pytest.raises(RuntimeError, match="не може збігатися"):
        await sched._verify_backup_restores(parsed, {}, "/tmp/nothing.enc")


async def test_verification_is_on_by_default():
    """
    It can be turned off for an installation where restoring nightly is too
    expensive, but the default must be the one that tells the truth: a backup
    nobody has restored is a hope, and the success message says «успішний».
    """
    assert sched.BACKUP_VERIFY is True
