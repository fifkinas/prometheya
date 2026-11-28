"""Google Drive: the two uploads, the one rename, the prune -- and the one
credential they all go through.

Since «И-7a» (23.10.2026) the credential is a service account that is a member
of one shared drive (`docs/backups.md`, «The Drive credential»): a key with no
person behind it, rotated in IAM, reaching nothing but that drive. The owner's
personal OAuth token (`token.json`) still works while the account's key has not
arrived, and is removed by «И-7b». Two rules hold the pair together:

* **One chooser** (`_credentials`). The account's file wins when it is there;
  else the token; else nothing. There is no runtime fallback from a failing
  account to the token -- two live paths hide a dead one, and the rollback is
  «delete the secret, deploy».
* **Every failure is named** (`_failure`). A dead key, a folder outside the
  shared drive, an account that is not a member, a wrong folder id: each comes
  back as one Ukrainian sentence with its repair, which the backup job puts in
  Telegram and on the «Система» card instead of the old generic sentence.
"""

import io
import json
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, BinaryIO, Literal, NamedTuple

from google.auth import exceptions as auth_exceptions
from google.oauth2 import service_account
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaIoBaseUpload

from core.logger import logger
from core.quarantine import refuse_in_quarantine
from core.timeutils import now_kyiv


class DriveUpload(NamedTuple):
    """What an upload leaves behind: a link for people, an id for us, and why not.

    The id used to be logged and thrown away. Renaming the file a correction
    supersedes needs it, and needs it to come from our own records rather than
    from a search by name -- see mark_file_superseded.

    `reason` is set when nothing was uploaded: the sentence the backup job
    raises with and the export's «Помилка Google Drive!» carries («И-7a»).

    `retryable` says whether the cause can heal by itself («И-13», P-170 D5):
    a timeout, a dropped link or a 5xx can; a refused key, a full Drive or a
    folder nobody can see cannot. The backup job keeps its sealed copy either
    way and alarms at once only for the second kind.
    """

    link: str | None
    file_id: str | None
    reason: str | None = None
    retryable: bool = True


# Nothing was uploaded, or the upload failed for good.
NO_UPLOAD = DriveUpload(None, None)

# Filename prefix for the nightly dumps. Pruning of old copies keys off this and
# nothing else -- so that nothing else in the folder is ever touched by accident.
BACKUP_NAME_PREFIX = "prometheya_db_backup_"

# The full `drive` scope on purpose («И-7», decision 1). The service account
# owns nothing, so `drive` reaches exactly the shared drive it is a member of:
# the boundary is the membership. `drive.file` is undocumented for a folder the
# account did not create, and it would blind the prune to every copy uploaded
# before the switch.
SCOPES = ["https://www.googleapis.com/auth/drive"]

# The keys live ONLY in the mounted secrets folder. The old fallback to
# Backend/token.json is gone: that path sat inside the Docker build context,
# so a .dockerignore slip would bake a never-expiring Drive refresh token
# into an image layer — which is exactly how it once shipped.
_ROOT_DIR = Path(__file__).resolve().parent.parent
SECRETS_DIR = _ROOT_DIR / "secrets"
# Written by deploy.yml from GDRIVE_SERVICE_ACCOUNT_JSON («И-7a»).
SA_FILE = SECRETS_DIR / "service-account.json"
# Written by deploy.yml from GDRIVE_TOKEN_JSON; the legacy path until «И-7b».
TOKEN_FILE = SECRETS_DIR / "token.json"

DriveKind = Literal["service_account", "oauth_token", "none"]

# The resumable upload goes in chunks of 8 MiB, a multiple of the 256 KB Google
# requires. The library's default is 100 MiB -- one request for the whole dump,
# which a dropped connection near the end throws away entirely.
CHUNK_SIZE = 8 * 1024 * 1024
# Per request and per chunk: `execute(num_retries=…)` on a resumable request
# drives `next_chunk(num_retries=…)`, which retries 5xx, 429 and a rate-limit
# 403 with exponential backoff inside the library (googleapiclient/http.py).
CHUNK_RETRIES = 3
# Between our own tries of a whole upload, after a 5xx or a dropped connection.
RETRY_PAUSE_SECONDS = 3

# A Drive id is letters, digits, «-» and «_». Checked before the id is put into
# the prune's query string, where a quote would change what the query selects.
FOLDER_ID = re.compile(r"[A-Za-z0-9_-]{10,}")

