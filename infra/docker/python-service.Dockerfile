# Shared image for every Python service (owner: VK). Build with:
#   --build-arg PACKAGE=<dist name, e.g. am-broker>
# Versions pinned per docs/plan/02 §4.
FROM ghcr.io/astral-sh/uv:0.13.10@sha256:a3ea1357342c1a4bf9a0c53a3deb1b55379aefa037338d8113d5771efa01774f AS uv

FROM python:3.13.18-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
COPY --from=uv /uv /uvx /bin/
WORKDIR /app

ARG PACKAGE
# Dependency layer first (cache-friendly), then sources.
COPY pyproject.toml uv.lock ./
COPY packages ./packages
COPY services ./services
RUN uv sync --locked --no-dev --package "${PACKAGE}"
COPY contracts ./contracts
# Certification and evaluation scenarios are read by the worker (docs/plan/01 §6.8).
COPY evaluation ./evaluation

ENV PATH="/app/.venv/bin:${PATH}"
RUN useradd -u 10001 -M -s /usr/sbin/nologin app && mkdir -p /data && chown 10001:10001 /data
USER 10001
