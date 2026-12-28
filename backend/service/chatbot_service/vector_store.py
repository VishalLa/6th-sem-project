from __future__ import annotations

import hashlib
import json
import logging
import threading
from datetime import datetime, timezone
from typing import Any, Optional

import faiss
import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.cache import get_cache
from database.session import DatabaseManager
from database.tables.storage import FaissIndexStore

logger = logging.getLogger(__name__)


class FAISSVectorStore:
    """Tenant scoped FAISS storage persisted in SQL and cached in Redis."""

    def __init__(self, db_manager: Optional[DatabaseManager] = None) -> None:
        self.db_manager = db_manager
        
        self._faiss_cache = get_cache().faiss
        self._index_cache: dict[str, dict[str, Any]] = {}
        self._lock = threading.RLock()

    def _create_index(self, dimension: int) -> faiss.Index:
        if dimension <= 0:
            raise ValueError("Embedding dimension must be greater than zero")
        logger.info("Created new FAISS index with dimension %d", dimension)
        return faiss.IndexFlatIP(dimension)

    @staticmethod
    def _tenant_cache_key(tenant_id: str) -> str:
        # Hash tenant IDs so Redis keys do not reveal identifying information.
        return hashlib.sha256(tenant_id.encode("utf-8")).hexdigest()

    def _index_key(self, tenant_id: str) -> str:
        return f"{self._tenant_cache_key(tenant_id)}:index"

    def _state_key(self, tenant_id: str) -> str:
        return f"{self._tenant_cache_key(tenant_id)}:state"

    def _invalidate_tenant_results(self, tenant_id: str) -> None:
        get_cache().results.clear_prefix(f"{self._tenant_cache_key(tenant_id)}:")


    def get_cached_index(self, tenant_id: str) -> Optional[faiss.Index]:
        payload = self._faiss_cache.get_bytes(self._index_key(tenant_id))
        if payload is None:
            return None
        try:
            return faiss.deserialize_index(np.frombuffer(payload, dtype=np.uint8).copy())
        except Exception:
            logger.warning("Ignoring invalid cached FAISS index", exc_info=True)
            self._faiss_cache.delete(self._index_key(tenant_id))
            self._faiss_cache.delete(self._state_key(tenant_id))
            return None


    def cache_index(self, tenant_id: str, index: faiss.Index) -> bool:
        serialized = faiss.serialize_index(index)
        return self._faiss_cache.set_bytes(
            self._index_key(tenant_id), serialized.tobytes()
        )


    def invalidate_index_cache(self, tenant_id: str) -> None:
        self._faiss_cache.delete(self._index_key(tenant_id))
        self._faiss_cache.delete(self._state_key(tenant_id))
        self._index_cache.pop(tenant_id, None)


    def _cache_index_data(self, tenant_id: str, index_data: dict[str, Any]) -> None:
        self.cache_index(tenant_id, index_data["index"])
        self._faiss_cache.set_json(
            self._state_key(tenant_id),
            {
                "metadata": index_data["metadata"],
                "documents": index_data["documents"],
            },
        )


    def _load_index(self, tenant_id: str) -> Optional[dict[str, Any]]:
        """Load index state from process cache, Redis, then the database."""
        if self.db_manager is None:
            local = self._index_cache.get(tenant_id)
            if local is not None:
                return local

        index = self.get_cached_index(tenant_id)
        state = self._faiss_cache.get_json(self._state_key(tenant_id))
        if index is not None and isinstance(state, dict):
            documents = state.get("documents")
            metadata = state.get("metadata")
            index_data = {
                "index": index,
                "metadata": metadata,
                "documents": documents,
            }
            if (
                isinstance(metadata, dict)
                and isinstance(documents, list)
                and len(documents) == index.ntotal
            ):
                if self.db_manager is None:
                    self._index_cache[tenant_id] = index_data
                return index_data

        if self.db_manager is None:
            return None

        def load(session: Session):
            row = session.scalar(
                select(FaissIndexStore).where(
                    FaissIndexStore.tenant_user_id == tenant_id
                )
            )
            if row is None or row.faiss_index is None:
                return None
            return row.faiss_index, row.metadata_pkl, row.documents

        stored = self.db_manager.run(load)
        if stored is None:
            return None

        index_bytes, metadata_bytes, documents = stored
        try:
            index = faiss.deserialize_index(
                np.frombuffer(index_bytes, dtype=np.uint8).copy()
            )
        except Exception as exc:
            logger.exception("Could not deserialize FAISS index for tenant %s", tenant_id)
            raise ValueError("Stored FAISS index is invalid") from exc

        metadata: dict[str, Any] = {}
        if metadata_bytes:
            try:
                metadata = json.loads(metadata_bytes)
            except (UnicodeDecodeError, json.JSONDecodeError):
                logger.warning(
                    "Legacy FAISS metadata format for tenant %s; using fallback metadata",
                    tenant_id,
                )

        documents = list(documents or [])
        if len(documents) != index.ntotal:
            raise ValueError(
                f"Stored FAISS index/document count mismatch for tenant {tenant_id}"
            )

        document_metadata = metadata.get("document_metadata")
        if not isinstance(document_metadata, list) or len(document_metadata) != index.ntotal:
            document_metadata = [
                {"index": i, "document_type": "unknown"}
                for i in range(index.ntotal)
            ]

        metadata.setdefault("tenant_id", tenant_id)
        metadata.setdefault("created_at", datetime.now(timezone.utc).isoformat())
        metadata.setdefault("dimension", index.d)
        metadata.setdefault("total_uploads", 0)
        metadata["total_documents"] = index.ntotal
        metadata["document_metadata"] = document_metadata

        index_data = {"index": index, "metadata": metadata, "documents": documents}
        self._cache_index_data(tenant_id, index_data)
        return index_data


    def _save_index(
        self,
        tenant_id: str,
        index: faiss.Index,
        metadata: dict[str, Any],
        documents: list[str],
    ) -> None:
        index_bytes = faiss.serialize_index(index).tobytes()
        metadata_bytes = json.dumps(
            metadata, ensure_ascii=False, separators=(",", ":"), default=str
        ).encode("utf-8")

        if self.db_manager is not None:
            
            def save(session: Session) -> None:
                row = session.scalar(
                    select(FaissIndexStore).where(
                        FaissIndexStore.tenant_user_id == tenant_id
                    )
                )
                if row is None:
                    row = FaissIndexStore(tenant_user_id=tenant_id)
                    session.add(row)
                row.documents = documents
                row.faiss_index = index_bytes
                row.metadata_pkl = metadata_bytes

            self.db_manager.run(save)

        self._faiss_cache.set_bytes(self._index_key(tenant_id), index_bytes)
        self._faiss_cache.set_json(
            self._state_key(tenant_id),
            {"metadata": metadata, "documents": documents},
        )
        if self.db_manager is None:
            self._index_cache[tenant_id] = {
                "index": index,
                "metadata": metadata,
                "documents": documents,
            }


    def add_documents(
        self,
        tenant_id: str,
        embeddings: list[list[float]],
        documents: list[str],
        metadata: list[dict[str, Any]],
        document_type: str,
    ) -> dict[str, Any]:
        if not embeddings and not documents and not metadata:
            logger.info("No documents to add for tenant %s", tenant_id)
            return {
                "status": "skipped", 
                "reason": "empty_input"
            }
        if not (len(embeddings) == len(documents) == len(metadata)):
            raise ValueError("embeddings, documents, and metadata must have the same length")
        if not embeddings:
            return {
                "status": "skipped", 
                "reason": "empty_input"
            }

        vectors = np.asarray(embeddings, dtype=np.float32)
        if vectors.ndim != 2 or not np.isfinite(vectors).all():
            raise ValueError("Embeddings must be a finite two-dimensional array")
        
        dimension = int(vectors.shape[1])
        if dimension <= 0:
            raise ValueError("Embedding vectors must not be empty")
        faiss.normalize_L2(vectors)

        with self._lock:
            index_data = self._load_index(tenant_id)
            if index_data is None:
                index_data = {
                    "index": self._create_index(dimension),
                    "metadata": {
                        "tenant_id": tenant_id,
                        "created_at": datetime.now(timezone.utc).isoformat(),
                        "dimension": dimension,
                        "total_uploads": 0,
                        "document_metadata": [],
                    },
                    "documents": [],
                }
            elif index_data["index"].d != dimension:
                raise ValueError(
                    f"Embedding dimension {dimension} does not match existing index "
                    f"dimension {index_data['index'].d}"
                )

            start_index = int(index_data["index"].ntotal)
            index_data["index"].add(vectors)
            index_data["documents"].extend(documents)
            added_at = datetime.now(timezone.utc).isoformat()
            index_data["metadata"]["document_metadata"].extend(
                {
                    **item,
                    "index": start_index + i,
                    "document_type": document_type,
                    "added_at": added_at,
                }
                for i, item in enumerate(metadata)
            )
            index_data["metadata"]["total_uploads"] = (
                int(index_data["metadata"].get("total_uploads", 0)) + 1
            )
            index_data["metadata"]["last_updated"] = added_at
            index_data["metadata"]["total_documents"] = int(index_data["index"].ntotal)

            self._save_index(
                tenant_id,
                index_data["index"],
                index_data["metadata"],
                index_data["documents"],
            )
            self._invalidate_tenant_results(tenant_id)
            return {
                "status": "success",
                "tenant_id": tenant_id,
                "document_type": document_type,
                "documents_added": len(documents),
                "total_documents": int(index_data["index"].ntotal),
                "upload_number": index_data["metadata"]["total_uploads"],
                "dimension": dimension,
            }

    def search(
        self,
        tenant_id: str,
        query_embedding: list[float],
        k: int = 10,
        filter_by: Optional[dict[str, Any]] = None,
    ) -> list[dict[str, Any]]:
        if k <= 0:
            return []
        index_data = self._load_index(tenant_id)
        if index_data is None or index_data["index"].ntotal == 0:
            logger.info("No FAISS index found for tenant %s", tenant_id)
            return []

        query = np.asarray([query_embedding], dtype=np.float32)
        if query.ndim != 2 or query.shape[1] != index_data["index"].d:
            raise ValueError("Query embedding dimension does not match the FAISS index")
        if not np.isfinite(query).all():
            raise ValueError("Query embedding must contain only finite values")
        faiss.normalize_L2(query)

        distances, indices = index_data["index"].search(
            query, int(index_data["index"].ntotal)
        )
        results: list[dict[str, Any]] = []
        document_metadata = index_data["metadata"].get("document_metadata", [])
        
        for position, score in zip(indices[0], distances[0]):
            index = int(position)
            if index < 0:
                continue
            
            item_metadata = (
                document_metadata[index]
                if index < len(document_metadata)
                else {
                    "index": index, 
                    "document_type": "unknown"
                }
            )
            if filter_by and any(
                item_metadata.get(key) != value for key, value in filter_by.items()
            ):
                continue
            
            results.append(
                {
                    "document": index_data["documents"][index],
                    "score": float(score),
                    "metadata": item_metadata,
                }
            )
            if len(results) >= k:
                break

        logger.info(
            "FAISS search for tenant %s returned %d of requested %d results",
            tenant_id,
            len(results),
            k,
        )
        return results


    def get_index_stats(self, tenant_id: str) -> Optional[dict[str, Any]]:
        index_data = self._load_index(tenant_id)
        if index_data is None:
            return None

        metadata = index_data["metadata"]
        document_types: dict[str, int] = {}
        for item in metadata.get("document_metadata", []):
            document_type = item.get("document_type", "unknown")
            document_types[document_type] = document_types.get(document_type, 0) + 1

        return {
            "tenant_id": tenant_id,
            "total_documents": int(index_data["index"].ntotal),
            "dimension": int(index_data["index"].d),
            "total_uploads": int(metadata.get("total_uploads", 0)),
            "created_at": metadata.get("created_at"),
            "last_updated": metadata.get("last_updated"),
            "documents_by_type": document_types,
        }


    def delete_index(self, tenant_id: str) -> bool:
        with self._lock:
            existed = tenant_id in self._index_cache
            
            if self.db_manager is not None:
                def delete(session: Session) -> bool:
                    row = session.scalar(
                        select(FaissIndexStore).where(
                            FaissIndexStore.tenant_user_id == tenant_id
                        )
                    )
                    if row is None:
                        return False
                    session.delete(row)
                    return True

                existed = self.db_manager.run(delete) or existed

            self.invalidate_index_cache(tenant_id)
            self._invalidate_tenant_results(tenant_id)
            return existed
