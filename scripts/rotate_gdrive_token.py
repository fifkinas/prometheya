"""Mint a fresh Google Drive token.json, and prove it works before it ships.

The nightly backup and the daily reports reach Drive with a single credential:
`Backend/secrets/token.json`, an OAuth *user* token whose refresh_token does not
expire. Rotating it is therefore a real operation with a real blast radius — if
the new token is wrong, nothing complains until 04:00, when the dump silently
fails to upload. So this script does not just mint: it calls Drive with the new
credential and lists the backup folder, and refuses to declare success on a
token it has not used.

Run it on a workstation, not on the factory server: the consent flow opens a
browser, and the server has none.

    cd Backend
    venv/Scripts/python ../scripts/rotate_gdrive_token.py \
        --client-secrets path/to/credentials.json \
        --out path/to/new-token.json \
        --folder-id <GDRIVE_BACKUP_FOLDER_ID>

The scope is imported from `services.gdrive_service`, never copied: two lists of
scopes would eventually disagree, and the symptom of that is a token that mints
cleanly and then cannot see the folder it was made for.

The full runbook — what to revoke first, which GitHub secrets to update, how to
confirm the plant picked it up — is «Rotating the Google Drive credentials» in
docs/backups.md. This script is step 3 of it.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "Backend"))

from google_auth_oauthlib.flow import InstalledAppFlow  # noqa: E402
from googleapiclient.discovery import build  # noqa: E402

from services.gdrive_service import BACKUP_NAME_PREFIX, SCOPES  # noqa: E402


def mint(client_secrets: Path, out: Path) -> None:
    """Run the consent flow and write the authorized-user JSON to `out`."""
    flow = InstalledAppFlow.from_client_secrets_file(str(client_secrets), SCOPES)
    # port=0 lets the OS pick a free loopback port. The redirect URI that the
    # OAuth client must allow is http://localhost — Google matches the host and
    # ignores the port for loopback clients, which is why this is not pinned.
    creds = flow.run_local_server(port=0)

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(creds.to_json(), encoding="utf-8")
    try:
        out.chmod(0o600)
    except OSError:
        # Windows ACLs do not map onto POSIX mode bits; the file lands in the
        # user's own profile either way. Not worth failing the rotation over.
        pass


def prove(token_file: Path, folder_id: str) -> int:
    """Use the new token for real. Returns the number of dumps it can see."""
    from google.oauth2.credentials import Credentials

    creds = Credentials.from_authorized_user_file(str(token_file), SCOPES)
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
            pageSize=10,
            supportsAllDrives=True,
            includeItemsFromAllDrives=True,
        )
        .execute()
    )
    files = response.get("files", [])
    for entry in files[:3]:
        print(f"   {entry['name']}  ({entry['createdTime']})")
    return len(files)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--client-secrets",
        type=Path,
        required=True,
        help="credentials.json завантажений з Google Cloud Console",
    )
    parser.add_argument(
        "--out",
        type=Path,
        required=True,
        help="куди записати новий token.json (НЕ в дерево репозиторію)",
    )
    parser.add_argument(
        "--folder-id",
        required=True,
        help="GDRIVE_BACKUP_FOLDER_ID — папка, у якій лежать нічні дампи",
    )
    args = parser.parse_args()

    if not args.client_secrets.exists():
        print(f"Не знайдено {args.client_secrets}")
        return 1

    # A token written inside the repository is a token one `git add .` away from
    # the history — which is the exact accident this rotation exists to repair.
    try:
        args.out.resolve().relative_to(ROOT)
    except ValueError:
        pass
    else:
        print(f"Відмовляюся писати токен усередину репозиторію: {args.out}")
        print("Вкажіть шлях поза деревом проєкту, наприклад у теці профілю.")
        return 1

    print("Відкриваю браузер для згоди Google...")
    mint(args.client_secrets, args.out)
    print(f"Токен записано: {args.out}")

    print("Перевіряю токен на справжньому запиті до Диска...")
    try:
        seen = prove(args.out, args.folder_id)
    except Exception as exc:
        print(f"Токен НЕ працює: {exc}")
        print("Нічого не міняйте в GitHub Secrets — старий токен поки що живий.")
        return 1

    if seen == 0:
        print("Токен працює, але в папці не видно жодного дампа.")
        print("Перевірте --folder-id і те, що акаунт має доступ саме до цієї теки.")
        return 1

    print(f"Токен бачить дампів у папці: {seen}")
    print("Тепер: вміст цього файлу — у GitHub Secret GDRIVE_TOKEN_JSON, далі деплой.")
    payload = json.loads(args.out.read_text(encoding="utf-8"))
    missing = [k for k in ("refresh_token", "client_id", "token_uri") if not payload.get(k)]
    if missing:
        print(f"УВАГА: у токені бракує полів: {', '.join(missing)}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
