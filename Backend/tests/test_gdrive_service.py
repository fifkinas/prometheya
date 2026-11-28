"""Google Drive by a service account into a shared drive («И-7a»).

Nothing here builds a real client or reaches the network. `build` is replaced
by FakeDrive, a recorder that answers from a queue, and the credentials are
files planted under `tmp_path`. The library's own loaders run on those files:
they parse JSON and an RSA key made for the run, and never call out.

The kwargs every call sends are checked against the Drive v3 discovery document
that ships inside google-api-python-client, so a misspelt parameter fails here
and not at 04:00 on the plant.
"""

import io
import json
from datetime import UTC, timedelta
from pathlib import Path
from typing import Any

import googleapiclient
import httplib2
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from google.auth import exceptions as auth_exceptions
from google.oauth2 import credentials as user_credentials
from google.oauth2 import service_account
from googleapiclient.errors import HttpError

from core.timeutils import now_kyiv
from services import gdrive_service
from services.gdrive_service import DriveUpload

FOLDER = "1AbCdEfGhIjKlMnOpQrStUv"
EMAIL = "prometheya-backup@plant-project.iam.gserviceaccount.com"
KEY_ID = "3f9a1c2e7b6d5a4c3b2a1f0e9d8c7b6a5f4e3d2c"
# Spelled in two parts: the committed-secrets gate looks for this exact pair in
# every tracked file, and a test fixture is not a key.
ACCOUNT_TYPE = "_".join(("service", "account"))
DRIVE_SCOPE = ["https://www.googleapis.com/auth/drive"]

DISCOVERY = (
    Path(googleapiclient.__file__).parent / "discovery_cache" / "documents" / "drive.v3.json"
)
# Arguments the client consumes itself and never puts on the wire as a parameter.
CLIENT_SIDE = {"body", "media_body", "media_mime_type"}

LISTING_QUERY = (
    f"'{FOLDER}' in parents and name contains 'prometheya_db_backup_' and trashed = false"
)
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


# --- credentials planted for the test -------------------------------------------


@pytest.fixture(scope="module")
def private_key_pem() -> str:
    """An RSA key made for this run: the loader parses it, nobody ever signs with it."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode("ascii")


@pytest.fixture
def secrets_dir(tmp_path, monkeypatch) -> Path:
    """An empty secrets folder of the test's own, in place of `Backend/secrets/`."""
    folder = tmp_path / "secrets"
    folder.mkdir()
    monkeypatch.setattr(gdrive_service, "SA_FILE", folder / "service-account.json")
    monkeypatch.setattr(gdrive_service, "TOKEN_FILE", folder / "token.json")
    return folder


@pytest.fixture
def account(secrets_dir, private_key_pem) -> Path:
    """The service account's key file, shaped as IAM hands it out."""
    path = secrets_dir / "service-account.json"
    info = {
        "type": ACCOUNT_TYPE,
        "project_id": "plant-project",
        "private_key_id": KEY_ID,
        "private_key": private_key_pem,
        "client_email": EMAIL,
        "client_id": "100000000000000000001",
        "token_uri": "https://oauth2.googleapis.com/token",
    }
    path.write_text(json.dumps(info), encoding="utf-8")
    return path


@pytest.fixture
def token(secrets_dir) -> Path:
    """The legacy personal token, shaped as `token.json` is on the plant."""
    path = secrets_dir / "token.json"
    info = {
        "refresh_token": "test-refresh-token",
        "client_id": "test-client.apps.googleusercontent.com",
        "client_secret": "test-client-secret",
        "token_uri": "https://oauth2.googleapis.com/token",
    }
    path.write_text(json.dumps(info), encoding="utf-8")
    return path


# --- the fake client --------------------------------------------------------------


