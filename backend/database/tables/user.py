from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from shared.security import hash_password, verify_password

from ..base import Base, _uuid

if TYPE_CHECKING:
    from .run_data import DetectionSession, FraudRingSummary, Transaction
    from .storage import CSVFileStore, ChromaCollectionStore, JSONStore, RAGSession


class User(Base):
    __tablename__ = "user"
    
    user_id:       Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    
    email:         Mapped[Optional[str]] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(240), nullable=False)
    
    first_name:    Mapped[str] = mapped_column(String(36), nullable=False)
    last_name:     Mapped[Optional[str]] = mapped_column(String(36))
    phone_no:      Mapped[str] = mapped_column(String(15), nullable=False)

    transactions: Mapped[list[Transaction]] = relationship(back_populates="tenant", cascade="all, delete-orphan")
    fraud_rings:  Mapped[list[FraudRingSummary]] = relationship(back_populates="tenant", cascade="all, delete-orphan")
    detection_sessions: Mapped[list[DetectionSession]] = relationship(
        back_populates="tenant", cascade="all, delete-orphan"
    )
    json_files:   Mapped[list[JSONStore]] = relationship(back_populates="tenant", cascade="all, delete-orphan")
    csv_files:    Mapped[list[CSVFileStore]] = relationship(back_populates="tenant", cascade="all, delete-orphan")
    chroma_collection: Mapped[Optional[ChromaCollectionStore]] = relationship(
        back_populates="tenant", uselist=False, cascade="all, delete-orphan"
    )
    rag_sessions: Mapped[list[RAGSession]] = relationship(back_populates="tenant", cascade="all, delete-orphan")
    
    def __repr__(self):
        return f"<User {self.first_name + self.last_name if self.last_name is not None else ""}>"
    
    def __init__(
        self, 
        password: Optional[str] = None,
        *args,
        **kwargs
    ) -> None:
        super().__init__(*args, **kwargs)
        if password:
            self.set_password(password=password)
                
    def set_password(self, password: str) -> None:
        self.password_hash = hash_password(password)
    
    def check_password(self, password: str) -> bool:
        return verify_password(
            hashed_password=self.password_hash, 
            plain_password=password
        )
