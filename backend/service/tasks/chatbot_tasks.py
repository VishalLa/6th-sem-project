from __future__ import annotations

import logging
from typing import Any, Optional

from service.chatbot_service.chatbot import ChatbotService
from service.tasks.create_celery import celery_app, get_worker_db_manager

logger = logging.getLogger(__name__)


@celery_app.task(name="chatbot.answer_query")
def answer_chatbot_query_task(
    tenant_id: str,
    query: str,
    session_id: Optional[str] = None,
    top_k: Optional[int] = None,
) -> dict[str, Any]:
    """Run chatbot database, retrieval, and LLM work in the Celery worker."""
    logger.info("Starting chatbot query for tenant %s", tenant_id)
    chatbot = ChatbotService(get_worker_db_manager())
    return chatbot.ask(tenant_id, query, session_id=session_id, top_k=top_k)


def enqueue_chatbot_query(
    tenant_id: str,
    query: str,
    session_id: Optional[str] = None,
    top_k: Optional[int] = None,
):
    """Queue a chatbot request; the API process does no chatbot processing."""
    return answer_chatbot_query_task.apply_async(
        args=[tenant_id, query, session_id, top_k]
    )