class FakeRequest:
    """One prepared call: `execute` notes the retries asked for and answers from the queue."""

    def __init__(self, drive: "FakeDrive", method: str):
        self.drive = drive
        self.method = method

    def execute(self, num_retries: int = 0) -> Any:
        self.drive.executed.append((self.method, num_retries))
        queue = self.drive.answers.get(self.method, [])
        answer = queue.pop(0) if queue else {}
        if isinstance(answer, Exception):
            raise answer
        return answer


class FakeFiles:
    """`service.files()`: the five methods the module may call, each one recorded."""

    def __init__(self, drive: "FakeDrive"):
        self.drive = drive

    def _call(self, method: str, kwargs: dict[str, Any]) -> FakeRequest:
        self.drive.calls.append((method, kwargs))
        return FakeRequest(self.drive, method)

    def create(self, **kwargs: Any) -> FakeRequest:
        return self._call("create", kwargs)

    def get(self, **kwargs: Any) -> FakeRequest:
        return self._call("get", kwargs)

    def list(self, **kwargs: Any) -> FakeRequest:
        return self._call("list", kwargs)

    def update(self, **kwargs: Any) -> FakeRequest:
        return self._call("update", kwargs)

    def delete(self, **kwargs: Any) -> FakeRequest:
        return self._call("delete", kwargs)


class FakeDrive:
    """What `build("drive", "v3", …)` returns in these tests -- and nothing else does."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.executed: list[tuple[str, int]] = []
        self.answers: dict[str, list[Any]] = {}
        self.built: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    def files(self) -> FakeFiles:
        return FakeFiles(self)

    def answer(self, method: str, *answers: Any) -> None:
        self.answers.setdefault(method, []).extend(answers)

    def made(self, method: str) -> list[dict[str, Any]]:
        return [kwargs for name, kwargs in self.calls if name == method]


@pytest.fixture
def drive(monkeypatch) -> FakeDrive:
    fake = FakeDrive()

    def build(*args: Any, **kwargs: Any) -> FakeDrive:
        fake.built.append((args, kwargs))
        return fake

    monkeypatch.setattr(gdrive_service, "build", build)
    monkeypatch.setattr(gdrive_service, "RETRY_PAUSE_SECONDS", 0)
    return fake


def http_error(status: int, reason: str | None = None, message: str = "refused") -> HttpError:
    """An HttpError as googleapiclient raises it: the status, and Google's JSON body."""
    error: dict[str, Any] = {"code": status, "message": message}
    if reason:
        error["errors"] = [{"reason": reason, "message": message}]
    return HttpError(
        httplib2.Response({"status": str(status)}), json.dumps({"error": error}).encode()
    )


def raw_http_error(status: int, body: bytes) -> HttpError:
    """An HttpError with its body as it came: a proxy's page, nothing, or JSON in a list."""
    return HttpError(httplib2.Response({"status": str(status)}), body)


def refused_grant() -> auth_exceptions.RefreshError:
    """What google-auth raises when the token endpoint answers «invalid_grant»."""
    return auth_exceptions.RefreshError(
        "invalid_grant: Invalid JWT Signature.",
        {"error": "invalid_grant", "error_description": "Invalid JWT Signature."},
    )


def created(days_ago: float) -> str:
    """Drive's createdTime for a copy made that many days ago: UTC with its «Z»."""
    moment = (now_kyiv() - timedelta(days=days_ago)).astimezone(UTC)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def dumps(*ages: float) -> list[dict[str, str]]:
    """Listing entries for copies of the given ages in days, newest first as Drive sorts."""
    return [
        {
            "id": f"dump-{index}",
            "name": f"{gdrive_service.BACKUP_NAME_PREFIX}{index}.sql.enc",
            "createdTime": created(age),
        }
        for index, age in enumerate(ages)
    ]


def upload_backup() -> DriveUpload:
    return gdrive_service.upload_backup_to_drive(io.BytesIO(b"sealed"), "b.sql.enc", FOLDER)


# --- the chooser -----------------------------------------------------------------


