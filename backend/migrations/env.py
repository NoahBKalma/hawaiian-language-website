"""Alembic environment: how `alembic upgrade` / `alembic revision --autogenerate` reach the database.

The URL and the table definitions come from the app itself (database.py and models.py), so migrations
always run against the same hawaiian.db the app uses and autogenerate compares against the current models.
"""
from logging.config import fileConfig

from sqlalchemy import create_engine, pool

from alembic import context

import database
import models  # noqa: F401  (registers every table on Base.metadata)

config = context.config

# disable_existing_loggers=False: running a migration from Python (the tests) must not silence the app's loggers
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = database.Base.metadata

# Callers may pass another URL (the schema test points this at a temp file); otherwise use the app's database
url = config.get_main_option("sqlalchemy.url") or database.SQLALCHEMY_DATABASE_URL


def run_migrations_offline() -> None:
    """`alembic upgrade head --sql`: print the SQL instead of running it."""
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    # A plain engine on purpose: no PRAGMA foreign_keys=ON here. SQLite cannot ALTER most columns, so batch mode
    # rebuilds a table (copy, drop old, rename), and with foreign keys on, dropping the old table would cascade-delete
    # the rows that point at it.
    connectable = create_engine(url, poolclass=pool.NullPool)

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            # SQLite: emit "move and copy" table rebuilds for ALTERs it does not support
            render_as_batch=True,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
