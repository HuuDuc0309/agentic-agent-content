FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY pyproject.toml /app/pyproject.toml
COPY packages/contracts /app/packages/contracts
COPY services/core-api /app/services/core-api

RUN uv pip install --system --no-cache -e ./packages/contracts -e ./services/core-api

EXPOSE 8000

CMD ["uvicorn", "core_api.main:app", "--host", "0.0.0.0", "--port", "8000"]
