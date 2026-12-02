FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN mkdir -p /tmp/media-worker

COPY pyproject.toml /app/pyproject.toml
COPY packages/contracts /app/packages/contracts
COPY services/media-worker /app/services/media-worker

RUN uv pip install --system --no-cache -e ./packages/contracts -e ./services/media-worker

CMD ["python", "-m", "media_worker.main"]
