from __future__ import annotations

import logging
import time

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from jose import JWTError
from slowapi.errors import RateLimitExceeded

from api.auth import decode_access_token, router as auth_router
from api.chatbot import router as chatbot_router
from api.data import router as data_router
from api.users import router as users_router
from config import getSettings
from app.rate_limit import handle_rate_limit_exceeded, limiter, rate_limit

settings = getSettings()
logging.basicConfig(level=logging.INFO, format=settings.LOG_FORMAT)
logger = logging.getLogger("flow_matrix.api")

app = FastAPI(
    title="Money Laundering Detection API",
    description=(
        "Advanced fraud detection system using graph analysis, machine learning, "
        "and semantic search. Features include:\n"
        "- Multi-tenant isolation\n"
        "- Real-time fraud detection with 10 algorithms\n"
        "- Vector embeddings with FAISS\n"
        "- Semantic search over transaction data\n"
        "- Incremental learning per tenant"
    ),
    version="2.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, handle_rate_limit_exceeded)

app.include_router(auth_router)
app.include_router(chatbot_router)
app.include_router(users_router)
app.include_router(data_router)


app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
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


@app.get("/", tags=["Root"])
@rate_limit("normal")
async def root(request: Request):
    """API root endpoint."""
    return {
        "message": "Money Laundering Detection API",
        "version": "2.0.0",
        "docs": "/docs",
        "redoc": "/redoc"
    }
    

@app.get("/health", tags=["System"])
def health() -> dict[str, str]:
    return {"status": "healthy", "service": "flow-matrix"}


__all__ = ["app"]
