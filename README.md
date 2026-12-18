# barber_template

Booking website template for barbershops in Poland: landing page, services, online booking
confirmed by SMS code. Polish and English. Built with privacy by design and by default (RODO).

**Stack:** Python 3.13, Django 5.2 LTS, PostgreSQL, HTML + CSS + vanilla JS, Docker.

## Quick start (Docker)

```bash
docker compose up --build
```

Open http://localhost:8000/ (redirects to `/pl/`; English at `/en/`).

On Linux, run as your own user so files written into the project folder stay yours:
`HOST_UID=$(id -u) HOST_GID=$(id -g) docker compose up --build`.

## Running tests

```bash
docker compose up -d db
cp .env.example .env          # then set DJANGO_SECRET_KEY
uv sync
uv run python manage.py compilemessages --ignore=.venv   # requires GNU gettext
uv run pytest
```

Or inside the container: `docker compose run --rm web pytest`.

## Translations

Source strings are English; Polish is the default language.

```bash
uv run python manage.py makemessages -l pl -l en --ignore=.venv
# edit locale/*/LC_MESSAGES/django.po
uv run python manage.py compilemessages --ignore=.venv
```

## Documentation

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): architecture, decisions and roadmap.
