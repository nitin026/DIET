"""The database connection. Migrations are applied the first time it is used."""

import threading
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from backend.settings import REPO_ROOT

DEFAULT_URL = f"sqlite:///{(REPO_ROOT / 'data' / 'app.db').as_posix()}"
MIGRATIONS = REPO_ROOT / "backend" / "migrations"


def _sqlite_options(connection: Any, _: Any) -> None:
    connection.execute("PRAGMA foreign_keys=ON")


def create_db_engine(url: str) -> Engine:
    if url.startswith("sqlite"):
        if (path := make_url(url).database) and path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        # hide_parameters: a database error must not put health data or hashes in the log
        engine = create_engine(url, connect_args={"check_same_thread": False}, hide_parameters=True)
        event.listen(engine, "connect", _sqlite_options)
        return engine
    return create_engine(url, hide_parameters=True)


def upgrade(engine: Engine) -> None:
    config = Config()
    config.set_main_option("script_location", MIGRATIONS.as_posix())
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")


class Database:
    def __init__(self, url: str) -> None:
        self._url = url
        self._engine: Engine | None = None
        self._lock = threading.Lock()

    def engine(self) -> Engine:
        with self._lock:
            if self._engine is None:
                engine = create_db_engine(self._url)
                upgrade(engine)
                self._engine = engine
            return self._engine

    def session(self) -> Session:
        return Session(self.engine(), expire_on_commit=False)

    def dispose(self) -> None:
        if self._engine is not None:
            self._engine.dispose()
            self._engine = None
