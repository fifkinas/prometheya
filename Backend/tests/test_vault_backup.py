"""The password vault's copy («И-5a»): consistent while the vault writes, and whole.

`services/vault_backup.py` copies Vaultwarden's data volume for the nightly
Drive copy and the standby's bundle. The case it exists for is the one a plain
file copy gets wrong: the vault runs SQLite in WAL mode, so the last changes
sit in `db.sqlite3-wal` until a checkpoint, and a copy of `db.sqlite3` alone
restores without them. These tests hold a writer open with commits that were
never checkpointed and prove the copy has them.
"""

import io
import json
import os
import re
import sqlite3
import subprocess
import sys
import tarfile
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from core.timeutils import KYIV_TZ
from services import vault_backup

BACKEND = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def sign_dir(tmp_path: Path, monkeypatch) -> Path:
    """«И-5a-fix-2»: the sidecar's signing key in tmp_path, never in a real /sign."""
    folder = tmp_path / "sign"
    folder.mkdir()
    monkeypatch.setattr(vault_backup, "VAULT_SIGN_DIR", folder)
    monkeypatch.setenv("VAULT_SIGN_DIR", str(folder))
    return folder


def _vault(data_dir: Path, *, users: int = 2, items: int = 3) -> sqlite3.Connection:
    """A vault-shaped data directory; the returned writer is still open, nothing checkpointed."""
    data_dir.mkdir(parents=True, exist_ok=True)
    writer = sqlite3.connect(data_dir / vault_backup.VAULT_DB)
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute("PRAGMA wal_autocheckpoint=0")
    writer.execute("CREATE TABLE users (uuid TEXT PRIMARY KEY, email TEXT)")
    writer.execute("CREATE TABLE ciphers (uuid TEXT PRIMARY KEY, data TEXT)")
    writer.commit()
    for n in range(users):
        writer.execute("INSERT INTO users VALUES (?, ?)", (f"u{n}", f"u{n}@example.com"))
    for n in range(items):
        writer.execute("INSERT INTO ciphers VALUES (?, ?)", (f"c{n}", "encrypted"))
    writer.commit()
    (data_dir / "rsa_key.pem").write_text("test placeholder, not a key\n", encoding="utf-8")
    (data_dir / "config.json").write_text(json.dumps({"admin_token": "x"}), encoding="utf-8")
    (data_dir / "attachments" / "c0").mkdir(parents=True)
    (data_dir / "attachments" / "c0" / "scan.bin").write_bytes(b"scan")
    (data_dir / "sends").mkdir()
    (data_dir / "sends" / "s.bin").write_bytes(b"send")
    (data_dir / "icon_cache").mkdir()
    (data_dir / "icon_cache" / "example.com.png").write_bytes(b"png")
    return writer


def _members(tar_path: Path) -> list[str]:
    with tarfile.open(tar_path) as archive:
        return sorted(archive.getnames())


def _restored_counts(tar_path: Path, into: Path) -> tuple[int, int]:
    with tarfile.open(tar_path) as archive:
        member = archive.extractfile(vault_backup.VAULT_DB)
        assert member is not None
        (into / "restored.sqlite3").write_bytes(member.read())
    restored = sqlite3.connect(into / "restored.sqlite3")
    try:
        users = restored.execute("SELECT count(*) FROM users").fetchone()[0]
        items = restored.execute("SELECT count(*) FROM ciphers").fetchone()[0]
    finally:
        restored.close()
    return users, items


def test_the_copy_holds_what_is_still_in_the_wal(tmp_path: Path):
    data = tmp_path / "data"
    writer = _vault(data)
    try:
        assert (data / "db.sqlite3-wal").stat().st_size > 0, "the commits must sit in the WAL"
        target = tmp_path / "vault.tar"

        copy = vault_backup.snapshot_to_file(target, data)

        assert copy is not None
        assert (copy.users, copy.items, copy.files) == (2, 3, 4)
        assert copy.size_bytes == target.stat().st_size
        if os.name == "posix":
            assert target.stat().st_mode & 0o777 == 0o600, "the copy holds the admin token"
        assert _restored_counts(target, tmp_path) == (2, 3)
    finally:
        writer.close()


