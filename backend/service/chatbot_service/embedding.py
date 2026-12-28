from __future__ import annotations

import hashlib
import logging
import threading
from pathlib import Path
from typing import Sequence

from filelock import FileLock
from langchain_core.embeddings import Embeddings
from sentence_transformers import SentenceTransformer

from app.cache import get_cache
from config import getVectorSettings

logger = logging.getLogger(__name__)


class CPUEmbeddings(Embeddings):
    """CPU-only sentence embeddings with a persistent, process-safe cache."""

    def __init__(self) -> None:
        settings = getVectorSettings()
        self.device = "cpu"
        self.model_name = settings.MODEL_NAME
        self.model_path = Path(settings.MODEL_PATH).expanduser().resolve()
        self.model_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache = get_cache().embeddings
        
        self._model_lock = threading.RLock()
        
        self.model = self._load_model()
        
        self.embedding_dimension = self.model.get_sentence_embedding_dimension()

        if self.embedding_dimension is None:
            raise RuntimeError(
                f"Could not determine embedding dimension for {self.model_name!r}"
            )


    def _load_model(self) -> SentenceTransformer:
        """Load the local model or download and persist it on first startup."""
        lock_path = self.model_path.parent / f".{self.model_path.name}.lock"
        
        with FileLock(str(lock_path), timeout=600):
            if (self.model_path / "modules.json").is_file():
                model_source = str(self.model_path)
                logger.info("Loading sentence embedding model from %s", model_source)
            else:
                model_source = self.model_name
                logger.info(
                    "Loading sentence embedding model %s for CPU use", self.model_name
                )

            model = SentenceTransformer(model_source, device=self.device)

            if model_source == self.model_name:
                try:
                    model.save(str(self.model_path))
                    logger.info("Saved sentence embedding model to %s", self.model_path)
                except OSError:
                    logger.exception("Could not persist model to %s", self.model_path)

            return model


    def _cache_key(self, text: str) -> str:
        value = f"{self.model_name}\0{text}".encode("utf-8")
        return hashlib.sha256(value).hexdigest()


    def _get_cached(self, texts: Sequence[str]) -> dict[str, list[float]]:
        if not texts:
            return {}
        
        keys = {self._cache_key(text): text for text in texts}
        found = self.cache.get_many_json(list(keys))
        return {keys[key]: vector for key, vector in found.items()}


    def _save_cached(self, values: dict[str, list[float]]) -> None:
        if not values:
            return
        self.cache.set_many_json(
            {self._cache_key(text): vector for text, vector in values.items()}
        )


    def _encode(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        vectors: list[list[float]] = []
        with self._model_lock:
            for start in range(0, len(texts), 64):
                encoded = self.model.encode(
                    list(texts[start : start + 64]),
                    device=self.device,
                    batch_size=32,
                    normalize_embeddings=True,
                    show_progress_bar=False,
                    convert_to_numpy=True,
                )
                vectors.extend(encoded.tolist())
        return vectors


    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []

        cached = self._get_cached(texts)
        missing = list(dict.fromkeys(text for text in texts if text not in cached))
        
        if missing:
            logger.info("Computing %d uncached document embeddings", len(missing))
            vectors = self._encode(missing)
            self._save_cached(dict(zip(missing, vectors, strict=True)))
            cached.update(zip(missing, vectors, strict=True))

        return [cached[text] for text in texts]


    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]


    def clear_cache(self) -> None:
        removed = self.cache.clear()
        logger.info("Cleared %d embedding cache entries", removed)


    def get_cache_size(self) -> int:
        # Redis SCAN is non-blocking and safe to use for this diagnostic count.
        if not self.cache.enabled:
            return 0
        try:
            return sum(1 for _ in self.cache.client.scan_iter(match=f"{self.cache.prefix}:*"))
        except Exception:
            logger.debug("Could not read embedding cache size", exc_info=True)
            return 0


    def get_cache_info(self) -> dict[str, int | float | str]:
        return {
            "num_entries": self.get_cache_size(),
            "cache_namespace": self.cache.prefix,
            "model_name": self.model_name,
            "model_path": str(self.model_path),
            "embedding_dimension": int(self.embedding_dimension),
        }


_embeddings_instance: CPUEmbeddings | None = None
_embeddings_lock = threading.Lock()

def get_embeddings() -> CPUEmbeddings:
    """Return the process-wide CPU embedding model instance."""
    global _embeddings_instance
    if _embeddings_instance is None:
        with _embeddings_lock:
            if _embeddings_instance is None:
                _embeddings_instance = CPUEmbeddings()
    return _embeddings_instance


def get_cpu_embeddings() -> CPUEmbeddings:
    """Compatibility alias for callers preferring an explicit CPU name."""
    return get_embeddings()
