from __future__ import annotations

import logging
from typing import Any, Optional

from celery import group
from sqlalchemy import select
from sqlalchemy.orm import Session

from database.tables.run_data import DetectionSession
from database.tables.storage import CSVFileStore
from service.chatbot_service.ingestion import DataIngestionService
from service.run_pipeline import Detect
from service.tasks.create_celery import get_worker_db_manager, celery_app

logger = logging.getLogger(__name__)


def _load_uploaded_file(session_id: str, tenant_id: str) -> tuple[int, str, bytes]:
    logger.info("Loading upload for embedding session=%s tenant=%s", session_id, tenant_id)

    def load(db: Session) -> tuple[int, str, bytes]:
        detection_session = db.scalar(
            select(DetectionSession).where(
                DetectionSession.session_id == session_id,
                DetectionSession.tenant_user_id == tenant_id,
            )
        )
        if detection_session is None or detection_session.uploaded_file_id is None:
            raise ValueError("Detection session or uploaded file was not found")
        
        upload = db.get(CSVFileStore, detection_session.uploaded_file_id)
        if upload is None or upload.tenant_user_id != tenant_id:
            raise ValueError("Uploaded file was not found for this tenant")
        
        return upload.id, upload.filename, upload.csv_data

    result = get_worker_db_manager().run(load)
    logger.info(
        "Loaded upload for embedding session=%s upload_id=%s filename=%s bytes=%d",
        session_id,
        result[0],
        result[1],
        len(result[2]),
    )
    return result


@celery_app.task(name="graph.run_detection")
def run_detection_task(
    session_id: str,
    tenant_id: str,
    cycle_length: int = 6,
    compute_metrics: bool = False,
    ground_truth_labels: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Run synchronous graph detection for a stored upload."""
    logger.info("Graph detection task started session=%s", session_id)
    try:
        detector = Detect(get_worker_db_manager())
        result = detector.run_detection(
            session_id=session_id,
            tenant_id=tenant_id,
            cycle_length=cycle_length,
            compute_metrics=compute_metrics,
            ground_truth_labels=ground_truth_labels,
        )
        logger.info("Graph detection task completed session=%s", session_id)
        return result
    except Exception:
        logger.exception("Graph detection task failed session=%s", session_id)
        raise


@celery_app.task(name="embed.index_file")
def embed_file_task(
    session_id: str, 
    tenant_id: str
) -> dict[str, Any]:
    """Chunk and embed a stored upload into the tenant's pgvector index."""
    logger.info("File embedding task started session=%s", session_id)
    try:
        upload_id, filename, content = _load_uploaded_file(session_id, tenant_id)
        logger.info("Starting file ingestion upload_id=%s session=%s", upload_id, session_id)
        ingestion = DataIngestionService(db_manager=get_worker_db_manager())
        result = ingestion.ingest_bytes(
            tenant_id,
            content,
            filename,
            document_type="transactions",
            source_metadata={"uploaded_file_id": upload_id},
        )
        logger.info(
            "File embedding task completed upload_id=%s session=%s chunks=%s status=%s",
            upload_id,
            session_id,
            result.get("chunks_added", 0),
            result.get("status", "unknown"),
        )
        return result
    except Exception:
        logger.exception("File embedding task failed session=%s", session_id)
        raise


def enqueue_uploaded_file(
    tenant_id: str,
    filename: str,
    content: bytes,
    *,
    cycle_length: int = 6,
    compute_metrics: bool = False,
    ground_truth_labels: Optional[dict[str, Any]] = None,
) -> dict[str, str]:
    """Persist a valid upload, then queue graph detection and file embedding."""
    logger.info("Upload pipeline accepted tenant=%s filename=%s bytes=%d", tenant_id, filename, len(content))
    detector = Detect(get_worker_db_manager())
    session_id = detector.create_session(tenant_id, filename, content)
    logger.info("Upload pipeline session created session=%s; dispatching tasks", session_id)

    job = group(
        run_detection_task.s(
            session_id,
            tenant_id,
            cycle_length,
            compute_metrics,
            ground_truth_labels,
        ),
        embed_file_task.s(session_id, tenant_id),
    ).apply_async()
    logger.info("Upload pipeline tasks dispatched session=%s task_group=%s", session_id, job.id)
    return {
        "session_id": session_id, 
        "task_group_id": job.id
    }