def test_the_copy_carries_the_key_and_the_files_and_never_the_cache_or_the_log(tmp_path: Path):
    data = tmp_path / "data"
    writer = _vault(data)
    try:
        target = tmp_path / "vault.tar"
        vault_backup.snapshot_to_file(target, data)
    finally:
        writer.close()
    assert _members(target) == [
        "attachments/c0/scan.bin",
        "config.json",
        "db.sqlite3",
        "rsa_key.pem",
        "sends/s.bin",
    ]


def test_without_files_leaves_the_attachments_to_the_drive_copy(tmp_path: Path):
    data = tmp_path / "data"
    writer = _vault(data)
    try:
        target = tmp_path / "vault.tar"
        copy = vault_backup.snapshot_to_file(target, data, with_files=False)
    finally:
        writer.close()
    assert copy is not None and copy.files == 2
    assert _members(target) == ["config.json", "db.sqlite3", "rsa_key.pem"]


def test_the_copy_keeps_the_wal_header_and_still_proves_itself(tmp_path: Path):
    """The restored file is the vault's own (WAL); the check reads it all the same."""
    data = tmp_path / "data"
    writer = _vault(data)
    try:
        target = tmp_path / "vault.tar"
        vault_backup.snapshot_to_file(target, data)
    finally:
        writer.close()
    with tarfile.open(target) as archive:
        member = archive.extractfile(vault_backup.VAULT_DB)
        assert member is not None
        header = member.read(100)
    assert header[18:20] == b"\x02\x02"
    checked = vault_backup.verify_vault_tar(target)
    assert (checked.users, checked.items, checked.files) == (2, 3, 4)


def test_no_vault_is_none_and_leaves_no_file(tmp_path: Path):
    target = tmp_path / "vault.tar"
    assert vault_backup.vault_present(tmp_path / "missing") is False
    assert vault_backup.snapshot_to_file(target, tmp_path / "missing") is None
    assert not target.exists()


def test_a_copy_without_the_signing_key_is_refused(tmp_path: Path):
    data = tmp_path / "data"
    _vault(data).close()
    (data / "rsa_key.pem").unlink()
    target = tmp_path / "vault.tar"
    vault_backup.snapshot_to_file(target, data)
    with pytest.raises(RuntimeError, match="rsa_key"):
        vault_backup.verify_vault_tar(target)


def test_a_tar_without_the_database_is_refused(tmp_path: Path):
    target = tmp_path / "vault.tar"
    with tarfile.open(target, "w") as archive:
        info = tarfile.TarInfo("rsa_key.pem")
        info.size = 3
        archive.addfile(info, io.BytesIO(b"key"))
    with pytest.raises(RuntimeError, match=r"db.sqlite3"):
        vault_backup.verify_vault_tar(target)


def test_a_damaged_database_is_refused(tmp_path: Path):
    target = tmp_path / "vault.tar"
    junk = b"SQLite format 3\x00" + b"\x00" * 84 + b"\xff" * 4000
    with tarfile.open(target, "w") as archive:
        for name, data in ((vault_backup.VAULT_DB, junk), ("rsa_key.pem", b"key")):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    with pytest.raises((RuntimeError, sqlite3.DatabaseError)):
        vault_backup.verify_vault_tar(target)


def _cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(  # noqa: S603 — this interpreter, a fixed module
        [sys.executable, "-m", "services.vault_backup", *args],
        capture_output=True,
        cwd=BACKEND,
        timeout=120,
    )


