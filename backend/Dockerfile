# Backend API for Railway (Root Directory: /backend). Chroma runs embedded
# and the knowledge base persists to the volume mounted at /data.
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

EXPOSE 8000
# One worker on purpose: the token-refresh background loop (app/main.py)
# would run once per worker, and embedded Chroma isn't multi-process safe.
# --proxy-headers so request URLs are https behind Railway's proxy.
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
