from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
from pathlib import Path
from typing import Any, Optional, TYPE_CHECKING

import pandas as pd
if TYPE_CHECKING:
    from fastapi import UploadFile

from database.session import DatabaseManager
from service.chatbot_service.embedding import CPUEmbeddings, get_embeddings
from service.chatbot_service.vector_store import FAISSVectorStore

logger = logging.getLogger(__name__)


class DataIngestionService:
    """Prepare tenant documents, embed them, and add them to the RAG index.

    This service only handles document ingestion. It does not run fraud analysis
    or generate chatbot responses.
    """

    SUPPORTED_SUFFIXES = {".csv", ".json", ".jsonl", ".txt", ".md", ".markdown"}

    def __init__(
        self,
        db_manager: Optional[DatabaseManager] = None,
        embeddings: Optional[CPUEmbeddings] = None,
        vector_store: Optional[FAISSVectorStore] = None,
        *,
        chunk_size: int = 1200,
        chunk_overlap: int = 150,
        embedding_batch_size: int = 64,
        max_upload_bytes: int = 50 * 1024 * 1024,
    ) -> None:
        if chunk_size <= 0:
            raise ValueError("chunk_size must be greater than zero")
        if chunk_overlap < 0 or chunk_overlap >= chunk_size:
            raise ValueError("chunk_overlap must be >= 0 and smaller than chunk_size")
        if embedding_batch_size <= 0:
            raise ValueError("embedding_batch_size must be greater than zero")
        if max_upload_bytes <= 0:
            raise ValueError("max_upload_bytes must be greater than zero")

        self.embeddings = embeddings or get_embeddings()
        self.vector_store = vector_store or FAISSVectorStore(db_manager)
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap
        self.embedding_batch_size = embedding_batch_size
        self.max_upload_bytes = max_upload_bytes

    @staticmethod
    def _is_missing(value: Any) -> bool:
        if value is None:
            return True
        try:
            missing = pd.isna(value)
            return bool(missing) if not hasattr(missing, "__len__") else False
        except (TypeError, ValueError):
            return False

    @classmethod
    def _value_text(cls, value: Any) -> str:
        if cls._is_missing(value):
            return ""
        if isinstance(value, (dict, list, tuple)):
            return json.dumps(value, ensure_ascii=False, default=str, sort_keys=True)
        if hasattr(value, "isoformat"):
            try:
                return value.isoformat()
            except (TypeError, ValueError):
                pass
        return str(value).strip()


    def _split_text(self, text: str) -> list[tuple[str, int, int]]:
        """Split text on whitespace near the target size and retain offsets."""
        text = text.strip()
        if not text:
            return []

        chunks: list[tuple[str, int, int]] = []
        start = 0
        length = len(text)
        while start < length:
            end = min(start + self.chunk_size, length)
            if end < length:
                boundary = text.rfind(" ", start + self.chunk_size // 2, end)
                if boundary > start:
                    end = boundary
            chunk = text[start:end].strip()
            if chunk:
                chunks.append((chunk, start, end))
            if end >= length:
                break
            next_start = max(start + 1, end - self.chunk_overlap)
            while next_start < length and text[next_start].isspace():
                next_start += 1
            start = next_start
        return chunks


    def _dataframe_chunks(
        self,
        dataframe: pd.DataFrame,
        *,
        source_name: str,
        document_type: str,
        text_columns: Optional[list[str]] = None,
        source_metadata: Optional[dict[str, Any]] = None,
    ) -> tuple[list[str], list[dict[str, Any]]]:
        if dataframe.empty:
            return [], []

        columns = text_columns if text_columns is not None else list(dataframe.columns)
        missing_columns = [column for column in columns if column not in dataframe.columns]
        if missing_columns:
            raise ValueError(f"Unknown text columns: {', '.join(missing_columns)}")

        docs: list[str] = []
        metadata: list[dict[str, Any]] = []
        common_metadata = source_metadata or {}

        for row_number, (_, row) in enumerate(dataframe.iterrows(), start=1):
            fields = []
            row_values: dict[str, str] = {}
            for column in columns:
                value = self._value_text(row[column])
                if value:
                    fields.append(f"{column}: {value}")
                    row_values[str(column)] = value
            if not fields:
                continue

            text = "\n".join(fields)
            for chunk_number, (chunk, start, end) in enumerate(self._split_text(text)):
                docs.append(chunk)
                metadata.append({
                    **common_metadata,
                    "source": source_name,
                    "document_type": document_type,
                    "row_number": row_number,
                    "chunk_number": chunk_number,
                    "char_start": start,
                    "char_end": end,
                    "columns": list(row_values),
                })
        return docs, metadata


    def _json_records(self, value: Any) -> list[Any]:
        if isinstance(value, list):
            return value
        if isinstance(value, dict):
            # Treat a top-level list of records as separate retrievable documents.
            for nested in value.values():
                if isinstance(nested, list) and nested and all(
                    isinstance(item, dict) for item in nested
                ):
                    return nested
            return [value]
        return [{"value": value}]


    def _json_chunks(
        self,
        value: Any,
        *,
        source_name: str,
        document_type: str,
        source_metadata: Optional[dict[str, Any]] = None,
    ) -> tuple[list[str], list[dict[str, Any]]]:
        docs: list[str] = []
        metadata: list[dict[str, Any]] = []
        for record_number, record in enumerate(self._json_records(value), start=1):
            record_text = json.dumps(
                record, ensure_ascii=False, indent=2, default=str, sort_keys=True
            )
            for chunk_number, (chunk, start, end) in enumerate(
                self._split_text(record_text)
            ):
                docs.append(chunk)
                metadata.append({
                    **(source_metadata or {}),
                    "source": source_name,
                    "document_type": document_type,
                    "record_number": record_number,
                    "chunk_number": chunk_number,
                    "char_start": start,
                    "char_end": end,
                })
        return docs, metadata


    def _text_chunks(
        self,
        text: str,
        *,
        source_name: str,
        document_type: str,
        source_metadata: Optional[dict[str, Any]] = None,
    ) -> tuple[list[str], list[dict[str, Any]]]:
        docs: list[str] = []
        metadata: list[dict[str, Any]] = []
        for chunk_number, (chunk, start, end) in enumerate(self._split_text(text)):
            docs.append(chunk)
            metadata.append({
                **(source_metadata or {}),
                "source": source_name,
                "document_type": document_type,
                "chunk_number": chunk_number,
                "char_start": start,
                "char_end": end,
            })
        return docs, metadata
    

    def _index_chunks(
        self,
        tenant_id: str,
        documents: list[str],
        metadata: list[dict[str, Any]],
        document_type: str,
    ) -> dict[str, Any]:
        if not documents:
            return {
                "status": "skipped", 
                "reason": "no_documents", 
                "chunks_added": 0
            }
        if len(documents) != len(metadata):
            raise ValueError("Each ingestion chunk must have one metadata record")

        total_added = 0
        last_stats: dict[str, Any] = {}
        for offset in range(0, len(documents), self.embedding_batch_size):
            doc_batch = documents[offset : offset + self.embedding_batch_size]
            metadata_batch = metadata[offset : offset + self.embedding_batch_size]
            vectors = self.embeddings.embed_documents(doc_batch)
            last_stats = self.vector_store.add_documents(
                tenant_id=tenant_id,
                embeddings=vectors,
                documents=doc_batch,
                metadata=metadata_batch,
                document_type=document_type,
            )
            total_added += len(doc_batch)

        result = {
            "status": "success",
            "tenant_id": tenant_id,
            "document_type": document_type,
            "chunks_added": total_added,
            "embedding_dimension": self.embeddings.embedding_dimension,
            "index_stats": self.vector_store.get_index_stats(tenant_id),
            "last_batch": last_stats,
        }
        logger.info(
            "Indexed %d RAG chunks for tenant %s from type %s",
            total_added,
            tenant_id,
            document_type,
        )
        return result


    def ingest_dataframe(
        self,
        tenant_id: str,
        dataframe: pd.DataFrame,
        *,
        source_name: str = "dataframe",
        document_type: str = "tabular",
        text_columns: Optional[list[str]] = None,
        source_metadata: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        if not tenant_id.strip():
            raise ValueError("tenant_id is required")
        
        documents, metadata = self._dataframe_chunks(
            dataframe,
            source_name=source_name,
            document_type=document_type,
            text_columns=text_columns,
            source_metadata=source_metadata,
        )
        return self._index_chunks(tenant_id, documents, metadata, document_type)


    def ingest_bytes(
        self,
        tenant_id: str,
        content: bytes,
        filename: str,
        *,
        document_type: Optional[str] = None,
        text_columns: Optional[list[str]] = None,
        source_metadata: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        if not tenant_id.strip():
            raise ValueError("tenant_id is required")
        if len(content) > self.max_upload_bytes:
            raise ValueError(
                f"Upload exceeds the {self.max_upload_bytes}-byte ingestion limit"
            )
        suffix = Path(filename).suffix.lower()
        if suffix not in self.SUPPORTED_SUFFIXES:
            raise ValueError(
                f"Unsupported file type {suffix or '(none)'!r}; supported types are "
                f"{', '.join(sorted(self.SUPPORTED_SUFFIXES))}"
            )
        if not content:
            return {
                "status": "skipped", 
                "reason": "empty_file", 
                "chunks_added": 0
            }

        source_id = hashlib.sha256(content).hexdigest()
        upload_metadata = {
            "source_id": source_id, 
            **(source_metadata or {})
        }
        kind = document_type or suffix.lstrip(".")
        try:
            if suffix == ".csv":
                dataframe = pd.read_csv(io.BytesIO(content))
                return self.ingest_dataframe(
                    tenant_id,
                    dataframe,
                    source_name=Path(filename).name,
                    document_type=kind,
                    text_columns=text_columns,
                    source_metadata=upload_metadata,
                )

            decoded = content.decode("utf-8-sig")
            if suffix == ".jsonl":
                value = [
                    json.loads(line) 
                    for line in decoded.splitlines() if line.strip()
                ]
            elif suffix == ".json":
                value = json.loads(decoded)
            else:
                docs, metadata = self._text_chunks(
                    decoded,
                    source_name=Path(filename).name,
                    document_type=kind,
                    source_metadata=upload_metadata,
                )
                return self._index_chunks(tenant_id, docs, metadata, kind)

            docs, metadata = self._json_chunks(
                value,
                source_name=Path(filename).name,
                document_type=kind,
                source_metadata=upload_metadata,
            )
            return self._index_chunks(tenant_id, docs, metadata, kind)
        except (
            UnicodeDecodeError,
            json.JSONDecodeError,
            pd.errors.ParserError,
            pd.errors.EmptyDataError,
        ) as exc:
            raise ValueError(f"Could not parse {filename!r}: {exc}") from exc


    def ingest_path(
        self,
        tenant_id: str,
        path: str | Path,
        **kwargs: Any,
    ) -> dict[str, Any]:
        file_path = Path(path)
        if not file_path.is_file():
            raise FileNotFoundError(f"Ingestion file does not exist: {file_path}")
        if file_path.stat().st_size > self.max_upload_bytes:
            raise ValueError(
                f"Upload exceeds the {self.max_upload_bytes}-byte ingestion limit"
            )
        return self.ingest_bytes(
            tenant_id,
            file_path.read_bytes(),
            file_path.name,
            **kwargs,
        )


    async def ingest_upload(
        self,
        tenant_id: str,
        upload: UploadFile,
        **kwargs: Any,
    ) -> dict[str, Any]:
        filename = Path(upload.filename or "upload").name
        content_parts: list[bytes] = []
        total_size = 0
        while True:
            part = await upload.read(min(1024 * 1024, self.max_upload_bytes + 1 - total_size))
            if not part:
                break
            
            total_size += len(part)
            if total_size > self.max_upload_bytes:
                raise ValueError(
                    f"Upload exceeds the {self.max_upload_bytes}-byte ingestion limit"
                )
            content_parts.append(part)
            
        content = b"".join(content_parts)
        return await asyncio.to_thread(
            self.ingest_bytes,
            tenant_id,
            content,
            filename,
            **kwargs,
        )

    def get_index_stats(self, tenant_id: str) -> Optional[dict[str, Any]]:
        return self.vector_store.get_index_stats(tenant_id)

    def delete_tenant_index(self, tenant_id: str) -> bool:
        return self.vector_store.delete_index(tenant_id)
