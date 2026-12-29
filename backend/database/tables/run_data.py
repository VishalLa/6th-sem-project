from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..base import Base, _uuid

if TYPE_CHECKING:
    from .storage import CSVFileStore
    from .user import User


class DetectionSession(Base):
    """One fraud detection run for an uploaded transaction file."""

    __tablename__ = "detection_session"

    session_id:      Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    tenant_user_id:  Mapped[str] = mapped_column(
        String(36), ForeignKey("user.user_id", ondelete="CASCADE"), nullable=False, index=True
    )
    uploaded_file_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("csv_file_store.id", ondelete="SET NULL"), index=True
    )
    source_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    status:          Mapped[str] = mapped_column(String(20), nullable=False, default="processing", index=True)
    result_json:     Mapped[Optional[dict[str, Any]]] = mapped_column(JSONB, nullable=True)
    error_message:   Mapped[Optional[str]] = mapped_column(Text)
    created_at:      Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)
    completed_at:    Mapped[Optional[datetime]] = mapped_column(DateTime)

    tenant:          Mapped[User] = relationship(back_populates="detection_sessions")
    uploaded_file:   Mapped[Optional[CSVFileStore]] = relationship()
    fraud_rings:     Mapped[list[FraudRingSummary]] = relationship(
        back_populates="session", cascade="all, delete-orphan"
    )


class Transaction(Base):
    """Raw transaction data uploaded and analyzed for a tenant."""

    __tablename__ = "transactions"

    id:             Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tenant_user_id: Mapped[str] = mapped_column(String(36), ForeignKey("user.user_id", ondelete="CASCADE"), nullable=False, index=True)

    transaction_id: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    sender:         Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    receiver:       Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    amount:         Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False)
    timestamp:      Mapped[datetime] = mapped_column(DateTime, nullable=False)

    sender_country: Mapped[Optional[str]] = mapped_column(String(3))
    receiver_country: Mapped[Optional[str]] = mapped_column(String(3))
    sender_kyc:     Mapped[Optional[str]] = mapped_column(String(50))
    txn_method:     Mapped[Optional[str]] = mapped_column(String(50))
    device_id:      Mapped[Optional[str]] = mapped_column(String(255))

    sender_acct_age: Mapped[Optional[int]] = mapped_column(Integer)
    velocity_mins:  Mapped[Optional[float]] = mapped_column(Float)
    is_round_amount: Mapped[Optional[bool]] = mapped_column(Boolean)

    tenant:         Mapped[User] = relationship(back_populates="transactions")


class FraudRingSummary(Base):
    """Detected fraud-ring output associated with the tenant that uploaded it."""

    __tablename__ = "fraud_rings_summary"

    id:             Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ring_id:        Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    tenant_user_id: Mapped[str] = mapped_column(String(36), ForeignKey("user.user_id", ondelete="CASCADE"), nullable=False, index=True)
    session_id:     Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("detection_session.session_id", ondelete="CASCADE"), index=True
    )

    pattern_type:   Mapped[str] = mapped_column(String(100), nullable=False)
    member_count:   Mapped[int] = mapped_column(Integer, nullable=False)
    risk_score:     Mapped[float] = mapped_column(Float, nullable=False)
    risk_category:  Mapped[str] = mapped_column(String(20), nullable=False)
    member_accounts: Mapped[str] = mapped_column(Text, nullable=False)
    created_at:     Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)

    tenant: Mapped[User] = relationship(back_populates="fraud_rings")
    session: Mapped[Optional[DetectionSession]] = relationship(back_populates="fraud_rings")