NO_CREDENTIALS_REASON = (
    "облікових даних Google Диску немає: у Backend/secrets/ немає ні "
    "service-account.json, ні token.json"
)

# The machine reasons Google puts in a 403 body that name a fault of ours.
_NOT_ON_A_SHARED_DRIVE = "storageQuotaExceeded"
_NOT_A_MEMBER = frozenset({"insufficientFilePermissions", "cannotAddParent"})
_GRANT_CODE = re.compile(r"[a-z_]{3,40}")


def _kind() -> DriveKind:
    """Which credential the chooser takes: the account's file wins over the token."""
    if SA_FILE.exists():
        return "service_account"
    if TOKEN_FILE.exists():
        return "oauth_token"
    return "none"


def _credentials() -> tuple[Any | None, DriveKind, str | None]:
    """The one credential chooser: (credentials, kind, reason when there are none).

    A file that is there but does not load -- not JSON, a field missing, a key
    that is not a key -- ends exactly like a missing one: no credentials and a
    sentence, never a raw exception out of an upload. The account's broken file
    does NOT fall back to the token: the card would then name the service
    account while the uploads went out under a person's name.
    """
    kind = _kind()
    if kind == "none":
        logger.error("[GDRIVE] No credentials: neither %s nor %s exists", SA_FILE, TOKEN_FILE)
        return None, kind, NO_CREDENTIALS_REASON
    path = SA_FILE if kind == "service_account" else TOKEN_FILE
    try:
        if kind == "service_account":
            creds = service_account.Credentials.from_service_account_file(str(path), scopes=SCOPES)
        else:
            creds = Credentials.from_authorized_user_file(str(path), SCOPES)
    except Exception as exc:
        # The type only: a loader's message may quote what it failed to parse.
        logger.error("[GDRIVE] %s does not load: %s", path, type(exc).__name__)
        return (
            None,
            kind,
            f"файл {path.name} не читається ({type(exc).__name__}) — вставте секрет заново "
            "і запустіть деплой",
        )
    return creds, kind, None


def _service() -> tuple[Any | None, DriveKind, str | None]:
    """A Drive client, or why there is none -- built inside the try, never raising."""
    creds, kind, reason = _credentials()
    if creds is None:
        return None, kind, reason
    try:
        return build("drive", "v3", credentials=creds), kind, None
    except Exception as exc:
        logger.error("[GDRIVE] The Drive client was not built: %s", exc)
        return None, kind, f"клієнт Google Диску не створено ({type(exc).__name__})"


