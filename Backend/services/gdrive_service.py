import os
import io
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseUpload
from core.logger import logger

SCOPES = ['https://www.googleapis.com/auth/drive.file']
TOKEN_FILE = 'token.json' # 🔥 ТЕПЕР ШУКАЄМО ПРАВИЛЬНИЙ ФАЙЛ

def upload_excel_to_drive(file_buffer: io.BytesIO, file_name: str, folder_id: str):
    if not folder_id:
        logger.error("[GDRIVE] Не вказано GOOGLE_DRIVE_FOLDER_ID в .env!")
        return None

    # 🔥 ТЕПЕР ПЕРЕВІРЯЄМО НАЯВНІСТЬ token.json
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
        logger.info(f"[GDRIVE] Файл успішно завантажено. Посилання: {link}")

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