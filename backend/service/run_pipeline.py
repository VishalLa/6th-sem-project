from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from io import StringIO
from pathlib import Path
from typing import Any, Optional

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from database.session import DatabaseManager
from database.tables.run_data import DetectionSession, FraudRingSummary, Transaction
from database.tables.storage import CSVFileStore
from graphs.build_graph import Graph, InvalidColumnsError
from graphs.engine import MainEngine

logger = logging.getLogger(__name__)


@dataclass
class ValidatedDetectionFile:
    filename: str
    content: bytes
    dataframe: pd.DataFrame


class Detect:
    """Validate a transaction CSV, run fraud detection, and persist its report."""

    def __init__(
        self,
        db_manager: DatabaseManager,
        *,
        max_upload_bytes: int = 50 * 1024 * 1024,
    ) -> None:
        if max_upload_bytes <= 0:
            raise ValueError("max_upload_bytes must be greater than zero")
        
        self.db_manager = db_manager
        self.max_upload_bytes = max_upload_bytes


    def file_validation(self, filename: str, content: bytes) -> ValidatedDetectionFile:
        """Validate serializable upload data before creating a detection session."""
        filename = (filename or "").replace("\\", "/").rsplit("/", 1)[-1][:255]
        if not filename:
            raise ValueError("A filename is required")
        if Path(filename).suffix.lower() != ".csv":
            raise ValueError("Only CSV files can be used for fraud detection")
        if not isinstance(content, bytes):
            raise TypeError("content must be bytes")
        if len(content) > self.max_upload_bytes:
            raise ValueError(
                f"Upload exceeds the {self.max_upload_bytes}-byte limit"
            )
        if not content:
            raise ValueError("The uploaded CSV file is empty")

        try:
            try:
                decoded = content.decode("utf-8-sig")
            except UnicodeDecodeError:
                decoded = content.decode("latin-1")
            dataframe = pd.read_csv(StringIO(decoded), sep=None, engine="python")
            if dataframe.empty:
                raise ValueError("The CSV contains no transaction rows")

            normalized_dataframe = Graph._normalize_columns(dataframe)
            required_values = normalized_dataframe[
                ["transaction_id", "sender", "receiver", "amount", "timestamp"]
            ]
            if required_values.isna().any().any():
                raise ValueError(
                    "CSV has missing or invalid sender, receiver, amount, or timestamp values"
                )
                
            return ValidatedDetectionFile(
                filename=filename, 
                content=content, 
                dataframe=normalized_dataframe
            )
        except (
            pd.errors.ParserError, pd.errors.EmptyDataError, UnicodeDecodeError, InvalidColumnsError
        ) as exc:
            raise ValueError(f"Invalid CSV file {filename!r}: {exc}") from exc
        except Exception as exc:
            if isinstance(exc, ValueError):
                raise
            raise ValueError(f"Invalid CSV file {filename!r}: {exc}") from exc


    @staticmethod
    def _json_safe(value: Any) -> Any:
        return json.loads(json.dumps(value, ensure_ascii=False, default=str))


    def _create_session(
        self, 
        tenant_id: str, 
        validated_file: ValidatedDetectionFile
    ) -> str:
        def create(db: Session) -> str:
            upload = CSVFileStore(
                tenant_user_id=tenant_id,
                filename=validated_file.filename,
                csv_data=validated_file.content,
            )
            db.add(upload)
            db.flush()

            detection_session = DetectionSession(
                tenant_user_id=tenant_id,
                uploaded_file_id=upload.id,
                source_filename=validated_file.filename,
                status="queued",
            )
            db.add(detection_session)
            db.flush()
            return detection_session.session_id

        logger.info(
            "Creating detection session tenant=%s filename=%s bytes=%d",
            tenant_id,
            validated_file.filename,
            len(validated_file.content),
        )
        session_id = self.db_manager.run(create)
        logger.info("Created detection session session=%s tenant=%s", session_id, tenant_id)
        return session_id


    def create_session(
        self, tenant_id: str, filename: str, content: bytes
    ) -> str:
        """Validate and persist an upload; return the ID to enqueue in Celery."""
        if not tenant_id or not tenant_id.strip():
            raise ValueError("tenant_id is required")
        validated_file = self.file_validation(filename, content)
        return self._create_session(tenant_id, validated_file)


    def _load_session_file(
        self, session_id: str, tenant_id: str
    ) -> tuple[str, bytes]:
        def load(db: Session) -> tuple[str, bytes]:
            detection_session = db.scalar(
                select(DetectionSession).where(
                    DetectionSession.session_id == session_id,
                    DetectionSession.tenant_user_id == tenant_id,
                )
            )
            if detection_session is None:
                raise ValueError("Detection session was not found for this tenant")
            if detection_session.uploaded_file_id is None:
                raise ValueError("Detection session has no uploaded file")
            upload = db.get(CSVFileStore, detection_session.uploaded_file_id)
            if upload is None:
                raise ValueError("Uploaded CSV file was not found")
            
            return upload.filename, upload.csv_data

        logger.info("Loading uploaded CSV session=%s tenant=%s", session_id, tenant_id)
        result = self.db_manager.run(load)
        logger.info(
            "Loaded uploaded CSV session=%s filename=%s bytes=%d",
            session_id,
            result[0],
            len(result[1]),
        )
        return result


    def _mark_processing(self, session_id: str, tenant_id: str) -> None:
        def update(db: Session) -> None:
            detection_session = db.scalar(
                select(DetectionSession).where(
                    DetectionSession.session_id == session_id,
                    DetectionSession.tenant_user_id == tenant_id,
                )
            )
            if detection_session is None:
                raise ValueError("Detection session was not found for this tenant")
            detection_session.status = "processing"
            detection_session.error_message = None

        logger.info("Updating session status session=%s status=processing", session_id)
        self.db_manager.run(update)
        logger.info("Updated session status session=%s status=processing", session_id)


    @staticmethod
    def _run_engine(
        dataframe: pd.DataFrame,
        cycle_length: int,
        ground_truth_labels: Optional[dict[str, Any]],
        compute_metrics: bool,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        graph = Graph(raw_dataframe=dataframe)
        engine = MainEngine(
            graph=graph,
            cycle_length=cycle_length,
            ground_truth_labels=ground_truth_labels,
        )
        report = engine.run_full_pipeline(compute_metrics=compute_metrics)
        summary = engine.summary_table(
            fraud_rings=report["fraud_rings"],
            account_scores=report["account_scores"],
        )
        summary_records = summary.to_dict(orient="records") if not summary.empty else []
        return report, summary_records


    def _save_results(
        self,
        session_id: str,
        tenant_id: str,
        report: dict[str, Any],
        dataframe: pd.DataFrame,
    ) -> None:
        safe_report = self._json_safe(report)

        def save(db: Session) -> None:
            detection_session = db.scalar(
                select(DetectionSession).where(
                    DetectionSession.session_id == session_id,
                    DetectionSession.tenant_user_id == tenant_id,
                )
            )
            if detection_session is None:
                raise ValueError("Detection session was not found for this tenant")

            detection_session.result_json = safe_report
            detection_session.status = "completed"
            detection_session.completed_at = datetime.utcnow()

            transaction_ids = [
                str(value)
                for value in dataframe["transaction_id"].tolist()
                if not pd.isna(value)
            ]
            if transaction_ids:
                db.query(Transaction).filter(
                    Transaction.tenant_user_id == tenant_id,
                    Transaction.transaction_id.in_(transaction_ids),
                ).delete(synchronize_session=False)

            transaction_rows = []
            for _, row in dataframe.iterrows():
                def optional_value(name: str) -> Any:
                    value = row[name]
                    if pd.isna(value):
                        return None
                    if hasattr(value, "to_pydatetime"):
                        return value.to_pydatetime()
                    return value

                sender_age = optional_value("sender_acct_age")
                transaction_rows.append(
                    Transaction(
                        tenant_user_id=tenant_id,
                        transaction_id=str(row["transaction_id"]),
                        sender=str(row["sender"]),
                        receiver=str(row["receiver"]),
                        amount=Decimal(str(row["amount"])),
                        timestamp=optional_value("timestamp"),
                        sender_country=optional_value("sender_country"),
                        receiver_country=optional_value("receiver_country"),
                        sender_kyc=optional_value("sender_kyc"),
                        txn_method=optional_value("txn_method"),
                        device_id=optional_value("device_id"),
                        sender_acct_age=int(sender_age) if sender_age is not None else None,
                        velocity_mins=optional_value("velocity_mins"),
                        is_round_amount=optional_value("is_round_amount"),
                    )
                )
            db.add_all(transaction_rows)

            db.query(FraudRingSummary).filter(
                FraudRingSummary.session_id == session_id
            ).delete(synchronize_session=False)

            for ring in report.get("fraud_rings", []):
                members = ring.get("member_accounts", [])
                risk_score = float(ring.get("risk_score", 0.0))
                risk_category = (
                    "Critical" if risk_score >= 85 else
                    "High" if risk_score >= 70 else
                    "Medium" if risk_score >= 50 else "Low"
                )
                db.add(FraudRingSummary(
                    tenant_user_id=tenant_id,
                    session_id=session_id,
                    ring_id=str(ring.get("ring_id", "unknown")),
                    pattern_type=str(ring.get("pattern_type", "unknown")),
                    member_count=len(members),
                    risk_score=risk_score,
                    risk_category=risk_category,
                    member_accounts=", ".join(str(member) for member in members),
                ))

        transaction_count = len(dataframe.index)
        ring_count = len(report.get("fraud_rings", []))
        logger.info(
            "Saving detection results session=%s transactions=%d fraud_rings=%d",
            session_id,
            transaction_count,
            ring_count,
        )
        self.db_manager.run(save)
        logger.info(
            "Saved detection results session=%s transactions=%d fraud_rings=%d",
            session_id,
            transaction_count,
            ring_count,
        )


    def _mark_failed(
        self, 
        session_id: str, 
        tenant_id: str, 
        error: Exception
    ) -> None:
        def update(db: Session) -> None:
            detection_session = db.scalar(
                select(DetectionSession).where(
                    DetectionSession.session_id == session_id,
                    DetectionSession.tenant_user_id == tenant_id,
                )
            )
            if detection_session is not None:
                detection_session.status = "failed"
                detection_session.error_message = str(error)[:4000]
                detection_session.completed_at = datetime.utcnow()

        logger.info("Marking detection session failed session=%s", session_id)
        self.db_manager.run(update)
        logger.info("Marked detection session failed session=%s", session_id)


    def run_detection(
        self,
        session_id: str,
        tenant_id: str,
        *,
        cycle_length: int = 6,
        ground_truth_labels: Optional[dict[str, Any]] = None,
        compute_metrics: bool = False,
    ) -> dict[str, Any]:
        if not tenant_id or not tenant_id.strip():
            raise ValueError("tenant_id is required")

        try:
            logger.info("Detection pipeline started session=%s", session_id)
            filename, content = self._load_session_file(session_id, tenant_id)
            logger.info("Validating stored CSV session=%s filename=%s", session_id, filename)
            validated_file = self.file_validation(filename, content)
            logger.info(
                "Validated stored CSV session=%s rows=%d columns=%d",
                session_id,
                len(validated_file.dataframe.index),
                len(validated_file.dataframe.columns),
            )
            
            self._mark_processing(session_id, tenant_id)
            logger.info("Running graph analysis session=%s", session_id)
            report, summary_records = self._run_engine(
                dataframe=validated_file.dataframe,
                cycle_length=cycle_length,
                ground_truth_labels=ground_truth_labels,
                compute_metrics=compute_metrics,
            )
            logger.info(
                "Graph analysis completed session=%s fraud_rings=%d summaries=%d",
                session_id,
                len(report.get("fraud_rings", [])),
                len(summary_records),
            )
            self._save_results(session_id, tenant_id, report, validated_file.dataframe)
            logger.info("Detection pipeline completed session=%s", session_id)
            
        except Exception as exc:
            try:
                self._mark_failed(session_id, tenant_id, exc)
            except Exception:
                logger.exception("Could not mark detection session failed session=%s", session_id)
            logger.exception("Detection run failed for session %s", session_id)
            raise

        return {
            "session_id": session_id,
            "source_filename": validated_file.filename,
            "status": "completed",
            "report": self._json_safe(report),
            "summary_records": self._json_safe(summary_records),
        }


    def run(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        """Synchronous Celery entry point; pass a detection session ID."""
        return self.run_detection(*args, **kwargs)
