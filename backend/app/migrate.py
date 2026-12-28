"""Schema migrations (Alembic), applied by the API at startup and by seeding.

- Empty database: migrate to head.
- Database created before migrations existed (tables, no alembic_version): check its columns against the baseline,
  stamp it at 0001, then upgrade. A column mismatch is reported instead of guessed at; reseed with scripts/seed.py.
- New schema change: edit app/models.py, then `.venv/bin/alembic revision --autogenerate -m "..."` and review the file.
"""
from __future__ import annotations

import logging
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import inspect

from .db import Base, engine as default_engine

log = logging.getLogger("upay.migrate")
BASELINE = "0001"
_LATER_TABLES = {"refresh_tokens", "pipeline_runs"}    # created by revisions after the baseline


def _config() -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(__file__).resolve().parent / "migrations"))
    return cfg


def head() -> str:
    h = ScriptDirectory.from_config(_config()).get_current_head()
    assert h is not None, "no migrations found"
    return h


def current(engine=None) -> str | None:
    with (engine or default_engine).connect() as conn:
        return MigrationContext.configure(conn).get_current_revision()


def baseline_drift(insp) -> list[str]:
    """Columns the baseline expects that a pre-migration database lacks (extra columns are harmless)."""
    out = []
    for name, table in Base.metadata.tables.items():
        if name in _LATER_TABLES:
            continue
        if name not in insp.get_table_names():
            out.append(f"table {name}")
            continue
        have = {c["name"] for c in insp.get_columns(name)}
        out += [f"{name}.{c.name}" for c in table.columns if c.name not in have]
    return out


def upgrade_db(engine=None) -> dict:
    eng = engine or default_engine
    cfg = _config()
    with eng.begin() as conn:
        cfg.attributes["connection"] = conn
        insp = inspect(conn)
        tables = set(insp.get_table_names())
        before = MigrationContext.configure(conn).get_current_revision()
        stamped = False
        if before is None and "daily" in tables:
            missing = baseline_drift(insp)
            if missing:
                raise RuntimeError("Database predates migrations and does not match the baseline schema "
                                   f"(missing {', '.join(missing[:6])}). Reseed it: python scripts/seed.py")
            command.stamp(cfg, BASELINE)
            stamped = True
        command.upgrade(cfg, "head")
        after = MigrationContext.configure(conn).get_current_revision()
    if before != after:
        log.info("Database schema %s -> %s%s", before or "empty", after, " (stamped legacy database)" if stamped else "")
    return {"before": before, "after": after, "stamped": stamped}


def reset_db(engine=None) -> None:
    """Drop every table this app owns plus the version table, then rebuild the schema from the migrations."""
    eng = engine or default_engine
    Base.metadata.drop_all(eng)
    with eng.begin() as conn:
        conn.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")
    upgrade_db(eng)
