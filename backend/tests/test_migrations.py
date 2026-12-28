"""Phase 3 migrations: fresh databases reach head, models and migrations agree, pre-migration databases are adopted."""
import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import create_engine, inspect, text

from app import migrate
from app.db import Base, engine as app_engine


def _sqlite(tmp_path, name="m.db"):
    return create_engine(f"sqlite:///{tmp_path / name}")


def test_fresh_database_reaches_head(tmp_path):
    eng = _sqlite(tmp_path)
    res = migrate.upgrade_db(eng)
    assert res == {"before": None, "after": migrate.head(), "stamped": False}
    assert set(inspect(eng).get_table_names()) == set(Base.metadata.tables) | {"alembic_version"}
    assert migrate.upgrade_db(eng)["before"] == migrate.head()          # second run is a no-op


def test_models_match_migrations(client):
    """The test database (SQLite, or Postgres with UPAY_TEST_DB_URL) was built by the migrations: autogenerate must
    find nothing to add, so a model change without a migration fails here."""
    with app_engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True}), Base.metadata)
    assert diff == []
    assert migrate.current(app_engine) == migrate.head()


def test_pre_migration_database_is_stamped_and_upgraded(tmp_path):
    eng = _sqlite(tmp_path)
    legacy = [t for n, t in Base.metadata.tables.items() if n not in migrate._LATER_TABLES]
    Base.metadata.create_all(eng, tables=legacy)                         # what create_all built before Phase 3
    with eng.begin() as c:
        c.execute(text("insert into config (key, value) values ('sim_date', '\"2025-09-01\"')"))
    res = migrate.upgrade_db(eng)
    assert res["stamped"] is True and res["after"] == migrate.head()
    assert migrate._LATER_TABLES <= set(inspect(eng).get_table_names())
    with eng.connect() as c:                                             # data survives
        assert c.execute(text("select value from config where key='sim_date'")).scalar() == '"2025-09-01"'


def test_mismatched_legacy_database_is_refused(tmp_path):
    eng = _sqlite(tmp_path)
    with eng.begin() as c:
        c.execute(text("create table daily (id integer primary key, agent_id text)"))
    with pytest.raises(RuntimeError, match="Reseed"):
        migrate.upgrade_db(eng)


def test_downgrade_to_empty(tmp_path):
    eng = _sqlite(tmp_path)
    migrate.upgrade_db(eng)
    cfg = migrate._config()
    with eng.begin() as conn:
        cfg.attributes["connection"] = conn
        command.downgrade(cfg, "base")
    assert set(inspect(eng).get_table_names()) <= {"alembic_version"}