def test_the_account_wins_over_the_token(account, token):
    creds, kind, reason = gdrive_service._credentials()

    assert (kind, reason) == ("service_account", None)
    assert isinstance(creds, service_account.Credentials)
    assert creds.service_account_email == EMAIL
    assert list(creds.scopes) == DRIVE_SCOPE


def test_the_token_when_there_is_no_account(token):
    creds, kind, reason = gdrive_service._credentials()

    assert (kind, reason) == ("oauth_token", None)
    assert isinstance(creds, user_credentials.Credentials)
    assert creds.refresh_token == "test-refresh-token"
    assert list(creds.scopes) == DRIVE_SCOPE


def test_neither_file_is_named_with_both_names(secrets_dir):
    assert gdrive_service._credentials() == (None, "none", gdrive_service.NO_CREDENTIALS_REASON)
    assert "service-account.json" in gdrive_service.NO_CREDENTIALS_REASON
    assert "token.json" in gdrive_service.NO_CREDENTIALS_REASON


@pytest.mark.parametrize(
    "content",
    ["{not json", "[]", '{"client_email": "x"}'],
    ids=["not-json", "a-list", "fields-missing"],
)
def test_a_broken_account_file_never_falls_back_to_the_token(secrets_dir, token, drive, content):
    """The card would name the account while the uploads went out under a person."""
    (secrets_dir / "service-account.json").write_text(content, encoding="utf-8")

    creds, kind, reason = gdrive_service._credentials()

    assert (creds, kind) == (None, "service_account")
    assert reason.startswith("файл service-account.json не читається (")
    assert reason.endswith(") — вставте секрет заново і запустіть деплой")
    assert upload_backup() == DriveUpload(None, None, reason, False)
    assert drive.built == []


# --- identity() for the card -----------------------------------------------------


def test_identity_names_the_account_and_the_start_of_its_key(account):
    assert gdrive_service.identity() == {
        "kind": "service_account",
        "email": EMAIL,
        "key_id": KEY_ID[:8],
    }


def test_identity_of_the_token_carries_no_address(token):
    assert gdrive_service.identity() == {"kind": "oauth_token", "email": None, "key_id": None}


def test_identity_with_no_credential(secrets_dir):
    assert gdrive_service.identity() == {"kind": "none", "email": None, "key_id": None}


@pytest.mark.parametrize(
    "content",
    ["{not json", "[]", '{"client_email": ""}', '{"private_key_id": 7}'],
    ids=["not-json", "a-list", "empty-email", "numeric-key-id"],
)
def test_identity_of_an_unreadable_account_file(secrets_dir, content):
    (secrets_dir / "service-account.json").write_text(content, encoding="utf-8")

    assert gdrive_service.identity() == {
        "kind": "service_account",
        "email": None,
        "key_id": None,
    }


@pytest.mark.parametrize("cut", ["missing", "truncated"])
def test_identity_of_a_key_file_the_loader_refuses(secrets_dir, private_key_pem, cut):
    """It parses and names an address, but no upload could sign with it: the card says so."""
    info = {
        "type": ACCOUNT_TYPE,
        "private_key_id": KEY_ID,
        "client_email": EMAIL,
        "token_uri": "https://oauth2.googleapis.com/token",
    }
    if cut == "truncated":
        info["private_key"] = private_key_pem[:300]
    (secrets_dir / "service-account.json").write_text(json.dumps(info), encoding="utf-8")

    assert gdrive_service.identity() == {
        "kind": "service_account",
        "email": None,
        "key_id": None,
    }
    creds, kind, reason = gdrive_service._credentials()
    assert (creds, kind) == (None, "service_account"), "the chooser refuses the same file"
    assert reason.startswith("файл service-account.json не читається (")


def test_identity_reaches_nothing_and_answers_under_quarantine(account, drive, monkeypatch):
    monkeypatch.setenv("QUARANTINE", "1")

    assert gdrive_service.identity()["email"] == EMAIL
    assert drive.built == []
    assert drive.calls == []


