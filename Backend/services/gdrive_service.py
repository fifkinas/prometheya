import io
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import BinaryIO, NamedTuple

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseUpload

from core.logger import logger
from core.quarantine import refuse_in_quarantine


class DriveUpload(NamedTuple):
    """What an upload leaves behind: a link for people, an id for us.

    The id used to be logged and thrown away. Renaming the file a correction
    supersedes needs it, and needs it to come from our own records rather than
    from a search by name -- see mark_file_superseded.
    """

    link: str | None
    file_id: str | None


# Nothing was uploaded, or the upload failed for good.
NO_UPLOAD = DriveUpload(None, None)

# Filename prefix for the nightly dumps. Pruning of old copies keys off this and
# nothing else -- so that nothing else in the folder is ever touched by accident.
BACKUP_NAME_PREFIX = "prometheya_db_backup_"

SCOPES = ["https://www.googleapis.com/auth/drive"]

# The token lives ONLY in the mounted secrets folder. The old fallback to
# Backend/token.json is gone: that path sat inside the Docker build context,
# so a .dockerignore slip would bake a never-expiring Drive refresh token
# into an image layer — which is exactly how it once shipped.
_ROOT_DIR = Path(__file__).resolve().parent.parent
SECRETS_DIR = _ROOT_DIR / "secrets"
TOKEN_FILE = SECRETS_DIR / "token.json"


def upload_excel_to_drive(
    file_buffer: io.BytesIO, file_name: str, folder_id: str, max_retries: int = 3
) -> DriveUpload:
    """Uploads a file straight from memory into a specific Google Drive folder (with retries)

    Refused under `QUARANTINE=1` («И-2a»), as is every other call in this
    module: the standby holds the plant's token, and the plant's folder is
    where a stale report would land beside the real one.
    """
    refuse_in_quarantine(f"Drive: завантаження «{file_name}»")
    if not folder_id:
        logger.error("[GDRIVE] Не вказано ID папки!")
        return NO_UPLOAD

    if not TOKEN_FILE.exists():
        logger.error(f"[GDRIVE] Файл {TOKEN_FILE} не знайдено!")
        return NO_UPLOAD

    creds = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)
    service = build("drive", "v3", credentials=creds)

    file_metadata = {"name": file_name, "parents": [folder_id]}

    # 🔥 ADDED: retry logic
    for attempt in range(max_retries):
        try:
            file_buffer.seek(0)  # MANDATORY! Rewind the buffer cursor before every attempt

            media = MediaIoBaseUpload(
                file_buffer,
                mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                resumable=True,
            )

            file = (
                service.files()
                .create(
                    body=file_metadata,
                    media_body=media,
                    fields="id, webViewLink",
                    supportsAllDrives=True,
                )
                .execute()
            )

            link: str | None = file.get("webViewLink")
            file_id: str | None = file.get("id")
            logger.info(f"[GDRIVE] Файл {file_name} успішно завантажено. ID: {file_id}")

            # Public access ('anyone') has been removed: the reports carry attendance by name,
            # sick leave and output. Access is governed by the folder's permissions.

            return DriveUpload(link, file_id)

        except Exception as e:
            logger.error(
                f"[GDRIVE ERROR] Спроба {attempt + 1}/{max_retries} завантаження на диск провалилася: {e}"
            )
            if attempt == max_retries - 1:
                return NO_UPLOAD
            time.sleep(3)
    return NO_UPLOAD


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

    if not TOKEN_FILE.exists():
        logger.error(f"[GDRIVE] Файл {TOKEN_FILE} не знайдено!")
        return False

    if file_name.endswith(SUPERSEDED_SUFFIX):
        return True

    try:
        creds = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)
        service = build("drive", "v3", credentials=creds)
        service.files().update(
            fileId=file_id,
            body={"name": f"{file_name}{SUPERSEDED_SUFFIX}"},
            supportsAllDrives=True,
        ).execute()
        logger.info(f"[GDRIVE] Файл {file_name} позначено застарілим.")
        return True
    except Exception as e:
        logger.error(f"[GDRIVE] Не вдалося позначити {file_name} застарілим: {e}")
        return False


