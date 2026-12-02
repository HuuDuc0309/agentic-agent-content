FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY pyproject.toml /app/pyproject.toml
COPY packages/contracts /app/packages/contracts
COPY services/footage-service /app/services/footage-service

RUN uv pip install --system --no-cache -e ./packages/contracts -e ./services/footage-service

EXPOSE 8002

CMD ["uvicorn", "footage_service.main:app", "--host", "0.0.0.0", "--port", "8002"]
