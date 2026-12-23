FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1

COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project
COPY src ./src
COPY interests.toml ./
RUN uv sync --locked --no-dev

RUN useradd --create-home radar && mkdir -p data && chown radar data
USER radar
ENV PATH="/app/.venv/bin:$PATH"
CMD ["radar", "serve"]
