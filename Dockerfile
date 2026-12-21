# syntax=docker/dockerfile:1

FROM python:3.14-slim-trixie AS builder

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

ENV UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0 \
    UV_COMPILE_BYTECODE=1

WORKDIR /pesu-auth

COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-install-project

COPY app/ ./app/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev && \
    python -m compileall -q app/

FROM python:3.14-slim-trixie

WORKDIR /pesu-auth

EXPOSE 5000

ARG GIT_SHA=unknown
LABEL org.opencontainers.image.title="pesu-auth" \
    org.opencontainers.image.description="A simple API to authenticate PESU credentials using PESU Academy" \
    org.opencontainers.image.licenses="MIT" \
    org.opencontainers.image.source="https://github.com/pesu-dev/auth" \
    org.opencontainers.image.revision=${GIT_SHA}

# Create an unprivileged non-root user and group
RUN groupadd -g 10001 app && \
    useradd -u 10001 -g app --no-create-home --shell /usr/sbin/nologin app

# Copy precompiled dependencies and code; files remain owned by root and read-only for UID 10001
COPY --from=builder /pesu-auth/.venv /pesu-auth/.venv
COPY --from=builder /pesu-auth/app ./app

ENV PATH="/pesu-auth/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

USER 10001:10001

# Probe every 1s during the 10s start period, so the container turns healthy as soon as it is ready.
# Then probe every 30s to limit overhead, and require three failures to ignore brief stalls.
# Give the local request 4s so Python can exit before Docker's 5s timeout.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --start-interval=1s --retries=3 \
    CMD ["python", "-c", "import http.client, os, sys; \
    conn = http.client.HTTPConnection('127.0.0.1', int(os.getenv('PORT', '5000')), timeout=4); \
    conn.request('GET', '/health'); sys.exit(conn.getresponse().status != 200)"]

CMD ["python", "-m", "app.app"]
