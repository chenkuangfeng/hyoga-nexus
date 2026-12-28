FROM node:22-bookworm-slim AS web
WORKDIR /web
RUN npm install -g pnpm@10.28.2
COPY frontend/package.json frontend/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY frontend/ ./
COPY docs/design/collection-fields.csv /docs/design/collection-fields.csv
RUN pnpm build

FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.13.5 /uv /bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY backend/ backend/
COPY docs/design/collection-fields.csv docs/design/collection-fields.csv
RUN uv sync --no-cache --frozen --no-dev --no-editable
COPY alembic.ini ./
COPY migrations/ migrations/
COPY --from=web /web/dist frontend/dist
ENV PATH="/app/.venv/bin:$PATH"
RUN mkdir -p /app/data/warehouse && chown 10001 /app/data/warehouse
USER 10001
CMD ["python","-m","guanlan","serve","--host","0.0.0.0"]
