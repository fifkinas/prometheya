import os
import io
import time
from datetime import datetime, timedelta, timezone

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseUpload
from core.logger import logger

# Префікс імен нічних дампів. За ним і тільки за ним працює прибирання
# старих копій — щоб випадково не зачепити нічого іншого в теці.
BACKUP_NAME_PREFIX = "prometheya_db_backup_"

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

            # Публічний доступ ('anyone') прибрано: у звітах поіменна явка,
            # лікарняні та виробіток. Доступ регулюється правами на теку.

            return link

        except Exception as e:
            logger.error(f"[GDRIVE ERROR] Спроба {attempt + 1}/{max_retries} завантаження на диск провалилася: {e}")
            if attempt == max_retries - 1:
                return None
            time.sleep(3) # Чекаємо 3 секунди перед наступною спробою (якщо блимнув інтернет)

def prune_old_backups(folder_id: str, keep_days: int = 30, keep_minimum: int = 7) -> int:
    """
    Прибирає застарілі дампи з теки бекапів.

    Досі старі копії не видалялися ніколи: тека росла щодня і рано чи пізно
    вперлася б у квоту Google Диска — після чого нові бекапи просто
    перестали б завантажуватися.

    Дві запобіжки, бо це видалення на живому Диску:
      * чіпаємо ЛИШЕ файли з префіксом BACKUP_NAME_PREFIX і лише в заданій теці;
      * найновіші keep_minimum копій лишаються завжди, незалежно від віку.
        Якщо на сервері зіб'ється годинник і всі файли раптом здадуться
        «старими», ми все одно не залишимося зовсім без бекапів.

    Повертає кількість видалених файлів.
    """
    if not folder_id or not os.path.exists(TOKEN_FILE):
        return 0

    try:
        creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)
        service = build('drive', 'v3', credentials=creds)

        response = service.files().list(
            q=(
                f"'{folder_id}' in parents "
                f"and name contains '{BACKUP_NAME_PREFIX}' "
                f"and trashed = false"
            ),
            orderBy='createdTime desc',
            fields='files(id, name, createdTime)',
            pageSize=1000,
            supportsAllDrives=True,
            includeItemsFromAllDrives=True,
        ).execute()

        files = response.get('files', [])
        cutoff = datetime.now(timezone.utc) - timedelta(days=keep_days)

        # Список уже відсортовано від найновішого — молодші keep_minimum пропускаємо.
        removed = 0
        for entry in files[keep_minimum:]:
            created = entry.get('createdTime')
            if not created:
                continue
            created_at = datetime.fromisoformat(created.replace('Z', '+00:00'))
            if created_at >= cutoff:
                continue

            service.files().delete(fileId=entry['id'], supportsAllDrives=True).execute()
            logger.info("[GDRIVE] Видалено застарілий бекап %s (від %s)", entry['name'], created)
            removed += 1

        return removed

    except Exception as e:
        # Невдале прибирання не має валити сам бекап — копія вже завантажена.
        logger.error("[GDRIVE] Не вдалося прибрати старі бекапи: %s", e)
        return 0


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
            logger.info(f"[GDRIVE] Бекап {file_name} успішно завантажено (доступ лише власнику теки).")

            # НЕ роздаємо доступ 'anyone'. Тут повний дамп бази: ПІБ, телефони,
            # пошта, хеші PIN, tg_chat_id і ставки зарплати всіх працівників.
            # Раніше кожен нічний бекап ставав публічним для будь-кого з посиланням.
            # Доступ надається через права на саму теку Google Drive.

            return link

        except Exception as e:
            logger.error(f"[GDRIVE BACKUP ERROR] Спроба {attempt + 1}/{max_retries} завантаження бекапу провалилася: {e}")
            if attempt == max_retries - 1:
                return None
            time.sleep(3)