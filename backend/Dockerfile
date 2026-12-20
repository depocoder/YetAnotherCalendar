FROM python:3.13.18-slim-trixie AS prod

COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /uvx /bin/

# Enable bytecode compilation
# Copy from the cache instead of linking since it's a mounted volume
# Use the system Python environment
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT="/usr/local/"

WORKDIR /app/src
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-install-project

COPY . /app/src/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev

CMD ["/usr/local/bin/python", "-m", "yet_another_calendar"]
