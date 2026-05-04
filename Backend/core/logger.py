import logging
import sys
import os
from logging.handlers import RotatingFileHandler

# Создаем папку для логов внутри Backend, если её нет
LOGS_DIR = "logs"
if not os.path.exists(LOGS_DIR):
    os.makedirs(LOGS_DIR)

# Настраиваем логгер
logger = logging.getLogger("prometheya")
logger.setLevel(logging.INFO)

# Формат: [2026-05-04 14:30:00] [INFO] - Сообщение
formatter = logging.Formatter('%(asctime)s [%(levelname)s] - %(message)s', datefmt='%Y-%m-%d %H:%M:%S')

# 1. Хэндлер для записи в файл (максимум 5 файлов по 5 МБ каждый)
file_handler = RotatingFileHandler(
    os.path.join(LOGS_DIR, "app.log"),
    maxBytes=5*1024*1024,
    backupCount=5,
    encoding="utf-8"
)
file_handler.setFormatter(formatter)

# 2. Хэндлер для вывода в консоль (чтобы Docker logs тоже работал)
console_handler = logging.StreamHandler(sys.stdout)
console_handler.setFormatter(formatter)

# Добавляем хэндлеры к логгеру
logger.addHandler(file_handler)
logger.addHandler(console_handler)