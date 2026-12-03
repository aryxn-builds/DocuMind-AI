FROM python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

WORKDIR /app

# Patch the base and remove the unused mount CLI. The orchestrator mounts volumes.
RUN apt-get update && apt-get upgrade -y --no-install-recommends \
    && apt-get purge -y mount \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 app \
    && useradd --uid 10001 --gid 10001 --create-home app

COPY requirements.txt .

RUN python -m pip install --no-cache-dir --upgrade pip==26.3 \
    && python -m pip install --no-cache-dir -r requirements.txt

ARG INSTALL_VALKEY_CLIENT=false
COPY requirements-cache.txt .
RUN if [ "$INSTALL_VALKEY_CLIENT" = "true" ]; then pip install --no-cache-dir -r requirements-cache.txt; fi

COPY app ./app

ENV PYTHONPATH=/app
# MALLOC_ARENA_MAX limits glibc's memory pool fragmentation — good practice on all tiers.
ENV MALLOC_ARENA_MAX=2
# TORCHDYNAMO_DISABLE is no longer needed — PyTorch has been removed from this stack.

USER 10001:10001
EXPOSE 8000

CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
