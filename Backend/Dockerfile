# Используем официальный легкий образ Python
FROM python:3.11-slim

RUN apt-get update && apt-get install -y postgresql-client && rm -rf /var/lib/apt/lists/*

# Устанавливаем системные зависимости (tzdata нужен для правильной работы ZoneInfo/времени)
RUN apt-get update && apt-get install -y tzdata && rm -rf /var/lib/apt/lists/*
ENV TZ=Europe/Kyiv

# Создаем рабочую папку
WORKDIR /app

# === ВОТ ЭТА СТРОКА СПАСАЕТ ОТ ОШИБКИ "ModuleNotFoundError" ===
ENV PYTHONPATH=/app

# Копируем зависимости и устанавливаем их
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Копируем весь код бэкенда
COPY . .

# Скрипт міграцій має бути виконуваним (на Windows біт +x не зберігається в git).
RUN chmod +x /app/prestart.sh

# Открываем порт для FastAPI
EXPOSE 8000

# Міграції накочуються перед стартом сервера.
ENTRYPOINT ["/app/prestart.sh"]
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]