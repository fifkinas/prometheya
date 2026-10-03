import os
import sys
from logging.config import fileConfig
from pathlib import Path

from sqlalchemy import engine_from_config, pool

from alembic import context

# 1. Bulletproof path to the project root
sys.path.append(str(Path(__file__).resolve().parent.parent))

# Import the MODULE as a whole rather than individual models. This used to list
# 6 models out of 11, so --autogenerate could not see the rest and tried to DROP them.
import database.models
from database.config import Base

config = context.config

# 3. The security-critical part: take the URL from Docker / .env.
# MIGRATION_DATABASE_URL is the schema owner («И-8», scripts/db_roles.sql); the
# app's own DATABASE_URL may change no table. Unset or empty -- every database
# before the «И-8» window, CI, a developer's machine -- the one URL does both.
db_url = os.getenv("MIGRATION_DATABASE_URL") or os.getenv("DATABASE_URL")
if db_url:
    config.set_main_option("sqlalchemy.url", db_url)

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# 4. Metadata for autogeneration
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
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
