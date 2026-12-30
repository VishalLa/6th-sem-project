from __future__ import annotations

import hashlib
import json
import logging
import math
from datetime import datetime
from typing import Any, Optional, Sequence

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.cache import get_cache
from config import getVectorSettings
from database.session import DatabaseManager
from database.tables.storage import DocumentChunk, RAGSession
from service.chatbot_service.embedding import CPUEmbeddings, get_embeddings

logger = logging.getLogger(__name__)

_INDEX_SESSION_TITLE = "__tenant_vector_index__"


class VectorStore:

    def __init__(
        self,
        db_manager: Optional[DatabaseManager] = None,
        embeddings: Optional[CPUEmbeddings] = None,
    ) -> None:
        self.db_manager = db_manager
        self.config = getVectorSettings()
        self.embeddings = embeddings or get_embeddings()


    def _require_db(self) -> DatabaseManager:
        if self.db_manager is None:
            raise RuntimeError("PostgresVectorStore requires a DatabaseManager")
        return self.db_manager


    @staticmethod
    def _source_chunk_id(item: dict[str, Any], position: int) -> str:
        identity = {
            "source_id": item.get("source_id", ""),
            "source": item.get("source", item.get("file_name", "file")),
            "column": item.get("column_name", item.get("columns", "document")),
            "row"   : item.get("row_index", item.get("row_number", item.get("record_number", position))),
            "chunk" : item.get("chunk_index", item.get("chunk_number", position)),
        }
        serialized = json.dumps(identity, sort_keys=True, ensure_ascii=False, default=str)
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


    def _embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        
        vectors = self.embeddings.embed_documents(list(texts))
        if len(vectors) != len(texts):
            raise ValueError("Embedding model returned a different number of vectors than documents")

        dimension = self.config.EMBEDDING_DIMENSION
        normalized: list[list[float]] = []
        for vector in vectors:
            if len(vector) != dimension:
                raise ValueError(
                    f"Embedding model '{self.config.MODEL_NAME}' returned {len(vector)} dimensions; "
                    f"the pgvector column expects {dimension}"
                )
            
            values = [float(value) for value in vector]
            if not all(math.isfinite(value) for value in values):
                raise ValueError("Embedding vectors must contain only finite values")
            
            norm = math.sqrt(sum(value * value for value in values))
            if norm == 0:
                raise ValueError("Embedding vectors must not be zero vectors")
            
            normalized.append([value / norm for value in values])
        return normalized


    def _get_or_create_index_session(self, db: Session, tenant_id: str) -> RAGSession:
        rag_session = db.scalar(
            select(RAGSession)
            .where(
                RAGSession.tenant_user_id == tenant_id,
                RAGSession.title == _INDEX_SESSION_TITLE,
            )
            .order_by(RAGSession.created_at)
            .limit(1)
        )
        if rag_session is None:
            rag_session = RAGSession(
                tenant_user_id=tenant_id,
                title=_INDEX_SESSION_TITLE,
            )
            db.add(rag_session)
            db.flush()
        return rag_session


    def add_documents(
        self,
        tenant_id: str,
        documents: list[str],
        document_type: str = "document",
        metadata: Optional[list[dict[str, Any]]] = None,
        embeddings: Optional[list[list[float]]] = None,
        uploaded_file_id: Optional[int] = None,
    ) -> dict[str, Any]:
        """Embed and upsert chunks for a tenant into PostgreSQL."""
        if not tenant_id or not tenant_id.strip():
            raise ValueError("tenant_id is required")
        if not documents:
            return {
                "status": "skipped", 
                "reason": "empty_input", 
                "documents_added": 0
            }

        if metadata is None:
            metadata = [{} for _ in documents]
            
        if len(metadata) != len(documents):
            raise ValueError("documents and metadata must have the same length")
        
        logger.info(
            "Preparing document embeddings tenant=%s document_type=%s chunks=%d",
            tenant_id,
            document_type,
            len(documents),
        )
        vectors = (
            self._embed_documents(documents)
            if embeddings is None
            else self._validate_embeddings(embeddings, len(documents))
        )
        logger.info(
            "Document embeddings ready tenant=%s document_type=%s chunks=%d",
            tenant_id,
            document_type,
            len(vectors),
        )

        now = datetime.utcnow()

        def save(db: Session) -> dict[str, Any]:
            rag_session = self._get_or_create_index_session(db, tenant_id)
            for position, (content, item, vector) in enumerate(
                zip(documents, metadata, vectors, strict=True)
            ):
                chunk_metadata = {
                    **item,
                    "document_type": item.get("document_type", document_type),
                }
                # JSONB cannot store arbitrary Python or pandas values.
                chunk_metadata = json.loads(
                    json.dumps(chunk_metadata, ensure_ascii=False, default=str)
                )
                source_name = str(
                    item.get("file_name") or item.get("source") or "document"
                )[:255]
                column_value = item.get("column_name", item.get("columns", "document"))
                if isinstance(column_value, (list, tuple)):
                    column_value = ",".join(str(value) for value in column_value)
                
                column_name = str(column_value or "document")[:255]
                row_index = item.get(
                    "row_index", item.get("row_number", item.get("record_number", position))
                )
                chunk_index = item.get("chunk_index", item.get("chunk_number", position))
                source_chunk_id = self._source_chunk_id(item, position)

                chunk = db.scalar(
                    select(DocumentChunk).where(
                        DocumentChunk.session_id == rag_session.session_id,
                        DocumentChunk.source_chunk_id == source_chunk_id,
                    )
                )
                if chunk is None:
                    chunk = DocumentChunk(
                        session_id=rag_session.session_id,
                        source_chunk_id=source_chunk_id,
                    )
                    db.add(chunk)

                chunk.uploaded_file_id = uploaded_file_id or item.get("uploaded_file_id")
                chunk.file_name = source_name
                chunk.column_name = column_name
                chunk.row_index = int(row_index)
                chunk.chunk_index = int(chunk_index)
                chunk.content = content
                chunk.chunk_metadata = chunk_metadata
                chunk.embedding_model = self.config.MODEL_NAME
                chunk.embedding = vector
                chunk.created_at = now

            db.flush()
            total = db.scalar(
                select(func.count(DocumentChunk.id)).where(
                    DocumentChunk.session_id == rag_session.session_id
                )
            ) or 0
            return {
                "status": "success",
                "tenant_id": tenant_id,
                "document_type": document_type,
                "documents_added": len(documents),
                "total_documents": int(total),
                "dimension": self.config.EMBEDDING_DIMENSION,
            }

        logger.info(
            "Persisting document chunks tenant=%s document_type=%s chunks=%d",
            tenant_id,
            document_type,
            len(documents),
        )
        result = self._require_db().run(save)
        logger.info(
            "Persisted document chunks tenant=%s document_type=%s added=%d total=%d",
            tenant_id,
            document_type,
            result["documents_added"],
            result["total_documents"],
        )
        self.invalidate_index_cache(tenant_id)
        return result


    def _validate_embeddings(
        self, 
        embeddings: list[list[float]], 
        expected_count: int
    ) -> list[list[float]]:
        if len(embeddings) != expected_count:
            raise ValueError("embeddings and documents must have the same length")
        
        dimension = self.config.EMBEDDING_DIMENSION
        vectors: list[list[float]] = []
        for vector in embeddings:
            if len(vector) != dimension:
                raise ValueError(
                    f"Embedding dimension {len(vector)} does not match pgvector dimension {dimension}"
                )
            
            values = [float(value) for value in vector]
            if not all(math.isfinite(value) for value in values):
                raise ValueError("Embedding vectors must contain only finite values")
            
            norm = math.sqrt(sum(value * value for value in values))
            if norm == 0:
                raise ValueError("Embedding vectors must not be zero vectors")
            
            vectors.append([value / norm for value in values])
        return vectors


    def search(
        self,
        tenant_id: str,
        query_embedding: Optional[list[float]] = None,
        k: int = 10,
        filter_by: Optional[dict[str, Any]] = None,
        *,
        query: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """Return nearest tenant chunks ordered by cosine distance."""
        if k <= 0:
            return []
        
        if query_embedding is None:
            if query is None:
                raise ValueError("query or query_embedding is required")
            query_embedding = self._embed_documents([query])[0]
        else:
            query_embedding = self._validate_embeddings([query_embedding], 1)[0]

        def retrieve(db: Session) -> list[dict[str, Any]]:
            rag_session = db.scalar(
                select(RAGSession).where(
                    RAGSession.tenant_user_id == tenant_id,
                    RAGSession.title == _INDEX_SESSION_TITLE,
                )
            )
            if rag_session is None:
                return []

            distance = DocumentChunk.embedding.cosine_distance(query_embedding)
            statement = select(DocumentChunk, distance.label("distance")).where(
                DocumentChunk.session_id == rag_session.session_id
            )
            for key, value in (filter_by or {}).items():
                if key == "file_name":
                    statement = statement.where(DocumentChunk.file_name == str(value))
                elif key == "column_name":
                    statement = statement.where(DocumentChunk.column_name == str(value))
                elif key == "row_index":
                    statement = statement.where(DocumentChunk.row_index == int(value))
                elif key == "chunk_index":
                    statement = statement.where(DocumentChunk.chunk_index == int(value))
                else:
                    statement = statement.where(DocumentChunk.chunk_metadata[key].astext == str(value))

            rows = db.execute(statement.order_by(distance).limit(k)).all()
            results: list[dict[str, Any]] = []
            
            for chunk, chunk_distance in rows:
                distance_value = float(chunk_distance)
                results.append({
                    "document": chunk.content,
                    "score": 1.0 - distance_value,
                    "distance": distance_value,
                    "metadata": {
                        **(chunk.chunk_metadata or {}),
                        "file_name": chunk.file_name,
                        "column_name": chunk.column_name,
                        "row_index": chunk.row_index,
                        "chunk_index": chunk.chunk_index,
                        "source_chunk_id": chunk.source_chunk_id,
                    },
                })
            return results

        return self._require_db().run(retrieve)


    def get_index_stats(self, tenant_id: str) -> Optional[dict[str, Any]]:
        def get_stats(db: Session) -> Optional[dict[str, Any]]:
            rag_session = db.scalar(
                select(RAGSession).where(
                    RAGSession.tenant_user_id == tenant_id,
                    RAGSession.title == _INDEX_SESSION_TITLE,
                )
            )
            if rag_session is None:
                return None

            chunks = db.execute(
                select(
                    DocumentChunk.file_name,
                    DocumentChunk.chunk_metadata,
                    DocumentChunk.created_at,
                ).where(DocumentChunk.session_id == rag_session.session_id)
            ).all()
            if not chunks:
                return None

            document_types: dict[str, int] = {}
            for file_name, chunk_metadata, _ in chunks:
                kind = str((chunk_metadata or {}).get("document_type", "document"))
                document_types[kind] = document_types.get(kind, 0) + 1
            
            timestamps = [created_at for _, _, created_at in chunks]
            
            return {
                "tenant_id": tenant_id,
                "total_documents": len(chunks),
                "dimension": self.config.EMBEDDING_DIMENSION,
                "total_uploads": len({file_name for file_name, _, _ in chunks}),
                "created_at": min(timestamps).isoformat(),
                "last_updated": max(timestamps).isoformat(),
                "documents_by_type": document_types,
            }

        return self._require_db().run(get_stats)


    def invalidate_index_cache(self, tenant_id: str) -> None:
        tenant_scope = hashlib.sha256(tenant_id.encode("utf-8")).hexdigest()
        get_cache().results.clear_prefix(f"{tenant_scope}:")
    

    def delete_index(self, tenant_id: str) -> bool:
        def delete(db: Session) -> bool:
            rag_session = db.scalar(
                select(RAGSession).where(
                    RAGSession.tenant_user_id == tenant_id,
                    RAGSession.title == _INDEX_SESSION_TITLE,
                )
            )
            if rag_session is None:
                return False
            deleted = db.query(DocumentChunk).filter(
                DocumentChunk.session_id == rag_session.session_id
            ).delete(synchronize_session=False)
            return bool(deleted)

        existed = self._require_db().run(delete)
        self.invalidate_index_cache(tenant_id)
        return existed