def prune_old_backups(folder_id: str, keep_days: int = 30, keep_minimum: int = 7) -> int:
    """
    Prunes stale dumps from the backup folder.

    Until now old copies were never deleted: the folder grew every day and would
    sooner or later have hit the Google Drive quota -- after which new backups
    would simply have stopped uploading.

    Two safety catches, because this is a deletion on a live Drive:
      * only files carrying BACKUP_NAME_PREFIX are touched, and only in the given folder;
      * the newest keep_minimum copies always survive, whatever their age.
        If the server's clock drifts and every file suddenly looks "old", we still
        do not end up with no backups at all.

    Returns the number of files deleted.

    The quarantine refusal stands before the `try` on purpose: inside it, the
    broad `except` below would turn the refusal into «0 deleted».
    """
    refuse_in_quarantine("Drive: перелік і видалення старих бекапів")
    if not folder_id or not TOKEN_FILE.exists():
        return 0

    try:
        creds = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)
        service = build("drive", "v3", credentials=creds)

        response = (
            service.files()
            .list(
                q=(
                    f"'{folder_id}' in parents "
                    f"and name contains '{BACKUP_NAME_PREFIX}' "
                    f"and trashed = false"
                ),
                orderBy="createdTime desc",
                fields="files(id, name, createdTime)",
                pageSize=1000,
                supportsAllDrives=True,
                includeItemsFromAllDrives=True,
            )
            .execute()
        )

        files = response.get("files", [])
        cutoff = datetime.now(UTC) - timedelta(days=keep_days)

        # The list is already sorted newest first -- skip the youngest keep_minimum.
        removed = 0
        for entry in files[keep_minimum:]:
            created = entry.get("createdTime")
            if not created:
                continue
            created_at = datetime.fromisoformat(created.replace("Z", "+00:00"))
            if created_at >= cutoff:
                continue

            service.files().delete(fileId=entry["id"], supportsAllDrives=True).execute()
            logger.info("[GDRIVE] Видалено застарілий бекап %s (від %s)", entry["name"], created)
            removed += 1

        return removed

    except Exception as e:
        # A failed prune must not fail the backup itself -- the copy is already uploaded.
        logger.error("[GDRIVE] Не вдалося прибрати старі бекапи: %s", e)
        return 0


def upload_backup_to_drive(
    file_buffer: BinaryIO, file_name: str, folder_id: str, max_retries: int = 3
) -> str | None:
    """Uploads a database dump to Google Drive (with retries)"""
    refuse_in_quarantine(f"Drive: завантаження бекапу «{file_name}»")
    if not folder_id:
        logger.error("[GDRIVE] Не вказано ID папки для бекапу!")
        return None

    if not TOKEN_FILE.exists():
        logger.error(f"[GDRIVE] Файл {TOKEN_FILE} не знайдено!")
        return None

    creds = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)
    service = build("drive", "v3", credentials=creds)

    file_metadata = {"name": file_name, "parents": [folder_id]}

    # 🔥 ADDED: retry logic
    for attempt in range(max_retries):
        try:
            file_buffer.seek(0)  # MANDATORY!

            media = MediaIoBaseUpload(
                file_buffer, mimetype="application/octet-stream", resumable=True
            )

            file = (
                service.files()
                .create(
                    body=file_metadata,
                    media_body=media,
                    fields="id, webViewLink",
                    supportsAllDrives=True,
                )
                .execute()
            )

            link: str | None = file.get("webViewLink")
            logger.info(
                f"[GDRIVE] Бекап {file_name} успішно завантажено (доступ лише власнику теки)."
            )

            # We do NOT grant 'anyone' access. This is a full database dump: names, phone
            # numbers, emails, PIN hashes, tg_chat_id and every worker's hourly rate.
            # Every nightly backup used to become public to anyone holding the link.
            # Access is granted through the Google Drive folder's own permissions.

            return link

        except Exception as e:
            logger.error(
                f"[GDRIVE BACKUP ERROR] Спроба {attempt + 1}/{max_retries} завантаження бекапу провалилася: {e}"
            )
            if attempt == max_retries - 1:
                return None
            time.sleep(3)
    return None
