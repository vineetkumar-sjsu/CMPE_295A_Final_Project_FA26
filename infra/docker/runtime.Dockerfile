# Runtime service image (owner: VK, contents per docs/plan/06 §1.1 owned by NG).
# Same as python-service.Dockerfile plus the wheels the agent build template needs:
#   /opt/am/wheels/agentmkt_sdk-*.whl   (built from packages/agentmkt)
#   /opt/am/wheels/hatchling-1.33.0-*.whl (+ its pure-python deps), platform-pinned build backend
# P3 adds the `buildctl` binary here (kubernetes back end).
FROM ghcr.io/astral-sh/uv:0.13.10@sha256:a3ea1357342c1a4bf9a0c53a3deb1b55379aefa037338d8113d5771efa01774f AS uv

FROM python:3.13.18-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS wheels
COPY --from=uv /uv /bin/
WORKDIR /src
COPY pyproject.toml uv.lock ./
COPY packages ./packages
COPY services ./services
RUN uv build --package agentmkt-sdk --wheel --out-dir /opt/am/wheels \
 && pip download --only-binary=:all: --dest /opt/am/wheels "hatchling==1.33.0"

FROM python:3.13.18-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
COPY --from=uv /uv /uvx /bin/
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY packages ./packages
COPY services ./services
RUN uv sync --locked --no-dev --package am-runtime
COPY contracts ./contracts
COPY services/am_runtime/build ./build
COPY --from=wheels /opt/am/wheels /opt/am/wheels
ENV PATH="/app/.venv/bin:${PATH}"
RUN mkdir -p /data
# Runs as root in dev: it needs the Docker socket (docs/plan/00 A-33).
