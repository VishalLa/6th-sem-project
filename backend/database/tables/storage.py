from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any, Optional

from sqlalchemy import DateTime, ForeignKey, Integer, LargeBinary, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..base import Base

if TYPE_CHECKING:
    from .user import User


class JSONStore(Base):
    """JSON files uploaded by a tenant."""

    __tablename__ = "json_store"

    id:             Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tenant_user_id: Mapped[str] = mapped_column(String(36), ForeignKey("user.user_id", ondelete="CASCADE"), nullable=False, index=True)
    filename:       Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    json_data:      Mapped[Any] = mapped_column(JSONB, nullable=False)
    uploaded_at:    Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)

    tenant:        Mapped[User] = relationship(back_populates="json_files")


class FaissIndexStore(Base):
    """FAISS index data and metadata stored for a tenant."""

    __tablename__ = "faiss_index_store"

    id:             Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tenant_user_id: Mapped[str] = mapped_column(String(36), ForeignKey("user.user_id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    documents:      Mapped[Optional[Any]] = mapped_column(JSONB)
    faiss_index:    Mapped[Optional[bytes]] = mapped_column(LargeBinary)
    metadata_pkl:   Mapped[Optional[bytes]] = mapped_column(LargeBinary)
    last_updated:   Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    tenant:         Mapped[User] = relationship(back_populates="faiss_store")
