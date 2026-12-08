"""Alembic migration environment configured from DATABASE_URL."""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool, text

from app.config import get_database_url
from app.database import Base
import app.models  # noqa: F401 - register model metadata for Alembic autogeneration

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Escaping percent signs is required by ConfigParser's interpolation rules.
config.set_main_option("sqlalchemy.url", get_database_url().replace("%", "%%"))
target_metadata = Base.metadata

VERSION_NUM_LENGTH = 255


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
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
        if connection.dialect.name == "postgresql":
            # Alembic's default version table uses VARCHAR(32), which is too
            # short for this project's existing revision IDs. Create it wide
            # on a fresh database, or widen it in place on an existing one;
            # changing the column type preserves its current revision value.
            with connection.begin():
                connection.execute(
                    text(
                        "CREATE TABLE IF NOT EXISTS alembic_version ("
                        f"version_num VARCHAR({VERSION_NUM_LENGTH}) NOT NULL, "
                        "CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)"
                        ")"
                    )
                )
                connection.execute(
                    text(
                        "ALTER TABLE alembic_version "
                        f"ALTER COLUMN version_num TYPE VARCHAR({VERSION_NUM_LENGTH})"
                    )
                )
        context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
