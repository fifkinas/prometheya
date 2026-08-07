#!/bin/sh
# =============================================================
# Підготовка бази перед стартом застосунку.
#
# Раніше схему створював Base.metadata.create_all() під час старту.
# Це працює лише для нових таблиць: додати колонку в наявну таблицю
# create_all не вміє, тому будь-яка зміна моделі мовчки не доїжджала
# до продакшена. Тепер джерело правди — Alembic.
#
# Скрипт розрізняє два випадки, щоб не вимагати ручних дій на заводі:
#   1) база вже має таблиці, але не має alembic_version -> це наша
#      історична база, створена create_all. Позначаємо її baseline'ом
#      (stamp) і далі накочуємо звичайні міграції.
#   2) база порожня або вже під контролем Alembic -> просто upgrade.
# =============================================================
set -e

echo "[PRESTART] Перевірка стану бази..."

BASELINE_REV="c5e4c87f84ab"

# Чекаємо, поки Postgres почне приймати з'єднання.
python - <<'PY'
import os, time, sys
from sqlalchemy import create_engine, text

url = os.environ["DATABASE_URL"]
# Alembic та ця перевірка ходять синхронним драйвером.
sync_url = url.replace("+asyncpg", "+psycopg")

for attempt in range(30):
    try:
        eng = create_engine(sync_url, pool_pre_ping=True)
        with eng.connect() as c:
            c.execute(text("SELECT 1"))
        print(f"[PRESTART] Базу доступно (спроба {attempt + 1})")
        sys.exit(0)
    except Exception as e:
        if attempt == 29:
            print(f"[PRESTART] Базу недоступно: {e}")
            sys.exit(1)
        time.sleep(2)
PY

# Визначаємо, чи це історична база без міток Alembic.
NEEDS_STAMP=$(python - <<'PY'
import os
from sqlalchemy import create_engine, inspect, text

url = os.environ["DATABASE_URL"].replace("+asyncpg", "+psycopg")
engine = create_engine(url)
tables = set(inspect(engine).get_table_names())

# Порожньої таблиці alembic_version недостатньо, щоб вважати базу керованою:
# її створює навіть `alembic revision --autogenerate`, не записуючи жодної
# версії. Тому дивимось саме на наявність РЯДКА з версією.
has_version_row = False
if "alembic_version" in tables:
    with engine.connect() as conn:
        has_version_row = conn.execute(
            text("SELECT count(*) FROM alembic_version")
        ).scalar_one() > 0

print("yes" if ("workers" in tables and not has_version_row) else "no")
PY
)

if [ "$NEEDS_STAMP" = "yes" ]; then
    echo "[PRESTART] Наявну базу створено без Alembic — позначаємо baseline'ом ${BASELINE_REV}"
    alembic stamp "$BASELINE_REV"
fi

echo "[PRESTART] Накочуємо міграції..."
alembic upgrade head

echo "[PRESTART] Готово. Запускаємо застосунок."
exec "$@"
