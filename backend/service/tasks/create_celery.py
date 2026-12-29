from __future__ import annotations

import threading
from typing import Optional

from app.celery import create_celery
from config import getSettings
from database.session import DatabaseManager


celery_app = create_celery("flow-matrix", include=("service.tasks.database_tasks",))

_db_manager: Optional[DatabaseManager] = None
_db_manager_lock = threading.Lock()


def get_worker_db_manager() -> DatabaseManager:
    """Create one database manager per Celery worker process."""
    global _db_manager
    if _db_manager is None:
        with _db_manager_lock:
            if _db_manager is None:
                settings = getSettings()
                if not settings.SQLALCHEMY_SYNC_DATABASE_URI:
                    raise RuntimeError("A synchronous database URL is required by Celery workers")
                _db_manager = DatabaseManager(
                    settings.SQLALCHEMY_SYNC_DATABASE_URI,
                    pool_workers=1,
                )
    return _db_manager

