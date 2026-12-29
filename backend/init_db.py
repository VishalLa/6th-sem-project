from __future__ import annotations

import time

from config import getSettings
from database.session import DatabaseManager
from sqlalchemy.exc import OperationalError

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
        attempts = 12
        for attempt in range(1, attempts + 1):
            try:
                manager.init_db()
                break
            except OperationalError:
                if attempt == attempts:
                    raise
                print(
                    f"Database is not reachable yet; retrying "
                    f"({attempt}/{attempts - 1}) in 5 seconds...",
                    flush=True,
                )
                time.sleep(5)
    finally:
        manager.dispose()


if __name__ == "__main__":
    main()