def test_the_command_without_a_vault_writes_nothing_and_succeeds(tmp_path: Path):
    """serve.sh drops an empty file: the bundle goes without a vault, the pull goes on."""
    done = _cli("--stdout", "--data-dir", str(tmp_path / "missing"))
    assert (done.returncode, done.stdout) == (0, b"")
    assert b"no vault database" in done.stderr


def test_the_command_writes_a_tar_the_restore_check_accepts(tmp_path: Path):
    data = tmp_path / "data"
    writer = _vault(data)
    try:
        done = _cli("--stdout", "--without-files", "--data-dir", str(data))
    finally:
        writer.close()
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    target = tmp_path / "bundle-vault.tar"
    target.write_bytes(done.stdout)
    assert _members(target) == ["config.json", "db.sqlite3", "rsa_key.pem"]
    checked = vault_backup.verify_vault_tar(target)
    assert (checked.users, checked.items) == (2, 3)


# --- the sealed copies and the sidecar's loop («В-32») ------------------------


def _keys(tmp_path: Path) -> tuple[Path, Path]:
    from core import vault_seal

    folder = tmp_path / "keys"
    folder.mkdir()
    return vault_seal.keygen(folder)


def _open_copy(sealed: Path, key: Path, into: Path) -> Path:
    from core import vault_seal

    opened = into / (sealed.name + ".tar")
    vault_seal.open_file(str(sealed), str(opened), vault_seal.load_private(key.read_bytes()))
    return opened


def _at(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=KYIV_TZ)


def test_a_night_seals_both_copies_of_one_snapshot_that_only_the_key_opens(tmp_path: Path):
    data = tmp_path / "data"
    out = tmp_path / "backups"
    key, pub = _keys(tmp_path)
    writer = _vault(data)
    try:
        meta = vault_backup.seal_copy(
            out, moment=_at("2026-10-24T02:20:00"), nightly=True, data_dir=data, pub_path=pub
        )
    finally:
        writer.close()
    assert meta is not None
    assert (meta["stamp"], meta["kind"], meta["users"], meta["items"]) == (
        "20261024-0220",
        "nightly",
        2,
        3,
    )
    assert sorted(p.name for p in out.iterdir()) == [
        "latest.meta.json",
        "sign.pub",
        "vault_20261024-0220.core.enc",
        "vault_20261024-0220.core.enc.sig",
        "vault_20261024-0220.full.enc",
        "vault_20261024-0220.full.enc.sig",
        "vault_20261024-0220.meta.json",
    ]
    assert json.loads((out / "latest.meta.json").read_text(encoding="utf-8")) == meta
    for kind, members in (
        (
            "full",
            ["attachments/c0/scan.bin", "config.json", "db.sqlite3", "rsa_key.pem", "sends/s.bin"],
        ),
        ("core", ["config.json", "db.sqlite3", "rsa_key.pem"]),
    ):
        sealed = out / meta["copies"][kind]["file"]
        assert vault_backup.sha256_of(sealed) == meta["copies"][kind]["sha256"]
        assert b"SQLite format 3" not in sealed.read_bytes(), "nothing unsealed in the volume"
        opened = _open_copy(sealed, key, tmp_path)
        assert _members(opened) == members
        assert _restored_counts(opened, tmp_path) == (2, 3)


def test_an_on_demand_copy_goes_under_now_and_leaves_latest_alone(tmp_path: Path):
    data = tmp_path / "data"
    out = tmp_path / "backups"
    _, pub = _keys(tmp_path)
    _vault(data).close()
    meta = vault_backup.seal_copy(
        out,
        moment=_at("2026-10-24T11:05:09"),
        nightly=False,
        with_full=False,
        data_dir=data,
        pub_path=pub,
    )
    assert meta is not None and set(meta["copies"]) == {"core"}
    assert sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()) == [
        "now/vault_20261024-110509.core.enc",
        "now/vault_20261024-110509.core.enc.sig",
        "now/vault_20261024-110509.meta.json",
        "sign.pub",
    ]


