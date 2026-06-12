import sys
import os
from logging.config import fileConfig

from sqlalchemy import engine_from_config
from sqlalchemy import pool
from alembic import context

# 1. Бронебойный абсолютный путь к корню проекта (СПАСАЕТ ОТ ОШИБКИ ИМПОРТОВ В DOCKER)
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 2. Импортируем ВООБЩЕ ВСЕ твои модели, чтобы Alembic их увидел!
from database.config import Base
from database.models import Worker, PrintLog, Shift, Attendance, WorkLog, ProductionOrder

config = context.config

# 3. ГЛАВНАЯ МАГИЯ БЕЗОПАСНОСТИ: берем URL из Docker / .env
db_url = os.getenv("DATABASE_URL")
if db_url:
    config.set_main_option("sqlalchemy.url", db_url)

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# 4. Твоя метадата для автогенерации
target_metadata = Base.metadata

def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()

def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection, target_metadata=target_metadata
        )
        with context.begin_transaction():
            context.run_migrations()

if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()