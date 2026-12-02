FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN groupadd --system appuser && useradd --system --gid appuser --create-home appuser \
    && mkdir -p /data/workspaces

COPY pyproject.toml /app/pyproject.toml
COPY packages/contracts /app/packages/contracts
COPY services/agent-service /app/services/agent-service

RUN uv pip install --system --no-cache -e ./packages/contracts -e ./services/agent-service \
    && chown -R appuser:appuser /data/workspaces /app

USER appuser

EXPOSE 8001

CMD ["uvicorn", "agent_service.main:app", "--host", "0.0.0.0", "--port", "8001"]
