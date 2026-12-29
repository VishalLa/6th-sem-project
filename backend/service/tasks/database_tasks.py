from __future__ import annotations

from service.download import DownloadService
from service.tasks.create_celery import celery_app, get_worker_db_manager


@celery_app.task(name="db.generate_report")
def generate_report_task(session_id: str, tenant_id: str, output_format: str) -> dict[str, str]:
    """Generate downloadable report content on the dedicated database queue."""
    return DownloadService(get_worker_db_manager()).generate_report(
        session_id, tenant_id, output_format
    )
