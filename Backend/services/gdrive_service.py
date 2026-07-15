import os
import io
from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseUpload
from core.logger import logger

SCOPES = ['https://www.googleapis.com/auth/drive.file']
# Шлях до твого JSON-ключа (має лежати в папці Backend)
SERVICE_ACCOUNT_FILE = 'credentials.json'

def upload_excel_to_drive(file_buffer: io.BytesIO, file_name: str, folder_id: str):
    """Завантажує файл на Google Drive і повертає посилання"""
    if not folder_id:
        logger.error("[GDRIVE] Не вказано GOOGLE_DRIVE_FOLDER_ID в .env!")
        return None

    if not os.path.exists(SERVICE_ACCOUNT_FILE):
        logger.error(f"[GDRIVE] Файл {SERVICE_ACCOUNT_FILE} не знайдено!")
        return None

    try:
        # Авторизація за допомогою JSON-ключа
        creds = service_account.Credentials.from_service_account_file(
            SERVICE_ACCOUNT_FILE, scopes=SCOPES)

        service = build('drive', 'v3', credentials=creds)

        # Метадані файлу (назва і в яку папку покласти)
        file_metadata = {
            'name': file_name,
            'parents': [folder_id]
        }

        # Створюємо медіа-об'єкт для завантаження
        media = MediaIoBaseUpload(
            file_buffer,
            mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            resumable=True
        )

        # Завантажуємо на диск (запитуємо ID та посилання для перегляду)
        file = service.files().create(
            body=file_metadata,
            media_body=media,
            fields='id, webViewLink'
        ).execute()

        link = file.get('webViewLink')
        logger.info(f"[GDRIVE] Файл успішно завантажено. Посилання: {link}")
        return link

    except Exception as e:
        logger.error(f"[GDRIVE ERROR] Помилка завантаження на диск: {e}")
        return None