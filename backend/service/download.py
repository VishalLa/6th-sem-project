from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from typing import Any

from fastapi import HTTPException, status
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from database.session import DatabaseManager
from database.tables.run_data import DetectionSession, FraudRingSummary


class DownloadService:
    """Tenant-scoped downloads for persisted fraud detection runs."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self.db_manager = db_manager


    @staticmethod
    def _safe_stem(filename: str) -> str:
        stem = Path(filename).stem
        safe = "".join(
            character if character.isalnum() or character in "-_" else "_"
            for character in stem
        ).strip("._")
        return safe or "detection_report"


    def list_sessions(self, tenant_id: str) -> dict[str, Any]:
        """List detection sessions and report download URLs for one tenant."""
        def load(db: Session) -> list[DetectionSession]:
            return db.scalars(
                select(DetectionSession)
                .where(DetectionSession.tenant_user_id == tenant_id)
                .order_by(DetectionSession.created_at.desc())
            ).all()

        sessions = self.db_manager.run(load)
        return {
            "tenant_id": tenant_id,
            "total": len(sessions),
            "sessions": [{
                "session_id": item.session_id,
                "source_filename": item.source_filename,
                "status": item.status,
                "created_at": item.created_at.isoformat(),
                "completed_at": item.completed_at.isoformat() if item.completed_at else None,
                "report_url": f"/download/{item.session_id}/report",
                "summary_url": f"/download/{item.session_id}/summary.csv",
            }
            for item in sessions],
        }
    

    def _get_session(self, session_id: str, tenant_id: str) -> DetectionSession:
        def load(db: Session) -> DetectionSession | None:
            return db.scalar(
                select(DetectionSession).where(
                    DetectionSession.session_id == session_id,
                    DetectionSession.tenant_user_id == tenant_id,
                )
            )

        detection_session = self.db_manager.run(load)
        if detection_session is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Detection session not found",
            )
        return detection_session
    

    def download_report(self, session_id: str, tenant_id: str) -> Response:
        """Return the completed session's full JSON report as an attachment."""
        detection_session = self._get_session(session_id, tenant_id)
        if detection_session.status != "completed" or detection_session.result_json is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Report is not ready (session status: {detection_session.status})",
            )

        filename = f"{self._safe_stem(detection_session.source_filename)}_report.json"
        body = json.dumps(
            detection_session.result_json,
            ensure_ascii=False,
            indent=2,
            default=str,
        )
        return Response(
            content=body,
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )


    def download_summary_csv(self, session_id: str, tenant_id: str) -> Response:
        """Build a downloadable CSV from the run's persisted fraud-ring rows."""
        detection_session = self._get_session(session_id, tenant_id)
        if detection_session.status != "completed":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Summary is not ready (session status: {detection_session.status})",
            )

        def load(db: Session) -> list[FraudRingSummary]:
            return db.scalars(
                select(FraudRingSummary)
                .where(
                    FraudRingSummary.session_id == session_id,
                    FraudRingSummary.tenant_user_id == tenant_id,
                )
                .order_by(FraudRingSummary.risk_score.desc(), FraudRingSummary.ring_id)
            ).all()

        rings = self.db_manager.run(load)
        output = io.StringIO(newline="")
        columns = (
            "ring_id",
            "pattern_type",
            "member_count",
            "risk_score",
            "risk_category",
            "member_accounts",
            "created_at",
        )
        writer = csv.DictWriter(output, fieldnames=columns)
        writer.writeheader()
        for ring in rings:
            writer.writerow(
                {
                    "ring_id": ring.ring_id,
                    "pattern_type": ring.pattern_type,
                    "member_count": ring.member_count,
                    "risk_score": ring.risk_score,
                    "risk_category": ring.risk_category,
                    "member_accounts": ring.member_accounts,
                    "created_at": ring.created_at.isoformat(),
                }
            )

        filename = f"{self._safe_stem(detection_session.source_filename)}_summary.csv"
        return Response(
            content=output.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )


    def generate_report(self, session_id: str, tenant_id: str, output_format: str) -> dict[str, str]:
        """Build a report artifact for a Celery task to return or persist."""
        if output_format == "json":
            response = self.download_report(session_id, tenant_id)
            filename = response.headers["Content-Disposition"].split('filename="', 1)[1].rstrip('"')
        elif output_format == "csv":
            response = self.download_summary_csv(session_id, tenant_id)
            filename = response.headers["Content-Disposition"].split('filename="', 1)[1].rstrip('"')
        else:
            raise ValueError("output_format must be json or csv")
        
        content = response.body.decode("utf-8") if isinstance(response.body, bytes) else response.body
        return {
            "filename": filename, 
            "media_type": response.media_type or "application/octet-stream", 
            "content": content
        }


    def delete_report(self, session_id: str, tenant_id: str) -> None:
        def delete(db: Session) -> bool:
            item = db.scalar(select(DetectionSession).where(
                DetectionSession.session_id == session_id,
                DetectionSession.tenant_user_id == tenant_id,
            ))
            if item is None:
                return False
            db.delete(item)
            return True
        
        if not self.db_manager.run(delete):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, 
                detail="Detection session not found"
            )
