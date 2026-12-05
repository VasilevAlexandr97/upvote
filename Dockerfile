# syntax=docker/dockerfile:1
FROM python:3.14-slim-trixie AS dependencies

COPY --from=ghcr.io/astral-sh/uv:0.11.16 /uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
# Both Xlib distributions install the same module; SeleniumBase uses python-xlib.
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-install-project --no-install-package python3-xlib

FROM python:3.14-slim-trixie

RUN rm -f /etc/apt/apt.conf.d/docker-clean
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt/lists,sharing=locked \
    apt-get update \
    && apt-get install -y --no-install-recommends \
        chromium chromium-driver ffmpeg fonts-dejavu-core fonts-liberation libtk8.6 xauth xvfb

ARG UPVOTE_UID=1000
RUN useradd --create-home --uid "$UPVOTE_UID" --user-group upvote \
    && install -d -o upvote -g upvote -m 0700 /data

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONPATH=/app/src \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    CHROMIUM_BINARY=/usr/bin/chromium \
    SQLITE_PATH=/data/upvote.sqlite3

COPY --from=dependencies /app/.venv /app/.venv
COPY --from=dependencies /app/pyproject.toml /app/pyproject.toml
RUN chown upvote:upvote /app/.venv/lib/python3.14/site-packages/seleniumbase/drivers
COPY src/ /app/src/

WORKDIR /data
USER upvote
ENTRYPOINT ["python", "-m", "upvote.main"]