def test_every_copy_is_signed_by_one_key_kept_in_the_sidecars_volume(
    tmp_path: Path, sign_dir: Path
):
    """«И-5a-fix-2»: <file>.sig beside each copy, sign.pub beside them all, one key for ever."""
    from core import vault_seal

    data = tmp_path / "data"
    out = tmp_path / "backups"
    _, pub = _keys(tmp_path)
    _vault(data).close()
    first = vault_backup.seal_copy(
        out, moment=_at("2026-10-24T02:20:00"), nightly=True, data_dir=data, pub_path=pub
    )
    second = vault_backup.seal_copy(
        out, moment=_at("2026-10-25T02:20:00"), nightly=True, data_dir=data, pub_path=pub
    )
    assert first is not None and second is not None
    public = vault_seal.load_sign_public((out / "sign.pub").read_text(encoding="ascii"))
    fingerprint = vault_seal.fingerprint(public)
    assert first["sign_fingerprint"] == second["sign_fingerprint"] == fingerprint
    for meta in (first, second):
        for copy in meta["copies"].values():
            sealed = out / copy["file"]
            assert copy["sig"] == f"{copy['file']}.sig"
            assert vault_seal.verify_file(sealed, out / copy["sig"], public) == copy["file"]
    assert [p.name for p in sign_dir.iterdir()] == ["vault_sign.key"]
    assert not list(out.glob("*.key")), "the signing key never lands beside the copies"
    if os.name == "posix":
        assert (sign_dir / "vault_sign.key").stat().st_mode & 0o777 == 0o600


def test_the_daemon_publishes_its_signing_key_before_any_copy(
    tmp_path: Path, monkeypatch, sign_dir: Path
):
    """sign.pub at start, before any copy: what the backend uploads and the standby pins."""
    monkeypatch.setattr(vault_backup, "VAULT_DATA_DIR", tmp_path / "no-vault")
    out = tmp_path / "backups"
    clock = FakeClock(_at("2026-10-24T10:00:00"))

    vault_backup.daemon(out, clock=clock, sleep=clock.sleep, nights=0)

    assert (out / "sign.pub").is_file()
    assert not list(out.glob("vault_*")), "no vault, no copy"


def test_no_vault_seals_nothing_and_no_key_is_an_error(tmp_path: Path):
    out = tmp_path / "backups"
    _, pub = _keys(tmp_path)
    moment = _at("2026-10-24T02:20:00")
    assert (
        vault_backup.seal_copy(
            out, moment=moment, nightly=True, data_dir=tmp_path / "missing", pub_path=pub
        )
        is None
    )
    data = tmp_path / "data"
    _vault(data).close()
    with pytest.raises(RuntimeError, match="no public key"):
        vault_backup.seal_copy(
            out, moment=moment, nightly=True, data_dir=data, pub_path=tmp_path / "none.pub"
        )
    assert not out.exists() or not any(out.rglob("*.enc"))


def test_the_prune_keeps_seven_days_and_always_the_newest_night(tmp_path: Path):
    out = tmp_path / "backups"
    (out / "now").mkdir(parents=True)
    # Each copy's .sig («И-5a-fix-2») goes with its copy; sign.pub is never pruned.
    suffixes = ("core.enc", "core.enc.sig", "full.enc", "full.enc.sig", "meta.json")
    for stamp in ("20261010-0220", "20261016-0220", "20261017-0220", "20261023-0220"):
        for suffix in suffixes:
            (out / f"vault_{stamp}.{suffix}").write_bytes(b"x")
    for stamp in ("20261022-230000", "20261024-003000"):
        (out / "now" / f"vault_{stamp}.core.enc").write_bytes(b"x")
        (out / "now" / f"vault_{stamp}.core.enc.sig").write_bytes(b"x")
    (out / "latest.meta.json").write_text("{}", encoding="utf-8")
    (out / "sign.pub").write_text("key\n", encoding="utf-8")
    (out / "notes.txt").write_text("not ours", encoding="utf-8")

    removed = vault_backup.prune(out, _at("2026-10-24T01:00:00"))

    assert sorted(removed) == [
        "now/vault_20261022-230000.core.enc",
        "now/vault_20261022-230000.core.enc.sig",
        *(f"vault_20261010-0220.{s}" for s in suffixes),
        *(f"vault_20261016-0220.{s}" for s in suffixes),
    ]
    for kept in ("latest.meta.json", "notes.txt", "sign.pub"):
        assert (out / kept).exists(), kept
    # A sidecar that stopped sealing a month ago keeps its last night.
    assert vault_backup.prune(out, _at("2026-11-30T10:00:00")) == [
        *(f"vault_20261017-0220.{s}" for s in suffixes),
        "now/vault_20261024-003000.core.enc",
        "now/vault_20261024-003000.core.enc.sig",
    ]
    assert (out / "vault_20261023-0220.full.enc").exists()
    assert (out / "vault_20261023-0220.full.enc.sig").exists()


