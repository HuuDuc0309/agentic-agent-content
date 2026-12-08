FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY pyproject.toml /app/pyproject.toml
COPY packages/contracts /app/packages/contracts
COPY services/inference-service /app/services/inference-service

RUN uv pip install --system --no-cache -e ./packages/contracts -e ./services/inference-service

EXPOSE 8003

CMD ["uvicorn", "inference_service.main:app", "--host", "0.0.0.0", "--port", "8003"]