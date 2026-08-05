import os
import io
import time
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

def upload_excel_to_drive(file_buffer: io.BytesIO, file_name: str, folder_id: str, max_retries: int = 3):
    """Завантажує файл у конкретну папку на Google Drive прямісінько з пам'яті (з підтримкою Retry)"""
    if not folder_id:
        logger.error("[GDRIVE] Не вказано ID папки!")
        return None

    if not os.path.exists(TOKEN_FILE):
        logger.error(f"[GDRIVE] Файл {TOKEN_FILE} не знайдено!")
        return None

    creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)
    service = build('drive', 'v3', credentials=creds)

    file_metadata = {
        'name': file_name,
        'parents': [folder_id]
    }

    # 🔥 DODANO: Логіка повторних спроб (Retry)
    for attempt in range(max_retries):
        try:
            file_buffer.seek(0) # ОБОВ'ЯЗКОВО! Скидаємо курсор буфера на початок перед кожною спробою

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
            logger.error(f"[GDRIVE ERROR] Спроба {attempt + 1}/{max_retries} завантаження на диск провалилася: {e}")
            if attempt == max_retries - 1:
                return None
            time.sleep(3) # Чекаємо 3 секунди перед наступною спробою (якщо блимнув інтернет)

def upload_backup_to_drive(file_buffer: io.BytesIO, file_name: str, folder_id: str, max_retries: int = 3):
    """Завантажує дамп бази даних на Google Drive (з підтримкою Retry)"""
    if not folder_id:
        logger.error("[GDRIVE] Не вказано ID папки для бекапу!")
        return None

    if not os.path.exists(TOKEN_FILE):
        logger.error(f"[GDRIVE] Файл {TOKEN_FILE} не знайдено!")
        return None

    creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)
    service = build('drive', 'v3', credentials=creds)

    file_metadata = {
        'name': file_name,
        'parents': [folder_id]
    }

    # 🔥 DODANO: Логіка повторних спроб (Retry)
    for attempt in range(max_retries):
        try:
            file_buffer.seek(0) # ОБОВ'ЯЗКОВО!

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
            logger.error(f"[GDRIVE BACKUP ERROR] Спроба {attempt + 1}/{max_retries} завантаження бекапу провалилася: {e}")
            if attempt == max_retries - 1:
                return None
            time.sleep(3)