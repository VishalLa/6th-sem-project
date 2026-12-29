from __future__ import annotations

from config import getSettings
from database.session import DatabaseManager

# Register all ORM models before creating the schema.
import database.tables.run_data  # noqa: F401
import database.tables.storage  # noqa: F401
import database.tables.user  # noqa: F401


def main() -> None:
    database_url = getSettings().SQLALCHEMY_SYNC_DATABASE_URI
    if not database_url:
        raise RuntimeError("SQLALCHEMY_SYNC_DATABASE_URI or DATABASE_URL must be configured")
    manager = DatabaseManager(database_url, pool_workers=1)
    try:
        manager.init_db()
    finally:
        manager.dispose()


if __name__ == "__main__":
    main()
