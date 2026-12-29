FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential libpq-dev curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app/backend
COPY backend/requirements.txt /tmp/requirements.txt

# The application uses CPU inference in its containers; avoid installing the
# CUDA runtime packages listed for GPU development in the general requirements.
RUN grep -vE '^(cuda-|nvidia-|triton==|torch==)' /tmp/requirements.txt > /tmp/requirements-cpu.txt \
    && pip install -r /tmp/requirements-cpu.txt \
    && pip install --index-url https://download.pytorch.org/whl/cpu torch==2.10.0

COPY backend/ .
RUN mkdir -p /data/uploads /app/backend/models /app/backend/cache

EXPOSE 8000
CMD ["sh", "-c", "python init_db.py && exec uvicorn main:app --host 0.0.0.0 --port 8000 --workers \"${UVICORN_WORKERS:-1}\" --proxy-headers --forwarded-allow-ips \"${FORWARDED_ALLOW_IPS:-127.0.0.1}\""]
