import os
import time

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.config import database_url


def check_db() -> None:
    engine = create_engine(
        database_url(),
        pool_pre_ping=True,
        connect_args={"connect_timeout": 3},
    )
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    finally:
        engine.dispose()


engine = create_engine(database_url()) if os.environ.get("DATABASE_URL", "").strip() else None


def get_db():
    if engine is None:
        raise RuntimeError("DATABASE_URL is not set")
    with Session(engine) as session:
        yield session


def run_migrations() -> None:
    config = Config("alembic.ini")
    config.set_main_option("script_location", "alembic")
    config.set_main_option("sqlalchemy.url", database_url().replace("%", "%%"))
    last_error: Exception | None = None
    for _ in range(15):
        try:
            command.upgrade(config, "head")
            return
        except Exception as exc:
            last_error = exc
            time.sleep(1)
    if last_error is not None:
        raise last_error
    raise RuntimeError("migration did not run")