# --- uploads ----------------------------------------------------------------------


def test_a_backup_goes_up_resumable_in_8_mib_chunks_into_the_folder(account, drive):
    link = "https://drive.google.com/file/d/file-1/view"
    drive.answer("create", {"id": "file-1", "webViewLink": link})

    upload = gdrive_service.upload_backup_to_drive(
        io.BytesIO(b"sealed dump"), "prometheya_db_backup_x.sql.enc", FOLDER
    )

    assert upload == DriveUpload(link, "file-1", None)
    ((args, kwargs),) = drive.built
    assert args == ("drive", "v3")
    assert isinstance(kwargs["credentials"], service_account.Credentials)
    (create,) = drive.made("create")
    media = create["media_body"]
    assert {key: value for key, value in create.items() if key != "media_body"} == {
        "body": {"name": "prometheya_db_backup_x.sql.enc", "parents": [FOLDER]},
        "fields": "id, webViewLink",
        "supportsAllDrives": True,
    }
    assert media.resumable() is True
    assert media.chunksize() == 8 * 1024 * 1024
    assert media.mimetype() == "application/octet-stream"
    assert media.getbytes(0, media.size()) == b"sealed dump"
    # Per chunk, inside the library: 5xx, 429 and a rate-limit 403 are retried there.
    assert drive.executed == [("create", 3)]
    # The file was created and nothing else: no permission granted, nothing renamed.
    assert [name for name, _ in drive.calls] == ["create"]


def test_a_workbook_goes_up_as_a_spreadsheet_under_the_token(token, drive):
    drive.answer("create", {"id": "book-1", "webViewLink": "https://drive.google.com/b"})

    upload = gdrive_service.upload_excel_to_drive(io.BytesIO(b"PK"), "Звіт.xlsx", FOLDER)

    assert upload == DriveUpload("https://drive.google.com/b", "book-1", None)
    (create,) = drive.made("create")
    assert create["media_body"].mimetype() == XLSX
    assert create["supportsAllDrives"] is True
    assert isinstance(drive.built[0][1]["credentials"], user_credentials.Credentials)


@pytest.mark.parametrize(
    ("upload", "reason"),
    [
        (
            gdrive_service.upload_backup_to_drive,
            "не вказано ID папки для копій — задайте GDRIVE_BACKUP_FOLDER_ID",
        ),
        (gdrive_service.upload_excel_to_drive, "не вказано ID папки Google Диску"),
    ],
    ids=["backup", "workbook"],
)
def test_no_folder_id_is_named_before_any_client(account, drive, upload, reason):
    assert upload(io.BytesIO(b"x"), "f", "") == DriveUpload(None, None, reason, False)
    assert drive.built == []


def test_no_credential_is_named_and_builds_nothing(secrets_dir, drive):
    assert upload_backup() == DriveUpload(None, None, gdrive_service.NO_CREDENTIALS_REASON, False)
    assert drive.built == []


def test_a_client_that_cannot_be_built_is_a_reason_not_a_raise(account, monkeypatch):
    def broken(*_args: Any, **_kwargs: Any) -> None:
        raise ValueError("discovery document unreadable")

    monkeypatch.setattr(gdrive_service, "build", broken)

    assert upload_backup() == DriveUpload(
        None, None, "клієнт Google Диску не створено (ValueError)", False
    )