def identity() -> dict[str, str | None]:
    """Which Drive identity the system uses, for the «Резервна копія» card.

    Reads the file and nothing else -- no network, so the card's 5-second poll
    costs Google nothing. `key_id` is the first eight characters of the key's
    id, enough to match it against IAM's list of keys and useless to anyone
    else. The token carries no address of its own, so it is named by kind only.

    Not refused under `QUARANTINE=1`, unlike every other public function here:
    it reaches nothing, and the standby's card should say what it holds.
    """
    kind = _kind()
    if kind != "service_account":
        return {"kind": kind, "email": None, "key_id": None}
    try:
        info = json.loads(SA_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        info = None
    if not isinstance(info, dict):
        return {"kind": kind, "email": None, "key_id": None}
    email = info.get("client_email")
    key_id = info.get("private_key_id")
    try:
        # The chooser's own loader on what was just read: a file that parses
        # but would not sign (a private_key missing or cut short) must read as
        # unreadable here exactly as every upload refuses it. Parsing a key
        # reaches nothing -- no token is asked for.
        service_account.Credentials.from_service_account_info(info, scopes=SCOPES)
    except Exception:
        return {"kind": kind, "email": None, "key_id": None}
    return {
        "kind": kind,
        "email": email if isinstance(email, str) and email else None,
        "key_id": key_id[:8] if isinstance(key_id, str) and key_id else None,
    }


class _Failure(NamedTuple):
    reason: str
    retry: bool


def _http_reasons(exc: HttpError) -> set[str]:
    """The machine reasons («storageQuotaExceeded», …) in an error body."""
    try:
        data = json.loads(exc.content.decode("utf-8"))
    except (AttributeError, UnicodeDecodeError, ValueError):
        return set()
    if isinstance(data, list) and data:
        # googleapiclient's HttpError reads a list-shaped body by its first
        # element; the reasons are looked for in the same place.
        data = data[0]
    error = data.get("error") if isinstance(data, dict) else None
    if not isinstance(error, dict):
        return set()
    found: set[str] = set()
    for key in ("errors", "details"):
        items = error.get(key)
        if isinstance(items, list):
            found |= {
                item["reason"]
                for item in items
                if isinstance(item, dict) and isinstance(item.get("reason"), str)
            }
    return found


def _grant_code(exc: auth_exceptions.RefreshError) -> str | None:
    """«invalid_grant» out of a refusal from Google's token endpoint, if it says one."""
    for arg in exc.args:
        code = arg.get("error") if isinstance(arg, dict) else None
        if isinstance(code, str) and _GRANT_CODE.fullmatch(code):
            return code
    first = exc.args[0] if exc.args else None
    if isinstance(first, str):
        head = first.split(":", 1)[0].strip()
        if _GRANT_CODE.fullmatch(head):
            return head
    return None


def _failure(
    exc: Exception,
    kind: DriveKind,
    *,
    tries: int,
    folder_id: str | None = None,
    file_id: str | None = None,
) -> _Failure:
    """What went wrong, in one Ukrainian sentence with its repair, and whether to try again.

    A refused credential and a 4xx do not get better by repeating them; a 5xx
    and a dropped connection might. The sentences for the service account are
    the design's («И-7», decision 4); the token has its own where the
    account's would name the wrong repair.
    """
    account = kind == "service_account"
    if isinstance(exc, auth_exceptions.RefreshError):
        code = _grant_code(exc)
        mark = f" ({code})" if code else ""
        if account:
            return _Failure(
                f"ключ сервісного акаунта відхилено Google{mark} — створіть новий ключ "
                "в IAM і оновіть секрет",
                False,
            )
        return _Failure(
            f"особистий токен Google Диску відхилено Google{mark} — випустіть новий токен "
            "за docs/backups.md або перейдіть на сервісний акаунт (И-7)",
            False,
        )
    if isinstance(exc, HttpError):
        status = exc.status_code
        reasons = _http_reasons(exc)
        if status == 403 and _NOT_ON_A_SHARED_DRIVE in reasons:
            if account:
                return _Failure(
                    "файл не на спільному диску — папку перенесено або її id неправильний",
                    False,
                )
            return _Failure("на Google Диску власника токена закінчилося місце", False)
        if status == 403 and reasons & _NOT_A_MEMBER:
            if account:
                return _Failure(
                    "сервісний акаунт не є учасником спільного диска "
                    "(потрібна роль Content manager)",
                    False,
                )
            return _Failure("обліковий запис токена не має права змінювати цю папку", False)
        if status == 404:
            if file_id:
                return _Failure(f"файл {file_id} на Google Диску не знайдено", False)
            # Drive answers 404, not 403, for a folder the caller cannot see --
            # so for the account a missing membership looks exactly like this.
            member = " і чи сервісний акаунт — учасник спільного диска" if account else ""
            return _Failure(
                f"папку {folder_id} не знайдено — перевірте GDRIVE_*_FOLDER_ID{member}", False
            )
        if status >= 500:
            return _Failure(f"Google Диск не відповідає (HTTP {status}), спроб: {tries}", True)
        named = f", {', '.join(sorted(reasons))}" if reasons else ""
        return _Failure(
            f"Google Диск відхилив запит (HTTP {status}{named}): {exc.reason[:160]}", False
        )
    if isinstance(exc, (TimeoutError, auth_exceptions.TimeoutError)):
        return _Failure(f"Google Диск не відповідає (тайм-аут), спроб: {tries}", True)
    if isinstance(exc, (ConnectionError, OSError, auth_exceptions.TransportError)):
        return _Failure(f"Google Диск не відповідає (зв'язок обірвано), спроб: {tries}", True)
    # Anything else was retried before «И-7a» too; a DNS failure inside httplib2
    # lands here, and so would a library change nobody has met yet.
    return _Failure(
        f"помилка Google Диску ({type(exc).__name__}: {str(exc)[:160]}), спроб: {tries}", True
    )


def _upload(
    file_buffer: BinaryIO, file_name: str, folder_id: str, mimetype: str, max_retries: int
) -> DriveUpload:
    """One file into one folder: the client inside the try, typed retries, a reason on failure."""
    service, kind, reason = _service()
    if service is None:
        # No credential, or one that does not parse: repeating changes nothing.
        return DriveUpload(None, None, reason, False)

    body = {"name": file_name, "parents": [folder_id]}
    failure = _Failure("завантаження не почалося", False)
    for attempt in range(1, max_retries + 1):
        try:
            file_buffer.seek(0)  # every try starts from the first byte
            media = MediaIoBaseUpload(
                file_buffer, mimetype=mimetype, chunksize=CHUNK_SIZE, resumable=True
            )
            created = (
                service.files()
                .create(
                    body=body,
                    media_body=media,
                    fields="id, webViewLink",
                    supportsAllDrives=True,
                )
                .execute(num_retries=CHUNK_RETRIES)
            )
            # Public access ('anyone') is never granted: the reports carry
            # attendance by name, sick leave and output, the dumps the whole
            # personnel file. Access is the folder's (the shared drive's) own.
            logger.info("[GDRIVE] Uploaded %s (id %s)", file_name, created.get("id"))
            return DriveUpload(created.get("webViewLink"), created.get("id"))
        except Exception as exc:
            failure = _failure(exc, kind, tries=attempt, folder_id=folder_id)
            logger.error(
                "[GDRIVE] Upload of %s failed, try %d/%d (%s): «%s»",
                file_name,
                attempt,
                max_retries,
                type(exc).__name__,
                failure.reason,
            )
            if not failure.retry:
                break
            if attempt < max_retries:
                time.sleep(RETRY_PAUSE_SECONDS)
    return DriveUpload(None, None, failure.reason, failure.retry)


def upload_excel_to_drive(
    file_buffer: io.BytesIO, file_name: str, folder_id: str, max_retries: int = 3
) -> DriveUpload:
    """Uploads a workbook straight from memory into a Google Drive folder.

    Refused under `QUARANTINE=1` («И-2a»), as is every other call in this
    module: the standby holds the plant's keys, and the plant's folder is
    where a stale report would land beside the real one.
    """
    refuse_in_quarantine(f"Drive: завантаження «{file_name}»")
    if not folder_id:
        logger.error("[GDRIVE] No folder id for %s", file_name)
        return DriveUpload(None, None, "не вказано ID папки Google Диску", False)
    return _upload(
        file_buffer,
        file_name,
        folder_id,
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        max_retries,
    )


def upload_backup_to_drive(
    file_buffer: BinaryIO, file_name: str, folder_id: str, max_retries: int = 3
) -> DriveUpload:
    """Uploads a sealed database dump to Google Drive.

    The dump is the full personnel file -- names, phones, emails, PIN hashes,
    tg_chat_id and every worker's hourly rate -- so it is never shared beyond
    the folder's own members, and it is encrypted before it gets here.
    """
    refuse_in_quarantine(f"Drive: завантаження бекапу «{file_name}»")
    if not folder_id:
        logger.error("[GDRIVE] No backup folder id for %s", file_name)
        return DriveUpload(
            None, None, "не вказано ID папки для копій — задайте GDRIVE_BACKUP_FOLDER_ID", False
        )
    return _upload(file_buffer, file_name, folder_id, "application/octet-stream", max_retries)


# Appended to a report a later correction has replaced. Ukrainian: it is read
# by whoever opens the Drive folder.
SUPERSEDED_SUFFIX = " (застаріло)"


def mark_file_superseded(file_id: str, file_name: str) -> bool:
    """Rename an already-uploaded report so the folder shows it is not current.

    Called when a correction has just put a newer file next to it. Renaming,
    not deleting (owner decision): the original figures were on somebody's desk
    and in somebody's payroll, and a document that quietly disappears is worse
    than a document marked stale.

    Takes the id from our own `day_exports` row and never searches the folder
    by name. That is the whole safety story: this is the only call in the
    system that modifies a file it did not create, and it physically cannot
    reach a file we did not record.

    Returns whether the rename happened. A failure is not an error worth
    stopping for -- the new file is already uploaded, which is the part that
    matters.
    """
    refuse_in_quarantine(f"Drive: позначення «{file_name}» застарілим")
    if not file_id:
        return False
    if file_name.endswith(SUPERSEDED_SUFFIX):
        return True

    service, kind, reason = _service()
    if service is None:
        logger.error("[GDRIVE] %s not marked superseded: «%s»", file_name, reason)
        return False
    try:
        service.files().update(
            fileId=file_id,
            body={"name": f"{file_name}{SUPERSEDED_SUFFIX}"},
            supportsAllDrives=True,
        ).execute()
        logger.info("[GDRIVE] %s marked superseded", file_name)
        return True
    except Exception as exc:
        failure = _failure(exc, kind, tries=1, file_id=file_id)
        logger.error("[GDRIVE] %s not marked superseded: «%s»", file_name, failure.reason)
        return False


def _backup_files(
    service: Any, folder_id: str, prefix: str = BACKUP_NAME_PREFIX
) -> list[dict[str, Any]]:
    """Every live copy named PREFIX... in the folder, newest first, across every page.

    In a shared drive the listing names the drive (`corpora="drive"` and its
    id, read once from the folder itself); in My Drive -- the token's -- it
    keeps the shape it always had.
    """
    folder = (
        service.files().get(fileId=folder_id, fields="driveId", supportsAllDrives=True).execute()
    )
    drive_id = folder.get("driveId")
    where: dict[str, str] = {"corpora": "drive", "driveId": drive_id} if drive_id else {}

    files: list[dict[str, Any]] = []
    page_token: str | None = None
    while True:
        params: dict[str, Any] = {
            "q": (f"'{folder_id}' in parents and name contains '{prefix}' and trashed = false"),
            "orderBy": "createdTime desc",
            "fields": "nextPageToken, files(id, name, createdTime)",
            # Google caps a page at 100 whatever is asked (the discovery doc's
            # own words), which is why the listing follows nextPageToken.
            "pageSize": 100,
            "supportsAllDrives": True,
            "includeItemsFromAllDrives": True,
            **where,
        }
        if page_token:
            params["pageToken"] = page_token
        response = service.files().list(**params).execute()
        files.extend(response.get("files", []))
        next_token = response.get("nextPageToken")
        # A token that repeats would list the same page for ever.
        if not next_token or next_token == page_token:
            return files
        page_token = next_token


def prune_old_backups(
    folder_id: str,
    keep_days: int = 30,
    keep_minimum: int = 7,
    *,
    prefix: str = BACKUP_NAME_PREFIX,
) -> int:
    """
    Moves stale dumps in the backup folder to the trash.

    Until it existed old copies were never removed: the folder grew every day
    and would sooner or later have hit the Google Drive quota -- after which new
    backups would simply have stopped uploading.

    The trash and not `files().delete` («И-7a»): the service account is a
    Content manager of the shared drive, which may trash and may not delete,
    so that a leaked key cannot erase the copies either. Google empties the
    trash after 30 days, so a copy outlives its `keep_days` by 30 more.

    Two safety catches, because this changes a live Drive:
      * only files carrying PREFIX are touched, and only in the given folder. The
        dumps' BACKUP_NAME_PREFIX by default; the vault's copies («И-5a») are pruned
        by their own prefix in a pass of their own, so each kind keeps its own floor;
      * the newest keep_minimum copies always survive, whatever their age.
        If the server's clock drifts and every file suddenly looks "old", we still
        do not end up with no backups at all.

    Returns the number of files moved to the trash -- including the ones moved
    before a failure stopped the pass, so the report never says 0 for a pass
    that did trash something.

    The quarantine refusal stands before the `try` on purpose: inside it, the
    broad `except` below would turn the refusal into «0 removed».
    """
    refuse_in_quarantine("Drive: перелік і перенесення в кошик старих бекапів")
    if not folder_id:
        return 0
    if not FOLDER_ID.fullmatch(folder_id):
        logger.error("[GDRIVE] Prune skipped: %r is not a Drive folder id", folder_id)
        return 0

    service, kind, reason = _service()
    if service is None:
        logger.error("[GDRIVE] Prune skipped: «%s»", reason)
        return 0

    removed = 0
    try:
        files = _backup_files(service, folder_id, prefix)
        # Aware on both sides: Drive's createdTime carries its «Z».
        cutoff = now_kyiv() - timedelta(days=keep_days)

        # The list is sorted newest first -- skip the youngest keep_minimum.
        for entry in files[keep_minimum:]:
            created = entry.get("createdTime")
            if not created:
                continue
            created_at = datetime.fromisoformat(created.replace("Z", "+00:00"))
            if created_at >= cutoff:
                continue

            service.files().update(
                fileId=entry["id"], body={"trashed": True}, supportsAllDrives=True
            ).execute()
            logger.info(
                "[GDRIVE] Stale backup %s (from %s) moved to the trash", entry["name"], created
            )
            removed += 1

        return removed

    except Exception as exc:
        # A failed prune must not fail the backup itself -- the copy is already uploaded.
        failure = _failure(exc, kind, tries=1, folder_id=folder_id)
        logger.error(
            "[GDRIVE] Pruning old backups failed after %d moved: «%s»", removed, failure.reason
        )
        return removed
