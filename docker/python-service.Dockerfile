# Shared image for every Python service in the uv workspace.
# Build with: --build-arg PACKAGE=gateway --build-arg MODULE=gateway.app
ARG PYTHON_VERSION=3.12

FROM ghcr.io/astral-sh/uv:python${PYTHON_VERSION}-bookworm-slim AS builder
ARG PACKAGE
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app

# Dependencies first, so code changes don't invalidate this layer.
COPY pyproject.toml uv.lock ./
COPY packages/common/pyproject.toml packages/common/
COPY services/gateway/pyproject.toml services/gateway/
COPY services/mock_llm/pyproject.toml services/mock_llm/
COPY services/orchestrator/pyproject.toml services/orchestrator/
COPY services/tools_api/pyproject.toml services/tools_api/
COPY services/ui/pyproject.toml services/ui/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-workspace --package "${PACKAGE}"

COPY packages/ packages/
COPY services/ services/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable --package "${PACKAGE}"

FROM python:${PYTHON_VERSION}-slim-bookworm AS runtime
ARG MODULE
ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    APP_MODULE="${MODULE}"
RUN groupadd --system --gid 10001 app && useradd --system --uid 10001 --gid app --no-create-home app
WORKDIR /app
COPY --from=builder --chown=app:app /app/.venv /app/.venv
USER app
EXPOSE 8000
# Keep idle connections open longer than any client reuses them (httpx and k6 both reuse for up
# to about 5 s). With uvicorn's default of 5 s, a client can send on a connection the server is
# closing at that moment and get EOF instead of a response.
CMD ["sh", "-c", "exec uvicorn --factory \"${APP_MODULE}:build\" --host 0.0.0.0 --port 8000 --no-access-log --timeout-keep-alive 75"]
