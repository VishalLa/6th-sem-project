from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any, Optional

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from pgvector.sqlalchemy import VECTOR

from ..base import Base, _uuid

if TYPE_CHECKING:
    from .user import User


class JSONStore(Base):
    """JSON files uploaded by a tenant."""

    __tablename__ = "json_store"

    id:             Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tenant_user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("user.user_id", ondelete="CASCADE"), nullable=False, index=True
    )
    filename:       Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    json_data:      Mapped[Any] = mapped_column(JSONB, nullable=False)
    uploaded_at:    Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)

    tenant:        Mapped[User] = relationship(back_populates="json_files")


class CSVFileStore(Base):
    """Original CSV upload stored for a tenant."""

    __tablename__ = "csv_file_store"

    id:             Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tenant_user_id: Mapped[str] = mapped_column(String(36), ForeignKey("user.user_id", ondelete="CASCADE"), nullable=False, index=True)
    filename:       Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    csv_data:       Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    uploaded_at:    Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)

    tenant:         Mapped[User] = relationship(back_populates="csv_files")
    document_chunks: Mapped[list[DocumentChunk]] = relationship(
        back_populates="uploaded_file", cascade="all, delete-orphan"
    )


class ChromaCollectionStore(Base):
    """Chroma collection reference and lifecycle metadata for a tenant.

    Chroma stores the collection's documents, embeddings, and metadata in its
    own persistence backend. This table only maps a tenant to its collection.
    """

    __tablename__ = "chroma_collection_store"

    id:             Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tenant_user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("user.user_id", ondelete="CASCADE"), nullable=False, unique=True, index=True
    )
    collection_name: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    last_updated:   Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False
    )

    tenant:         Mapped[User] = relationship(back_populates="chroma_collection")


class RAGSession(Base):
    """A tenant's RAG conversation, containing ordered question/answer messages."""

    __tablename__ = "rag_session"

    session_id:     Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    tenant_user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("user.user_id", ondelete="CASCADE"), nullable=False, index=True
    )
    title:          Mapped[Optional[str]] = mapped_column(String(255))
    created_at:     Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at:     Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False
    )

    tenant:         Mapped[User] = relationship(back_populates="rag_sessions")
    messages:       Mapped[list[RAGMessage]] = relationship(
        back_populates="session", cascade="all, delete-orphan", order_by="RAGMessage.id"
    )
    document_chunks: Mapped[list[DocumentChunk]] = relationship(
        back_populates="session", cascade="all, delete-orphan"
    )


class RAGMessage(Base):
    """One user question or assistant answer within a RAG session."""

    __tablename__ = "rag_message"
    __table_args__ = (
        CheckConstraint("role IN ('user', 'assistant')", name="ck_rag_message_role"),
    )

    id:             Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id:     Mapped[str] = mapped_column(
        String(36), ForeignKey("rag_session.session_id", ondelete="CASCADE"), nullable=False, index=True
    )
    role:           Mapped[str] = mapped_column(String(16), nullable=False)
    content:        Mapped[str] = mapped_column(Text, nullable=False)
    created_at:     Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)

    session:        Mapped[RAGSession] = relationship(back_populates="messages")


class DocumentChunk(Base):
    """A searchable file chunk and its embedding stored in PostgreSQL."""

    __tablename__ = "document_chunks"
    __table_args__ = (
        UniqueConstraint(
            "session_id", "source_chunk_id", name="uq_document_chunks_session_source"
        ),
        Index(
            "ix_document_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    id:              Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    session_id:      Mapped[str] = mapped_column(
        String(36),
        ForeignKey("rag_session.session_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    uploaded_file_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("csv_file_store.id", ondelete="CASCADE"), index=True
    )

    source_chunk_id: Mapped[str] = mapped_column(String(512), nullable=False)
    file_name:       Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    column_name:     Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    row_index:       Mapped[int] = mapped_column(Integer, nullable=False)
    chunk_index:     Mapped[int] = mapped_column(Integer, nullable=False)
    content:         Mapped[str] = mapped_column(Text, nullable=False)
    chunk_metadata:  Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)

    embedding_model: Mapped[str] = mapped_column(String(255), nullable=False)
    embedding:       Mapped[list[float]] = mapped_column(VECTOR(384), nullable=False)
    created_at:      Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, nullable=False, index=True
    )

    session:         Mapped[RAGSession] = relationship(back_populates="document_chunks")
    uploaded_file:   Mapped[Optional[CSVFileStore]] = relationship(
        back_populates="document_chunks"
    )
