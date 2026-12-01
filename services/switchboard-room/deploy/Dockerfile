# syntax=docker/dockerfile:1

FROM ghcr.io/astral-sh/uv:0.6-python3.12-alpine AS builder

ENV UV_COMPILE_BYTECODE=0 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0

WORKDIR /app

# Install dependencies first for layer caching
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# Copy source and install the package non-editably into .venv, then prune caches
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable && \
    find /app/.venv -type d -name "__pycache__" -prune -exec rm -rf {} + && \
    find /app/.venv -type f \( -name "*.pyc" -o -name "*.pyo" \) -delete

FROM python:3.12-alpine AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH" \
    PORT=8080

RUN addgroup -S app && adduser -S -G app app

WORKDIR /app

COPY --from=builder --chown=app:app /app/.venv /app/.venv

USER app

EXPOSE 8080

CMD ["sh", "-c", "uvicorn switchboard_room.main:app --host 0.0.0.0 --port ${PORT}"]
