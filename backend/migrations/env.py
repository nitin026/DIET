"""Alembic environment: uses the connection the app passes in, else DATABASE_URL."""

from alembic import context

from backend.db import DEFAULT_URL, create_db_engine
from backend.models.db import Base
from backend.settings import get_settings


def _run(connection) -> None:
    context.configure(connection=connection, target_metadata=Base.metadata, render_as_batch=True)
    with context.begin_transaction():
        context.run_migrations()


connection = context.config.attributes.get("connection")
if connection is not None:
    _run(connection)
else:
    url = get_settings().database_url.get_secret_value() or DEFAULT_URL
    with create_db_engine(url).begin() as new_connection:
        _run(new_connection)
