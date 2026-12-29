from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from jose import JWTError
from celery.result import AsyncResult

from api.auth import create_access_token, decode_access_token, get_current_user
from app.rate_limit import rate_limit
from database.tables.user import User
from service.chatbot_management import ChatbotManagementService
from service.tasks.create_celery import get_worker_db_manager
from service.tasks.chatbot_tasks import celery_app, enqueue_chatbot_query
from service.tasks.start_point import embed_file_task

router = APIRouter(prefix="/chatbot", tags=["Chatbot"])


class ChatQuery(BaseModel):
    query: str = Field(min_length=1, max_length=8000)
    session_id: Optional[str] = None
    top_k: Optional[int] = Field(default=None, ge=1, le=50)


class BuildIndexRequest(BaseModel):
    session_id: str = Field(min_length=1)


@router.post("/query", status_code=status.HTTP_202_ACCEPTED)
@rate_limit("heavy")
def submit_query(
    request: Request,
    payload: ChatQuery,
    user: User = Depends(get_current_user),
) -> dict[str, str]:
    task = enqueue_chatbot_query(
        user.user_id, payload.query, payload.session_id, payload.top_k
    )
    job_token = create_access_token(f"chatbot-job:{user.user_id}:{task.id}", expires_minutes=60)
    return {
        "task_id": task.id, 
        "job_token": job_token, 
        "status": "queued"
    }


@router.get("/query/{task_id}")
@rate_limit("poll")
def get_query_result(
    request: Request,
    task_id: str,
    job_token: str,
    user: User = Depends(get_current_user),
) -> dict:
    try:
        claims = decode_access_token(job_token)
    except JWTError as exc:
        raise HTTPException(
            status_code=401, 
            detail="Invalid or expired job token"
        ) from exc
    
    if claims.get("sub") != f"chatbot-job:{user.user_id}:{task_id}":
        raise HTTPException(
            status_code=403, 
            detail="Job does not belong to this user"
        )

    result = AsyncResult(task_id, app=celery_app)
    if result.failed():
        return {
            "task_id": task_id, 
            "status": "failed", 
            "error": "Chatbot request failed"
        }
    if not result.ready():
        return {
            "task_id": task_id, 
            "status": result.state.lower()
        }
    return {
        "task_id": task_id, 
        "status": "completed", 
        "result": result.result
    }


@router.get("/session/{session_id}")
@rate_limit("normal")
def get_session_summary(
    request: Request, 
    session_id: str, 
    user: User = Depends(get_current_user)
) -> dict:
    try:
        return ChatbotManagementService(get_worker_db_manager()).session_history(user.user_id, session_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=404, 
            detail=str(exc)
        ) from exc


@router.post("/session/{session_id}/reset")
@rate_limit("normal")
def reset_session(
    request: Request, 
    session_id: str, 
    user: User = Depends(get_current_user)
) -> dict[str, str]:
    try:
        ChatbotManagementService(get_worker_db_manager()).reset_session(user.user_id, session_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=404,
            detail=str(exc)
        ) from exc
    return {
        "status": "success", 
        "session_id": session_id
    }


@router.get("/dataset/info")
@rate_limit("normal")
def dataset_info(
    request: Request, 
    user: User = Depends(get_current_user)
) -> dict:
    return ChatbotManagementService(get_worker_db_manager()).dataset_info(user.user_id)


@router.get("/vector-index/stats")
@rate_limit("normal")
def vector_index_stats(
    request: Request, 
    user: User = Depends(get_current_user)
) -> dict:
    stats = ChatbotManagementService(get_worker_db_manager()).index_stats(user.user_id)
    if stats is None:
        return {
            "has_index": False, 
            "message": "No vector index found."
        }
    return {"has_index": True, **stats}


@router.delete("/vector-index")
@rate_limit("heavy")
def delete_vector_index(
    request: Request, 
    user: User = Depends(get_current_user)
) -> dict[str, str]:
    success = ChatbotManagementService(get_worker_db_manager()).delete_index(user.user_id)
    if not success:
        raise HTTPException(
            status_code=500, 
            detail="Failed to delete vector index"
        )
    return {
        "status": "success", 
        "message": "Vector index deleted."
    }


@router.post("/vector-db/build", status_code=status.HTTP_202_ACCEPTED)
@rate_limit("heavy")
def build_vector_index(
    request: Request,
    payload: BuildIndexRequest,
    user: User = Depends(get_current_user),
) -> dict[str, str]:
    task = embed_file_task.apply_async(args=[payload.session_id, user.user_id])
    return {
        "task_id": task.id, 
        "status": "queued"
    }


@router.delete("/cache")
@rate_limit("normal")
def clear_chatbot_cache(
    request: Request, 
    user: User = Depends(get_current_user)
) -> dict[str, str]:
    ChatbotManagementService(get_worker_db_manager()).vector_store.invalidate_index_cache(user.user_id)
    return {
        "status": "success", 
        "message": "Tenant chatbot cache cleared."
    }
