# syntax=docker/dockerfile:1
FROM python:3.13-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH"

RUN apt-get update \
    && apt-get install -y --no-install-recommends gettext \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv

WORKDIR /app

ARG UV_GROUPS="--no-dev"
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen ${UV_GROUPS}

COPY . .

# Build-time only values; real ones come from the runtime environment.
RUN DJANGO_SECRET_KEY=build-only DATABASE_URL=sqlite:////tmp/build.db \
    DJANGO_SETTINGS_MODULE=config.settings.dev \
    python manage.py compilemessages --ignore=.venv \
    && DJANGO_SECRET_KEY=build-only DATABASE_URL=sqlite:////tmp/build.db \
    DJANGO_SETTINGS_MODULE=config.settings.dev \
    python manage.py collectstatic --noinput

# The code stays owned by root, readable but not writable for the app (collectstatic
# writes 0640 files: FILE_UPLOAD_PERMISSIONS); only uploads are writable.
RUN useradd --create-home --uid 1000 app && mkdir -p /app/media \
    && chmod -R a+rX,go-w /app && chown app:app /app/media
USER app

EXPOSE 8000
# No access log: request lines contain manage links, and IP addresses are personal data.
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "3"]
