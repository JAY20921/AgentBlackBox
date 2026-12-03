# AgentBlackBox API server. Build context is the repository root:
#   docker build -f server/Dockerfile .
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Dependencies first, for layer caching.
COPY pyproject.toml uv.lock ./
COPY sdk/pyproject.toml sdk/README.md sdk/
COPY server/pyproject.toml server/
RUN uv sync --frozen --no-dev --package abb-server --no-install-workspace

COPY sdk sdk
COPY server server
RUN uv sync --frozen --no-dev --package abb-server

ENV PATH="/app/.venv/bin:$PATH"
WORKDIR /app/server

RUN useradd --create-home --uid 10001 abb
USER abb

EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --retries=5 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz')"

CMD ["uvicorn", "abb_server.main:app", "--host", "0.0.0.0", "--port", "8000"]
