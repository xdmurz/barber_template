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

## Demo content and admin

```bash
docker compose exec web python manage.py seed_demo          # services, barbers, gallery, map
docker compose exec web python manage.py seed_demo --reset  # replace existing demo content
docker compose exec web python manage.py createsuperuser
```

The admin is at http://localhost:8000/admin/ in development (`DJANGO_ADMIN_URL` sets the
path; production refuses the default). Everything on the landing page is edited there:
**Site settings** (name, texts, contacts, opening hours, map), **Services**, **Barbers**
and **Gallery**. Each text has a Polish and an English field; an empty English field shows
the Polish text.

## Availability API

```bash
curl "http://localhost:8000/api/slots?service=<id>&date=<YYYY-MM-DD>"          # any barber
curl "http://localhost:8000/api/slots?service=<id>&date=<YYYY-MM-DD>&barber=<id>"
curl "http://localhost:8000/api/days?service=<id>&start=<YYYY-MM-DD>&days=14"
```

Dates must be near today: from 31 days back to `BOOKING_MAX_DAYS_AHEAD` + 31 days ahead.

Working hours are edited on each barber's page in the admin; one-off changes (days off,
different hours, breaks, shop holidays) under **Schedule exceptions**. Booking rules are set
with the `BOOKING_*` variables in `.env.example`.

## Running tests

Run them in the container (no GNU gettext needed on the host):

```bash
docker compose up -d
docker compose exec web sh -c "python manage.py compilemessages --ignore=.venv && pytest -q -p no:cacheprovider"
```

The full list of checks every stage must pass is in [docs/PROGRESS.md](docs/PROGRESS.md).

## Translations

Source strings are English; Polish is the default language.

```bash
docker compose exec web python manage.py makemessages -l pl -l en --ignore=.venv --no-obsolete
# edit locale/pl/LC_MESSAGES/django.po (no "fuzzy" entries may stay)
docker compose exec web python manage.py compilemessages --ignore=.venv
```

## Documentation

- [docs/PROGRESS.md](docs/PROGRESS.md): current status, how to resume, checks to run.
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): architecture, decisions and roadmap.