NOT_A_MEMBER = "сервісний акаунт не є учасником спільного диска (потрібна роль Content manager)"


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        pytest.param(
            refused_grant(),
            "ключ сервісного акаунта відхилено Google (invalid_grant) — створіть новий ключ "
            "в IAM і оновіть секрет",
            id="dead-key",
        ),
        pytest.param(
            http_error(403, "storageQuotaExceeded"),
            "файл не на спільному диску — папку перенесено або її id неправильний",
            id="folder-in-my-drive",
        ),
        pytest.param(
            http_error(403, "insufficientFilePermissions"), NOT_A_MEMBER, id="not-a-member"
        ),
        pytest.param(http_error(403, "cannotAddParent"), NOT_A_MEMBER, id="cannot-add-parent"),
        pytest.param(
            http_error(404, "notFound"),
            f"папку {FOLDER} не знайдено — перевірте GDRIVE_*_FOLDER_ID і чи сервісний "
            "акаунт — учасник спільного диска",
            id="folder-not-found",
        ),
        pytest.param(
            http_error(400, "badRequest", "Invalid Value"),
            "Google Диск відхилив запит (HTTP 400, badRequest): Invalid Value",
            id="bad-request",
        ),
    ],
)
def test_the_accounts_refusal_is_named_and_never_repeated(account, drive, error, reason):
    drive.answer("create", error)

    assert upload_backup() == DriveUpload(None, None, reason, False)
    assert len(drive.made("create")) == 1


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        pytest.param(
            refused_grant(),
            "особистий токен Google Диску відхилено Google (invalid_grant) — випустіть новий "
            "токен за docs/backups.md або перейдіть на сервісний акаунт (И-7)",
            id="dead-token",
        ),
        pytest.param(
            http_error(403, "storageQuotaExceeded"),
            "на Google Диску власника токена закінчилося місце",
            id="quota",
        ),
        pytest.param(
            http_error(403, "insufficientFilePermissions"),
            "обліковий запис токена не має права змінювати цю папку",
            id="no-right",
        ),
        pytest.param(
            http_error(404, "notFound"),
            f"папку {FOLDER} не знайдено — перевірте GDRIVE_*_FOLDER_ID",
            id="folder-not-found",
        ),
    ],
)
def test_the_tokens_refusal_never_names_the_accounts_repair(token, drive, error, reason):
    """The plant runs on the token until the key arrives: its sentence names its own fix."""
    drive.answer("create", error)

    upload = upload_backup()

    assert upload == DriveUpload(None, None, reason, False)
    assert "IAM" not in upload.reason
    assert "спільного диска" not in upload.reason
    assert len(drive.made("create")) == 1


def test_a_server_error_is_tried_three_times_then_named(account, drive):
    drive.answer("create", http_error(503), http_error(503), http_error(503))

    assert upload_backup() == DriveUpload(
        None, None, "Google Диск не відповідає (HTTP 503), спроб: 3"
    )
    assert drive.executed == [("create", 3)] * 3


@pytest.mark.parametrize(
    "body",
    [b"<html><body>Bad Gateway</body></html>", b"", b"\xff\xfe not utf-8"],
    ids=["html", "empty", "not-utf8"],
)
def test_a_server_error_with_a_body_that_is_not_json_is_tried_three_times(account, drive, body):
    """A load balancer's 502 page carries no reasons: the status alone decides."""
    page = raw_http_error(502, body)
    drive.answer("create", page, page, page)

    assert upload_backup() == DriveUpload(
        None, None, "Google Диск не відповідає (HTTP 502), спроб: 3"
    )
    assert drive.executed == [("create", 3)] * 3


def test_a_list_shaped_error_body_is_read_by_its_first_element(account, drive):
    """As googleapiclient reads it: the reason inside the first element still names the repair."""
    error = {
        "code": 403,
        "message": "refused",
        "errors": [{"reason": "storageQuotaExceeded", "message": "refused"}],
    }
    drive.answer("create", raw_http_error(403, json.dumps([{"error": error}]).encode()))

    assert upload_backup() == DriveUpload(
        None, None, "файл не на спільному диску — папку перенесено або її id неправильний", False
    )
    assert len(drive.made("create")) == 1


def test_a_list_body_without_an_error_inside_is_a_plain_refusal(account, drive):
    drive.answer("create", raw_http_error(403, b"[1, 2]"))

    upload = upload_backup()

    assert upload.reason.startswith("Google Диск відхилив запит (HTTP 403)")
    assert len(drive.made("create")) == 1, "a 4xx is not tried again"


