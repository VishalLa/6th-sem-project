from __future__ import annotations

import os
import logging
from pathlib import Path
from typing import Optional
from urllib.parse import quote_plus
from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def _is_container_runtime() -> bool:
    return os.path.exists("/.dockerenv") or os.path.isdir("/data")

def _default_storage_dir() -> str:
    if os.environ.get("STORAGE_DIR"):
        return os.environ["STORAGE_DIR"]
    if _is_container_runtime():
        return "/data/uploads"
    return str(Path(__file__).resolve().parents[2] / "storage")

def _default_vector_path(*parts: str) -> str:
    if _is_container_runtime():
        root = Path(_default_storage_dir())
    else:
        root = Path(__file__).resolve().parents[1]
    return str(root.joinpath(*parts))

class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    REDIS_URL: str
    SECRET_KEY: str
    JWT_SECRET_KEY: str

    DEBUG: bool = False
    APP_ENV: str = "development"
    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173"
    TRUSTED_HOSTS: str = "localhost,127.0.0.1"
    UVICORN_WORKERS: int = 1
    FORWARDED_ALLOW_IPS: str = "127.0.0.1"
    STORAGE_DIR: str = Field(default_factory=_default_storage_dir)
    
    DATABASE_URL: Optional[str] = None
    POSTGRES_USER: Optional[str] = None
    POSTGRES_PASSWORD: Optional[str] = None
    POSTGRES_HOST: Optional[str] = None
    POSTGRES_PORT: int = 5432
    POSTGRES_DB: Optional[str] = None
    POOL_WORKERS: Optional[int] = None
    
    ALGORITHM: str = "HS256"
    
    SQLALCHEMY_SYNC_DATABASE_URI: Optional[str] = None
    SQLALCHEMY_ASYNC_DATABASE_URI: Optional[str] = None
    
    Q_EMBEDDING: str = "embedding.queue"
    Q_GRAPH: str = "graph.queue"
    Q_DATABASE: str = "db.queue"
    Q_CHATBOT: str = "chatbot.queue"
    Q_SERVICE: str = "tasks.queue"
    
    CYCLE_LENGTH: int = 8
    OLLAMA_BASE_URL: str = "http://localhost:11434"
    OLLAMA_MODEL: str = "llama3.2"
    OLLAMA_TIMEOUT_SECONDS: float = 120.0
    
    LOG_FILE: str = "debug.log"
    LOG_FORMAT: str = "%(asctime)s %(levelname)s %(name)s %(threadName)s : %(message)s"
    
    
    def model_post_init(self, __context: object) -> None:
        if self.DATABASE_URL is None and all(
            (
                self.POSTGRES_USER,
                self.POSTGRES_PASSWORD,
                self.POSTGRES_HOST,
                self.POSTGRES_DB,
            )
        ):
            self.DATABASE_URL = (
                f"postgresql://{quote_plus(self.POSTGRES_USER)}:"
                f"{quote_plus(self.POSTGRES_PASSWORD)}@{self.POSTGRES_HOST}:"
                f"{self.POSTGRES_PORT}/{self.POSTGRES_DB}"
            )

        if not self.DATABASE_URL:
            return

        database_url = self.DATABASE_URL.replace("postgres://", "postgresql://", 1)
        if self.SQLALCHEMY_SYNC_DATABASE_URI is None:
            if database_url.startswith("postgresql://"):
                self.SQLALCHEMY_SYNC_DATABASE_URI = database_url.replace(
                    "postgresql://", "postgresql+psycopg2://", 1
                )
            else:
                self.SQLALCHEMY_SYNC_DATABASE_URI = database_url

        if self.SQLALCHEMY_ASYNC_DATABASE_URI is None:
            if database_url.startswith("postgresql://"):
                self.SQLALCHEMY_ASYNC_DATABASE_URI = database_url.replace(
                    "postgresql://", "postgresql+asyncpg://", 1
                )
            elif database_url.startswith("sqlite:///"):
                self.SQLALCHEMY_ASYNC_DATABASE_URI = database_url.replace(
                    "sqlite:///", "sqlite+aiosqlite:///", 1
                )
            else:
                self.SQLALCHEMY_ASYNC_DATABASE_URI = database_url

    @classmethod
    def from_env(cls) -> "Settings":
        return cls()
    
    
class VectorDBSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )
    
    MODEL_NAME: str = "intfloat/e5-small-v2"
    EMBEDDING_DIMENSION: int = 384
    MODEL_PATH: str = Field(default_factory=lambda: _default_vector_path("models", "e5_small_v2"))
    CHROMA_PATH: str = Field(default_factory=lambda: _default_vector_path("chroma_store"))
    CACHE_PATH: str = Field(default_factory=lambda: _default_vector_path("cache"))
    
    ROWS_PER_CHUNK: int = 10
    TOP_K_RETRIEVAL: int = 10
    CONFIDENCE_THRESHOLD: float = 0.6
    MAX_CONVERSATION_HISTORY: int = 10


class RateLimitSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    RATELIMIT_ENABLED: bool = True
    RATELIMIT_REDIS_URL: Optional[str] = None
    RATELIMIT_REDIS_DB: int = 1
    RATELIMIT_DEFAULT: str = "200 per minute"
    RATELIMIT_AUTH: str = "5 per minute"
    RATELIMIT_HEAVY: str = "10 per hour"
    RATELIMIT_NORMAL: str = "60 per minute"
    RATELIMIT_POLL: str = "120 per minute"
    MAX_ACTIVE_RUNS_PER_USER: int = 3
    ACTIVE_RUN_TTL_SECONDS: int = 7200


class CacheSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    CACHE_ENABLED: bool = True
    CACHE_REDIS_URL: Optional[str] = None
    CACHE_KEY_PREFIX: str = "flow-matrix:cache"
    CACHE_CHROMA_TTL_SECONDS: int = 0
    CACHE_EMBEDDING_TTL_SECONDS: int = 2_592_000
    CACHE_RESULT_TTL_SECONDS: int = 300



def ensure_database_exists(sync_uri: str) -> None:
    if not sync_uri or not sync_uri.startswith(
        ("postgres://", "postgresql://", "postgresql+")
    ): return
    
    from sqlalchemy import create_engine
    from sqlalchemy_utils import create_database, database_exists
    
    try:
        engine = create_engine(sync_uri)
        if not database_exists(engine.url):
            create_database(engine.url)
            logging.info("Successfully created database at: %s", engine.url.database)
    except Exception as exc:
        logging.error("Failed to check or create database: %s", exc)


@lru_cache(maxsize=1)
def getSettings() -> Settings:
    return Settings().from_env()

@lru_cache(maxsize=1)
def getVectorSettings() -> VectorDBSettings:
    return VectorDBSettings()

@lru_cache(maxsize=1)
def getRateLimitSettings() -> RateLimitSettings:
    return RateLimitSettings()

@lru_cache(maxsize=1)
def getCacheSettings() -> CacheSettings:
    return CacheSettings()
