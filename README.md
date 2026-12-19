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

## Online booking and checking SMS and email

Clients book at `/pl/rezerwacja/` (English: `/en/booking/`): service → barber or "any" →
day → time → first name and phone → 6-digit SMS code → confirmed. The SMS and email carry a
link to the visit page, where the client can cancel and download a calendar file (`.ics`).

Nothing is sent to real phones or inboxes in development:

| What | Where to see it |
|---|---|
| SMS (`SMS_BACKEND=outbox` in Docker) | http://localhost:8000/dev/outbox/ (log in as staff), codes readable; also in the admin under **SMS messages** |
| Email | Mailpit: http://localhost:8025/ (confirmation with `.ics`, cancellation, shop notification) |

Check real providers before going live (with the real `.env` values):

```bash
docker compose exec web python manage.py send_test_sms +48500600700
docker compose exec web python manage.py send_test_email you@example.pl
```

`SMS_BACKEND=smsapi` with `SMSAPI_TEST=True` makes SMSAPI check the request without sending
or charging. With a real provider the code is masked (`••••••`) in the SMS log.

Unconfirmed bookings hold their time for `BOOKING_HOLD_MIN` (10) minutes. Release holds and
delete day-old unconfirmed bookings with `python manage.py expire_holds` (the scheduler runs
it every 5 minutes in production). Abuse limits (`BOOKING_LIMIT_*`, `SMS_LIMIT_*`, `SMS_DAILY_CAP`) and the
accepted country prefixes (`BOOKING_PHONE_PREFIXES`, default `+48`) are in `.env.example`.

Legal pages: `/pl/polityka-prywatnosci/` and `/pl/regulamin/` (templates in
`templates/core/legal/`). They are templates: review them before going live and change
`LEGAL_TEXT_VERSION` when you edit them.

## Staff panel

Barbers and the owner work at `/pl/personel/`: the day's visits per barber, phone numbers
masked until "Pokaż telefon" (logged), "Przyszedł" / "Nie przyszedł", cancelling, and
"Nowa wizyta" for bookings by phone.

Accounts: create a user in the admin and link it to the barber (field *staff account* on
the barber's page). The owner is a superuser, or a user in the `owner` group. On the first
login everyone sets up two-step login with an authenticator app (off in the local Docker
setup: `STAFF_REQUIRE_2FA=False`). Lost phone: `python manage.py reset_2fa <username>`.

## Scheduled jobs, reminders and privacy

Five management commands run periodically. In production the `scheduler` container runs
them (`manage.py run_scheduler`, no cron needed); `run_scheduler --once` runs all of them
once. Each can also be run by hand to test it:

| Command | When | What it does |
|---|---|---|
| `expire_holds` | every 5 min | releases timed-out holds, deletes day-old unconfirmed bookings |
| `send_reminders` | every 5–10 min | SMS reminders 24 h and 2 h before the visit (`BOOKING_REMINDERS_MIN`) |
| `apply_retention [--dry-run]` | daily | anonymizes clients with no booking in `DATA_RETENTION_MONTHS`, deletes old SMS log / code records / access log / failed staff logins |
| `cleanup_media [--dry-run]` | daily | deletes uploaded images no record uses (left by failed saves) |
| `check_backups` | daily | emails `ERROR_EMAILS` if the last backup failed or none is recent (production, `BACKUP_DIR`) |


Each reminder is sent once, even if cron runs late or twice; a late run sends only the
nearest reminder, and a reminder that fell due before the visit was booked is skipped.
To try one locally: book a visit for later today, then run
`docker compose exec web python manage.py send_reminders` and open `/dev/outbox/`.

**Data requests (RODO):** in the admin, **Clients** → select the client → action
"Eksportuj dane" (a JSON file with everything stored) or "Usuń dane" (anonymization, with a
confirmation page; refused while the client has upcoming visits). Both are logged in the
access log. Details and the list of processors: [docs/privacy.md](docs/privacy.md).

**SMS delivery reports:** set `SMSAPI_CALLBACK_TOKEN` (a long random value). Each SMS then
asks SMSAPI to report delivery to `SITE_URL/sms/delivery/<token>/`, and the SMS log in the
admin shows *delivered* / *not delivered*.

## Production

[docs/deployment.md](docs/deployment.md) explains the server setup step by step:
`docker-compose.prod.yml` runs Caddy (HTTPS), Gunicorn/Django, PostgreSQL, the scheduler
and encrypted daily backups, configured by one `.env.production` file
(template: `deploy/env.production.example`). Adapting the site to a shop:
[docs/customization.md](docs/customization.md).

## Running tests

Run them in the container (no GNU gettext needed on the host):

```bash
docker compose up -d
docker compose exec web sh -c "python manage.py compilemessages --ignore=.venv && pytest -q -p no:cacheprovider"
```

The full list of checks every stage must pass is in [docs/PROGRESS.md](docs/PROGRESS.md).

### End-to-end browser test

`tests/e2e/` drives a real browser through the running site: book, read the code on the
outbox page, confirm, cancel; and checks that the map loads only after a click. It needs a
staff account and `SMS_BACKEND=outbox` on the site under test:

```bash
docker compose exec web python manage.py createsuperuser   # once
E2E_BASE_URL=http://localhost:8000 E2E_STAFF_USER=<user> E2E_STAFF_PASSWORD=<password> \
  E2E_BROWSER_CHANNEL=msedge \
  uv run --group e2e pytest tests/e2e -o addopts="" -p no:django --confcutdir=tests/e2e
```

`E2E_BROWSER_CHANNEL` uses an installed Edge (`msedge`) or Chrome (`chrome`); without it run
`uv run --group e2e playwright install chromium` first.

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
- [docs/privacy.md](docs/privacy.md): personal data inventory, retention, processors, data
  requests (RODO).
- [docs/deployment.md](docs/deployment.md): server setup, backups, updates, monitoring.
- [docs/customization.md](docs/customization.md): content, booking rules, look, texts.
