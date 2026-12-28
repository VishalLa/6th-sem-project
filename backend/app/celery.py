from __future__ import annotations

from typing import Sequence

from celery import Celery
from kombu import Queue

from config import getSettings

def create_celery(name: str, include: Sequence[str] = {}) -> Celery:
    settings = getSettings()
    
    routes = {
        "embeed.*": {"queue": settings.Q_EMBEDDING},
        "graph.*": {"queue": settings.Q_GRAPH},
        "db.*": {"queue": settings.Q_DATABASE},
        "chatbot.*": {"queue": settings.Q_CHATBOT},
        "tasks.*": {"queue": settings.Q_SERVICE}
    }
    app = Celery(
        name,
        broker=settings.REDIS_URL,
        backend=settings.REDIS_URL,
        include=list(include)
    )
    app.conf.timezone = "Asia/Kolkata"
    app.conf.task_queues = (
        Queue("celery"),
        *(Queue(routes["queue"]) for route in routes.values())
    )
    app.conf.task_routes = routes
    app.conf.task_default_queue = "celery"
    app.conf.worker_prefetch_multiplier = 1
    app.conf.broker_transport_options = {"visibility_timeout": 7200}
    app.conf.broker_connection_retry_on_startup = True
    return app