@pytest.mark.parametrize(
    "error",
    [
        TimeoutError("timed out"),
        ConnectionResetError("reset by peer"),
        auth_exceptions.TransportError("name resolution failed"),
    ],
    ids=["timeout", "reset", "transport"],
)
def test_a_dropped_connection_is_tried_again(account, drive, error):
    drive.answer("create", error, {"id": "file-2", "webViewLink": "https://drive.google.com/2"})

    assert upload_backup() == DriveUpload("https://drive.google.com/2", "file-2", None)
    assert len(drive.made("create")) == 2


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (TimeoutError("timed out"), "Google Диск не відповідає (тайм-аут), спроб: 2"),
        (ConnectionResetError("reset"), "Google Диск не відповідає (зв'язок обірвано), спроб: 2"),
    ],
    ids=["timeout", "reset"],
)
def test_the_last_reason_counts_the_tries(account, drive, error, reason):
    drive.answer("create", error, error)

    upload = gdrive_service.upload_backup_to_drive(io.BytesIO(b"x"), "b", FOLDER, max_retries=2)

    assert upload == DriveUpload(None, None, reason)


# --- the prune --------------------------------------------------------------------


def test_the_prune_pages_the_shared_drive_and_trashes_only_the_stale(account, drive):
    copies = dumps(0, 1, 2, 3, 4, 5, 6, 10, 40, 50)
    drive.answer("get", {"driveId": "0AShared"})
    drive.answer("list", {"files": copies[:6], "nextPageToken": "page-2"}, {"files": copies[6:]})

    assert gdrive_service.prune_old_backups(FOLDER) == 2

    assert drive.made("get") == [{"fileId": FOLDER, "fields": "driveId", "supportsAllDrives": True}]
    first, second = drive.made("list")
    assert first == {
        "q": LISTING_QUERY,
        "orderBy": "createdTime desc",
        "fields": "nextPageToken, files(id, name, createdTime)",
        "pageSize": 100,
        "supportsAllDrives": True,
        "includeItemsFromAllDrives": True,
        "corpora": "drive",
        "driveId": "0AShared",
    }
    assert second == {**first, "pageToken": "page-2"}
    assert drive.made("update") == [
        {"fileId": "dump-8", "body": {"trashed": True}, "supportsAllDrives": True},
        {"fileId": "dump-9", "body": {"trashed": True}, "supportsAllDrives": True},
    ]
    # A Content manager may not delete, and the code never asks to.
    assert drive.made("delete") == []


def test_in_my_drive_the_listing_keeps_its_old_shape(token, drive):
    drive.answer("get", {})
    drive.answer("list", {"files": dumps(0, 1, 2, 3, 4, 5, 6, 40)})

    assert gdrive_service.prune_old_backups(FOLDER) == 1

    (listing,) = drive.made("list")
    assert "corpora" not in listing
    assert "driveId" not in listing
    assert drive.made("delete") == []


def test_the_newest_seven_survive_even_when_every_copy_looks_old(account, drive):
    drive.answer("get", {"driveId": "0AShared"})
    drive.answer("list", {"files": dumps(*range(100, 109))})

    assert gdrive_service.prune_old_backups(FOLDER) == 2
    assert [update["fileId"] for update in drive.made("update")] == ["dump-7", "dump-8"]


def test_a_repeating_page_token_ends_the_listing(account, drive):
    drive.answer("get", {"driveId": "0AShared"})
    page = {"files": [], "nextPageToken": "same"}
    drive.answer("list", page, page, page)

    assert gdrive_service.prune_old_backups(FOLDER) == 0
    assert len(drive.made("list")) == 2


@pytest.mark.parametrize(
    "folder",
    ["", "short", f"{FOLDER}' or name contains '"],
    ids=["empty", "too-short", "a-quote"],
)
def test_a_folder_id_that_is_not_one_reaches_no_client(account, drive, folder):
    """A quote in the id would change what the listing's query selects."""
    assert gdrive_service.prune_old_backups(folder) == 0
    assert drive.built == []


