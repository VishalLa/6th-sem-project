from __future__ import annotations

import uvicorn
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from slowapi.errors import RateLimitExceeded

from config import getSettings, ensure_database_exists
from app.rate_limit import handle_rate_limit_exceeded, limiter, rate_limit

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


app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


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
    

if __name__ == "__main__":
    ensure_database_exists()
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=False)
