from pathlib import Path

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
import pytest
from sqlalchemy import create_engine

import main
from conftest import test_engine
from database import Base

BACKEND_DIR = Path(main.__file__).resolve().parent


def upgraded_engine(tmp_path):
    url = f"sqlite:///{tmp_path / 'migrated.db'}"
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", url)
    command.upgrade(config, "head")
    return create_engine(url)


# The tests build their schema from models.py (fast); this checks the migrations build the same one
@pytest.mark.filterwarnings("ignore:autogenerate skipping metadata-specified expression-based index")
@pytest.mark.filterwarnings("ignore:Skipped unsupported reflection of expression-based index")
def test_migrations_match_the_models(tmp_path):
    engine = upgraded_engine(tmp_path)
    try:
        with engine.connect() as connection:
            assert compare_metadata(MigrationContext.configure(connection), Base.metadata) == []
        # compare_metadata cannot see these (SQLite does not reflect expression indexes), so check them directly
        with engine.connect() as connection:
            indexes = dict(connection.exec_driver_sql(
                "SELECT name, sql FROM sqlite_master WHERE type = 'index' AND tbl_name = 'users'").all())
        assert indexes["ix_users_username_lower"] == "CREATE UNIQUE INDEX ix_users_username_lower ON users (lower(username))"
        assert indexes["ix_users_email_lower"] == "CREATE UNIQUE INDEX ix_users_email_lower ON users (lower(email))"
        main.check_schema_is_current(engine)   # at head: the app would start
    finally:
        engine.dispose()


def test_app_refuses_an_unmigrated_database():
    # the test database is built with create_all, so it has no alembic revision
    with pytest.raises(RuntimeError, match="alembic upgrade head"):
        main.check_schema_is_current(test_engine)
