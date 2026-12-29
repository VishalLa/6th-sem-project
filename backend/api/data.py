from __future__ import annotations

from celery.result import AsyncResult
from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status
from jose import JWTError

from api.auth import create_access_token, decode_access_token, get_current_user
from app.rate_limit import rate_limit
from database.tables.user import User
from service.data_service import TenantDataService
from service.download import DownloadService
from service.tasks.create_celery import celery_app, get_worker_db_manager
from service.tasks.database_tasks import generate_report_task
from service.tasks.start_point import enqueue_uploaded_file

router = APIRouter(tags=["Data and Reports"])


@router.post("/upload/detect", status_code=status.HTTP_202_ACCEPTED)
@router.post("/upload/full-pipeline", status_code=status.HTTP_202_ACCEPTED)
@rate_limit("heavy")
async def upload_and_detect(
    request: Request,
    file: UploadFile = File(...),
    cycle_length: int = Query(default=8, ge=1, le=100),
    user: User = Depends(get_current_user),
) -> dict[str, str]:
    content = await file.read()
    try:
        queued = enqueue_uploaded_file(
            user.user_id, file.filename or "", content, cycle_length=cycle_length
        )
    except (ValueError, TypeError) as exc:
        raise HTTPException(
            status_code=422, 
            detail=str(exc)
        ) from exc
    return {"status": "queued", **queued}


@router.get("/my-reports")
@rate_limit("normal")
def list_my_reports(
    request: Request, 
    user: User = Depends(get_current_user)
) -> dict:
    return DownloadService(get_worker_db_manager()).list_sessions(user.user_id)


def _enqueue_report(
    session_id: str, 
    user_id: str, 
    output_format: str
) -> dict[str, str]:
    task = generate_report_task.apply_async(args=[session_id, user_id, output_format])
    token = create_access_token(f"report:{user_id}:{task.id}")
    return {
        "task_id": task.id, 
        "job_token": token,
        "status": "queued"
    }


@router.get("/download/{session_id}/report", status_code=status.HTTP_202_ACCEPTED)
@rate_limit("normal")
def download_report(
    request: Request, 
    session_id: str, 
    user: User = Depends(get_current_user)
) -> dict[str, str]:
    return _enqueue_report(session_id, user.user_id, "json")


@router.get("/download/{session_id}/summary.csv", status_code=status.HTTP_202_ACCEPTED)
@rate_limit("normal")
def download_summary_csv(
    request: Request, 
    session_id: str,
    user: User = Depends(get_current_user)
) -> dict[str, str]:
    return _enqueue_report(session_id, user.user_id, "csv")


@router.get("/reports/tasks/{task_id}")
@rate_limit("poll")
def report_task_status(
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
    if claims.get("sub") != f"report:{user.user_id}:{task_id}":
        raise HTTPException(
            status_code=403, 
            detail="Job does not belong to this user"
        )
        
    task = AsyncResult(task_id, app=celery_app)
    if task.failed():
        return {
            "task_id": task_id, 
            "status": "failed", 
            "error": "Report generation failed"
        }
    if not task.ready():
        return {
            "task_id": task_id, 
            "status": task.state.lower()
        }
    return {
        "task_id": task_id, 
        "status": "completed", 
        "report": task.result
    }


@router.delete("/reports/{session_id}")
@rate_limit("normal")
def delete_report(
    request: Request, 
    session_id: str, 
    user: User = Depends(get_current_user)
) -> dict[str, str]:
    DownloadService(get_worker_db_manager()).delete_report(session_id, user.user_id)
    return {
        "status": "deleted", 
        "session_id": session_id
    }


@router.get("/my-transactions")
@rate_limit("normal")
def get_my_transactions(
    request: Request,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
) -> dict:
    return TenantDataService(get_worker_db_manager()).list_transactions(user.user_id, limit, offset)


@router.get("/my-fraud-rings")
@rate_limit("normal")
def get_my_fraud_rings(
    request: Request,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
) -> dict:
    return TenantDataService(get_worker_db_manager()).list_fraud_rings(user.user_id, limit, offset)
