from __future__ import annotations

from typing import Any

from fastapi import Request


def _create_app() -> Any:
    import logging
    import time

    from fastapi import FastAPI
    from fastapi.middleware.cors import CORSMiddleware
    from fastapi.middleware.trustedhost import TrustedHostMiddleware
    from jose import JWTError
    from slowapi.errors import RateLimitExceeded

    from api.auth import decode_access_token, router as auth_router
    from api.chatbot import router as chatbot_router
    from api.data import router as data_router
    from api.users import router as users_router
    from app.rate_limit import handle_rate_limit_exceeded, limiter, rate_limit
    from config import getSettings

    settings = getSettings()
    production = settings.APP_ENV.strip().lower() in {"prod", "production"}
    cors_origins = [origin.strip() for origin in settings.CORS_ORIGINS.split(",") if origin.strip()]
    trusted_hosts = [host.strip() for host in settings.TRUSTED_HOSTS.split(",") if host.strip()]
    logging.basicConfig(level=logging.INFO, format=settings.LOG_FORMAT)
    logger = logging.getLogger("flow_matrix.api")

    application = FastAPI(
        title="Money Laundering Detection API",
        description=(
            "Advanced fraud detection system using graph analysis, machine learning, "
            "and semantic search. Features include multi-tenant isolation, fraud "
            "detection, vector search, and incremental learning."
        ),
        version="2.0.0",
        docs_url=None if production else "/docs",
        redoc_url=None if production else "/redoc",
        openapi_url=None if production else "/openapi.json",
    )
    application.state.limiter = limiter
    application.add_exception_handler(RateLimitExceeded, handle_rate_limit_exceeded)
    application.include_router(auth_router)
    application.include_router(chatbot_router)
    application.include_router(users_router)
    application.include_router(data_router)
    
    if trusted_hosts and "*" not in trusted_hosts:
        application.add_middleware(TrustedHostMiddleware, allowed_hosts=trusted_hosts)
    
    application.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.middleware("http")
    async def request_logging(request: Request, call_next):
        started = time.perf_counter()
        authorization = request.headers.get("authorization", "")
        if authorization.lower().startswith("bearer "):
            try:
                request.state.user_id = decode_access_token(authorization[7:]).get("sub")
            except JWTError:
                pass
        response = await call_next(request)
        logger.info(
            "request method=%s path=%s status=%d duration_ms=%.1f",
            request.method,
            request.url.path,
            response.status_code,
            (time.perf_counter() - started) * 1000,
        )
        return response

    @application.get("/", tags=["Root"])
    @rate_limit("normal")
    async def root(request: Request) -> dict[str, str]:
        return {
            "message": "Money Laundering Detection API",
            "version": "2.0.0",
            "docs": None if production else "/docs",
            "redoc": None if production else "/redoc",
        }

    @application.get("/health", tags=["System"])
    def health() -> dict[str, str]:
        return {"status": "healthy", "service": "flow-matrix"}

    return application


def __getattr__(name: str) -> Any:
    if name != "app":
        raise AttributeError(name)
    application = _create_app()
    globals()["app"] = application
    return application


__all__ = ["app"]
