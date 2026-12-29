from __future__ import annotations

import threading
from typing import Optional, Sequence

from celery import Celery
from kombu import Queue
from config import getSettings
from database.session import DatabaseManager


def create_celery(name: str, include: Sequence[str] = ()) -> Celery:
    settings = getSettings()
    routes = {
        "embed.*": {"queue": settings.Q_EMBEDDING},
        "graph.*": {"queue": settings.Q_GRAPH},
        "db.*": {"queue": settings.Q_DATABASE},
        "chatbot.*": {"queue": settings.Q_CHATBOT},
        "tasks.*": {"queue": settings.Q_SERVICE},
    }
    app = Celery(
        name,
        broker=settings.REDIS_URL,
        backend=settings.REDIS_URL,
        include=list(include),
    )
    app.conf.timezone = "Asia/Kolkata"
    app.conf.task_queues = (
        Queue("celery"),
        *(Queue(route["queue"]) for route in routes.values()),
    )
    app.conf.task_routes = routes
    app.conf.task_default_queue = "celery"
    app.conf.worker_prefetch_multiplier = 1
    app.conf.broker_transport_options = {"visibility_timeout": 7200}
    app.conf.broker_connection_retry_on_startup = True
    return app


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

