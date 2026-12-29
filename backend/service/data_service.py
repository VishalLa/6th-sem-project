from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from database.session import DatabaseManager
from database.tables.run_data import FraudRingSummary, Transaction


class TenantDataService:
    """Read and manage tenant-owned transaction, ring, and chat data."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self.db_manager = db_manager

    @staticmethod
    def _value(value: Any) -> Any:
        if isinstance(value, Decimal):
            return float(value)
        if hasattr(value, "isoformat"):
            return value.isoformat()
        return value

    def list_transactions(self, tenant_id: str, limit: int, offset: int) -> dict[str, Any]:
        def load(db: Session) -> dict[str, Any]:
            base = select(Transaction).where(
                Transaction.tenant_user_id == tenant_id
            )
            total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
            records = db.scalars(
                base.order_by(
                    Transaction.timestamp.desc(), 
                    Transaction.id.desc()
                )
                .offset(offset).limit(limit)
            ).all()
            
            fields = (
                "transaction_id", "sender", "receiver", "amount", "timestamp",
                "sender_country", "receiver_country", "sender_kyc", "txn_method",
                "device_id", "sender_acct_age", "velocity_mins", "is_round_amount",
            )
            
            return {
                "total": int(total), "limit": limit, "offset": offset,
                "transactions": [
                    {field: self._value(getattr(row, field)) for field in fields}
                    for row in records
                ],
            }
        return self.db_manager.run(load)

    def list_fraud_rings(self, tenant_id: str, limit: int, offset: int) -> dict[str, Any]:
        def load(db: Session) -> dict[str, Any]:
            base = select(FraudRingSummary).where(
                FraudRingSummary.tenant_user_id == tenant_id
            )
            total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
            records = db.scalars(
                base.order_by(
                    FraudRingSummary.risk_score.desc(), 
                    FraudRingSummary.id.desc()
                )
                .offset(offset).limit(limit)
            ).all()
            
            fields = (
                "ring_id", "session_id", "pattern_type", "member_count", "risk_score",
                "risk_category", "member_accounts", "created_at",
            )
            
            return {
                "total": int(total), "limit": limit, "offset": offset,
                "fraud_rings": [
                    {field: self._value(getattr(row, field)) for field in fields}
                    for row in records
                ],
            }
        return self.db_manager.run(load)