class FakeClock:
    """Kyiv time that moves only when the daemon sleeps."""

    def __init__(self, start: datetime):
        self.now = start
        self.slept = 0.0

    def __call__(self) -> datetime:
        return self.now

    def sleep(self, seconds: float) -> None:
        assert 0 < seconds <= vault_backup.MAX_SLEEP_S
        self.slept += seconds
        self.now += timedelta(seconds=seconds)


@pytest.fixture
def sidecar(tmp_path: Path, monkeypatch):
    data = tmp_path / "data"
    _vault(data).close()
    _, pub = _keys(tmp_path)
    monkeypatch.setattr(vault_backup, "VAULT_DATA_DIR", data)
    monkeypatch.setattr(vault_backup, "VAULT_BACKUP_PUB", pub)
    return tmp_path / "backups"


def _nights(out: Path) -> list[str]:
    return sorted(p.name.split(".")[0] for p in out.glob("vault_*.full.enc"))


def test_the_daemon_seals_once_a_night_at_two_twenty(sidecar: Path):
    clock = FakeClock(_at("2026-10-24T10:00:00"))
    # A fresh night already there: no copy at start.
    vault_backup.seal_copy(sidecar, moment=_at("2026-10-24T02:20:00"), nightly=True)

    vault_backup.daemon(sidecar, clock=clock, sleep=clock.sleep, nights=3)

    assert _nights(sidecar) == [
        "vault_20261024-0220",
        "vault_20261025-0220",
        "vault_20261026-0220",
        "vault_20261027-0220",
    ]
    assert clock.now == _at("2026-10-27T02:20:00")
    latest = json.loads((sidecar / "latest.meta.json").read_text(encoding="utf-8"))
    assert latest["stamp"] == "20261027-0220"


def test_the_daemon_catches_up_a_missed_night_at_start(sidecar: Path):
    clock = FakeClock(_at("2026-10-24T10:00:00"))

    vault_backup.daemon(sidecar, clock=clock, sleep=clock.sleep, nights=0)

    assert _nights(sidecar) == ["vault_20261024-1000"]
    assert clock.slept == 0


def test_the_daemon_prunes_past_seven_days(sidecar: Path):
    clock = FakeClock(_at("2026-10-24T03:00:00"))

    vault_backup.daemon(sidecar, clock=clock, sleep=clock.sleep, nights=9)

    nights = _nights(sidecar)
    assert nights[-1] == "vault_20261102-0220"
    assert nights[0] == "vault_20261026-0220", "the start copy and the first night are pruned"
    assert len(nights) == 8


