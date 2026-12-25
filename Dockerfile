# Tipoff itself. compose.yaml builds this and starts it next to the database.
FROM ghcr.io/astral-sh/uv:0.14.0-python3.13-trixie-slim

WORKDIR /app
ENV UV_NO_DEV=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=0

# The libraries come first. They change less often than the code, so building it again is quick.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-install-project

COPY README.md ./
COPY src src
RUN uv sync --locked && /app/.venv/bin/python -m compileall -q src

USER nobody
ENTRYPOINT ["/app/.venv/bin/tipoff"]
