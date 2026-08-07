#!/bin/sh
# =============================================================
# Підготовка бази перед стартом застосунку.
#
# Раніше схему створював Base.metadata.create_all() під час старту.
# Це працює лише для нових таблиць: додати колонку в наявну таблицю
# create_all не вміє, тому будь-яка зміна моделі мовчки не доїжджала
# до продакшена. Тепер джерело правди — Alembic.
#
# Скрипт розрізняє три випадки, щоб не вимагати ручних дій на заводі:
#   1) база має таблиці, але не має alembic_version -> це історична база,
#      створена create_all. Позначаємо її baseline'ом і накочуємо міграції.
#   2) в alembic_version стоїть версія, якої НЕМАЄ в поточному ланцюжку
#      міграцій -> залишок від старих міграцій, видалених разом із
#      переходом на новий baseline. Сама схема при цьому ціла, тому
#      перепозначаємо базу baseline'ом і йдемо далі.
#   3) база порожня або вже під контролем Alembic -> просто upgrade.
#
# Випадок 2 колись поклав завод: alembic upgrade head падав з
# "Can't locate revision identified by ...", контейнер ішов у нескінченний
# перезапуск, і бекенд не піднімався взагалі.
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

# Визначаємо, чи треба перепозначити базу baseline'ом.
NEEDS_STAMP=$(python - <<'PY'
import os
import re
from pathlib import Path

from sqlalchemy import create_engine, inspect, text

url = os.environ["DATABASE_URL"].replace("+asyncpg", "+psycopg")
engine = create_engine(url)
tables = set(inspect(engine).get_table_names())

# Порожньої таблиці alembic_version недостатньо, щоб вважати базу керованою:
# її створює навіть `alembic revision --autogenerate`, не записуючи жодної
# версії. Тому дивимось саме на наявність РЯДКА з версією.
current = None
if "alembic_version" in tables:
    with engine.connect() as conn:
        row = conn.execute(text("SELECT version_num FROM alembic_version")).first()
        current = row[0] if row else None

# Які версії взагалі існують у цьому образі.
known = set()
for path in Path("alembic/versions").glob("*.py"):
    match = re.search(r"^revision(?::\s*str)?\s*=\s*['\"]([^'\"]+)['\"]", path.read_text(encoding="utf-8"), re.M)
    if match:
        known.add(match.group(1))

# Стампимо лише тоді, коли схема вже існує: інакше на порожній базі
# ми б збрехали Alembic, що таблиці створено, і жодна міграція не
# відпрацювала б.
schema_exists = "workers" in tables

if not schema_exists:
    print("none")
elif current is None:
    print("fresh")
elif current not in known:
    # Версія-сирота від видалених міграцій.
    print(f"orphan:{current}")
else:
    print("none")
PY
)

case "$NEEDS_STAMP" in
    fresh)
        echo "[PRESTART] Наявну базу створено без Alembic — позначаємо baseline'ом ${BASELINE_REV}"
        alembic stamp "$BASELINE_REV"
        ;;
    orphan:*)
        OLD_REV="${NEEDS_STAMP#orphan:}"
        echo "[PRESTART] У базі стоїть версія ${OLD_REV}, якої немає в поточному ланцюжку міграцій."
        echo "[PRESTART] Це залишок від старих міграцій. Схема ціла — перепозначаємо baseline'ом ${BASELINE_REV}."
        # Саме --purge: звичайний stamp спершу намагається знайти ПОТОЧНУ
        # версію в ланцюжку й падає з тією ж "Can't locate revision".
        # --purge спорожнює alembic_version перед записом нової мітки.
        alembic stamp --purge "$BASELINE_REV"
        ;;
    *)
        ;;
esac

echo "[PRESTART] Накочуємо міграції..."
alembic upgrade head

echo "[PRESTART] Готово. Запускаємо застосунок."
exec "$@"