def test_a_night_that_fails_keeps_the_daemon_alive(sidecar: Path, monkeypatch):
    clock = FakeClock(_at("2026-10-24T10:00:00"))
    vault_backup.seal_copy(sidecar, moment=_at("2026-10-24T02:20:00"), nightly=True)
    real = vault_backup.seal_copy
    calls: list[datetime] = []

    def flaky(out_dir, *, moment, nightly, **kwargs):
        calls.append(moment)
        if len(calls) == 1:
            raise OSError("disk full")
        return real(out_dir, moment=moment, nightly=nightly, **kwargs)

    monkeypatch.setattr(vault_backup, "seal_copy", flaky)

    vault_backup.daemon(sidecar, clock=clock, sleep=clock.sleep, nights=2)

    assert _nights(sidecar) == ["vault_20261024-0220", "vault_20261026-0220"]


def test_the_daemon_marks_its_start_before_the_first_sleep(sidecar: Path):
    """«И-5a-quiet»: the marker tells the backend the sidecar ran, a copy or not."""
    clock = FakeClock(_at("2026-10-24T10:00:00"))
    seen: list[bool] = []
    first_sleep = clock.sleep

    def sleep(seconds: float) -> None:
        seen.append((sidecar / vault_backup.SIDECAR_STARTED).is_file())
        first_sleep(seconds)

    vault_backup.daemon(sidecar, clock=clock, sleep=sleep, nights=1)

    assert seen and seen[0], "written before the daemon first sleeps"
    marker = sidecar / vault_backup.SIDECAR_STARTED
    assert marker.read_text(encoding="ascii") == "2026-10-24T10:00:00+03:00\n"
    assert not list(sidecar.glob(".*.partial")), "written through a temp file and renamed"
    # The prune never takes it: it is not a copy's name.
    assert marker.is_file()


def test_a_marker_that_cannot_be_written_never_stops_the_daemon(sidecar: Path, monkeypatch):
    clock = FakeClock(_at("2026-10-24T10:00:00"))
    real = vault_backup._write_atomically

    def refuse_the_marker(path: Path, data: bytes) -> None:
        if path.name == vault_backup.SIDECAR_STARTED:
            raise PermissionError("read-only volume")
        real(path, data)

    monkeypatch.setattr(vault_backup, "_write_atomically", refuse_the_marker)

    assert vault_backup.mark_started(sidecar, clock()) is False
    assert vault_backup.daemon(sidecar, clock=clock, sleep=clock.sleep, nights=1) == 0
    assert not (sidecar / vault_backup.SIDECAR_STARTED).exists()
    assert _nights(sidecar) == ["vault_20261024-1000", "vault_20261025-0220"]


def test_seal_now_prints_the_meta_and_the_sealed_copy_matches_it(tmp_path: Path):
    data = tmp_path / "data"
    out = tmp_path / "backups"
    key, pub = _keys(tmp_path)
    _vault(data).close()
    done = _cli(
        "--seal-now", "--core", "--data-dir", str(data), "--out-dir", str(out), "--pub", str(pub)
    )
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    name = done.stdout.decode().strip()
    assert re.fullmatch(r"now/vault_\d{8}-\d{6}\.meta\.json", name)
    meta = json.loads((out / name).read_text(encoding="utf-8"))
    sealed = out / "now" / meta["copies"]["core"]["file"]
    assert vault_backup.sha256_of(sealed) == meta["copies"]["core"]["sha256"]
    assert _restored_counts(_open_copy(sealed, key, tmp_path), tmp_path) == (2, 3)
    assert not (out / "latest.meta.json").exists()


def test_seal_now_without_a_vault_prints_nothing_and_without_a_key_fails(tmp_path: Path):
    _keys(tmp_path)
    out = str(tmp_path / "backups")
    none = _cli("--seal-now", "--core", "--data-dir", str(tmp_path / "x"), "--out-dir", out)
    assert (none.returncode, none.stdout) == (0, b"")
    data = tmp_path / "data"
    _vault(data).close()
    keyless = _cli(
        "--seal-now",
        "--core",
        "--data-dir",
        str(data),
        "--out-dir",
        out,
        "--pub",
        str(tmp_path / "x.pub"),
    )
    assert keyless.returncode == 1 and keyless.stdout == b""
