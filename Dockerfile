FROM python:3.12-slim AS build
WORKDIR /app
COPY --from=ghcr.io/astral-sh/uv:0.9.26 /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
FROM python:3.12-slim
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
COPY runbooks runbooks
COPY saga saga
COPY services services
COPY alembic.ini .
COPY migrations migrations
COPY scripts/migrate.py scripts/migrate.py
RUN useradd -u 10001 -m app
USER app
ENV PATH="/app/.venv/bin:$PATH"