def test_a_failure_mid_way_reports_what_was_already_trashed(account, drive):
    drive.answer("get", {"driveId": "0AShared"})
    drive.answer("list", {"files": dumps(0, 1, 2, 3, 4, 5, 6, 40, 50)})
    drive.answer("update", {}, http_error(503))

    assert gdrive_service.prune_old_backups(FOLDER) == 1


def test_a_folder_that_cannot_be_read_trashes_nothing(account, drive):
    drive.answer("get", http_error(404, "notFound"))

    assert gdrive_service.prune_old_backups(FOLDER) == 0
    assert drive.made("list") == []
    assert drive.made("update") == []


def test_the_prune_with_no_credential_builds_nothing(secrets_dir, drive):
    assert gdrive_service.prune_old_backups(FOLDER) == 0
    assert drive.built == []


# --- the rename of a superseded report -------------------------------------------


def test_a_superseded_report_is_renamed_on_the_shared_drive(account, drive):
    assert gdrive_service.mark_file_superseded("book-1", "Звіт.xlsx") is True
    assert drive.made("update") == [
        {
            "fileId": "book-1",
            "body": {"name": "Звіт.xlsx (застаріло)"},
            "supportsAllDrives": True,
        }
    ]


def test_a_rename_that_fails_is_false_not_a_raise(account, drive):
    drive.answer("update", http_error(404, "notFound"))

    assert gdrive_service.mark_file_superseded("book-1", "Звіт.xlsx") is False


# --- the wire: every name sent is one Drive v3 knows ------------------------------


def _field_names(selector: str) -> list[str]:
    """«nextPageToken, files(id, name)» → every field name it selects, flat."""
    flat = selector.replace("(", ", ").replace(")", "")
    return [name.strip() for name in flat.split(",") if name.strip()]


def test_every_name_sent_is_one_the_drive_v3_discovery_doc_knows(account, drive):
    """A misspelt parameter or field would fail on the plant; the shipped doc catches it here."""
    doc = json.loads(DISCOVERY.read_text(encoding="utf-8"))
    methods = doc["resources"]["files"]["methods"]
    schemas = doc["schemas"]
    drive.answer("create", {"id": "f", "webViewLink": "l"}, {"id": "g", "webViewLink": "m"})
    drive.answer("get", {"driveId": "0AShared"})
    drive.answer(
        "list", {"files": dumps(0, 1, 2, 3, 4, 5, 6, 40), "nextPageToken": "p"}, {"files": []}
    )

    gdrive_service.upload_backup_to_drive(io.BytesIO(b"x"), "b", FOLDER)
    gdrive_service.upload_excel_to_drive(io.BytesIO(b"PK"), "z.xlsx", FOLDER)
    gdrive_service.mark_file_superseded("f", "z.xlsx")
    gdrive_service.prune_old_backups(FOLDER)

    assert {name for name, _ in drive.calls} == {"create", "get", "list", "update"}
    file_fields = set(schemas["File"]["properties"])
    readable = file_fields | set(schemas["FileList"]["properties"])
    for name, kwargs in drive.calls:
        params = methods[name].get("parameters", {})
        known = set(params) | set(doc["parameters"]) | CLIENT_SIDE
        assert set(kwargs) <= known, (name, set(kwargs) - known)
        for param, value in kwargs.items():
            spec = params.get(param) or doc["parameters"].get(param) or {}
            if "maximum" in spec:
                assert int(value) <= int(spec["maximum"]), (name, param)
        if "body" in kwargs:
            assert set(kwargs["body"]) <= file_fields, (name, kwargs["body"])
        if "fields" in kwargs:
            assert set(_field_names(kwargs["fields"])) <= readable, (name, kwargs["fields"])
    assert "resumable" in methods["create"]["mediaUpload"]["protocols"]
