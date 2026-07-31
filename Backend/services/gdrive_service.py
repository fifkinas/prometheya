import os
import io
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseUpload
from core.logger import logger

SCOPES = ['https://www.googleapis.com/auth/drive']

# 🔥 БЕЗПЕКА: Шукаємо токени в папці secrets (для Docker), або в корені (для локалки)
SECRETS_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "secrets"))
ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

if os.path.exists(os.path.join(SECRETS_DIR, "token.json")):
    TOKEN_FILE = os.path.join(SECRETS_DIR, "token.json")
else:
    TOKEN_FILE = os.path.join(ROOT_DIR, "token.json")

def upload_excel_to_drive(file_buffer: io.BytesIO, file_name: str, folder_id: str):
    """Завантажує файл у конкретну папку на Google Drive прямісінько з пам'яті"""
    if not folder_id:
        logger.error("[GDRIVE] Не вказано ID папки!")
        return None

    if not os.path.exists(TOKEN_FILE):
        logger.error(f"[GDRIVE] Файл {TOKEN_FILE} не знайдено!")
        return None

    try:
        creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)
        service = build('drive', 'v3', credentials=creds)

        file_metadata = {
            'name': file_name,
            'parents': [folder_id]
        }

        media = MediaIoBaseUpload(
            file_buffer,
            mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            resumable=True
        )

        file = service.files().create(
            body=file_metadata,
            media_body=media,
            fields='id, webViewLink',
            supportsAllDrives=True
        ).execute()

        link = file.get('webViewLink')
        logger.info(f"[GDRIVE] Файл {file_name} успішно завантажено. ID: {file.get('id')}")

        # Робимо файл доступним для читання за посиланням
        try:
            service.permissions().create(
                fileId=file.get('id'),
                body={'type': 'anyone', 'role': 'reader'},
                supportsAllDrives=True
            ).execute()
        except Exception as perm_err:
            logger.warning(f"[GDRIVE] Не вдалося відкрити доступ за посиланням: {perm_err}")

        return link

    except Exception as e:
        logger.error(f"[GDRIVE ERROR] Помилка завантаження на диск: {e}")
        return None

def upload_backup_to_drive(file_buffer: io.BytesIO, file_name: str, folder_id: str):
    """Завантажує дамп бази даних (або будь-який бінарник) на Google Drive"""
    if not folder_id:
        logger.error("[GDRIVE] Не вказано ID папки для бекапу!")
        return None

    if not os.path.exists(TOKEN_FILE):
        logger.error(f"[GDRIVE] Файл {TOKEN_FILE} не знайдено!")
        return None

    try:
        creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)
        service = build('drive', 'v3', credentials=creds)

        file_metadata = {
            'name': file_name,
            'parents': [folder_id]
        }

        # Використовуємо універсальний mimetype для бекапів (.sql)
        media = MediaIoBaseUpload(
            file_buffer,
            mimetype='application/octet-stream',
            resumable=True
        )

        file = service.files().create(
            body=file_metadata,
            media_body=media,
            fields='id, webViewLink',
            supportsAllDrives=True
        ).execute()

        link = file.get('webViewLink')
        logger.info(f"[GDRIVE] Бекап {file_name} успішно завантажено.")

        # Відкриваємо доступ для читання
        try:
            service.permissions().create(
                fileId=file.get('id'),
                body={'type': 'anyone', 'role': 'reader'},
                supportsAllDrives=True
            ).execute()
        except Exception as perm_err:
            logger.warning(f"[GDRIVE] Не вдалося відкрити доступ до бекапу: {perm_err}")

        return link

    except Exception as e:
        logger.error(f"[GDRIVE BACKUP ERROR] Помилка завантаження бекапу: {e}")
        return None