"""Give each test a private PostgreSQL schema with the real migrations."""
from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.config import Config

from app.database import create_pool


def isolated_pool(case):
    schema = "test_" + uuid4().hex
    admin = create_pool()
    case.addCleanup(admin.dispose)
    with admin.begin() as db:
        db.exec_driver_sql(f"CREATE SCHEMA {schema}")

    def cleanup():
        with admin.begin() as db:
            db.exec_driver_sql(f"DROP SCHEMA {schema} CASCADE")

    case.addCleanup(cleanup)
    pool = create_pool(connect_args={"options": f"-csearch_path={schema}"})
    case.addCleanup(pool.dispose)
    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    with pool.begin() as db:
        cfg.attributes["connection"] = db
        command.upgrade(cfg, "head")
    return pool
