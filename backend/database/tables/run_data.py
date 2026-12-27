from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Optional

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
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..base import Base

if TYPE_CHECKING:
    from .user import User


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

    pattern_type:   Mapped[str] = mapped_column(String(100), nullable=False)
    member_count:   Mapped[int] = mapped_column(Integer, nullable=False)
    risk_score:     Mapped[float] = mapped_column(Float, nullable=False)
    risk_category:  Mapped[str] = mapped_column(String(20), nullable=False)
    member_accounts: Mapped[str] = mapped_column(Text, nullable=False)
    created_at:     Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)

    tenant: Mapped[User] = relationship(back_populates="fraud_rings")
