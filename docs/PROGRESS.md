# Progress and handoff

This file says where the work stands and how to pick it up. It is written for a developer
or an AI assistant taking over without any earlier context. Read it first, then
[ARCHITECTURE.md](ARCHITECTURE.md), which is the source of truth for the design and roadmap.

_Last updated: 2026-12-19 (stage 2 committed; stage 3 next)._

## Current status

| Stage | Status | Commit |
|---|---|---|
| 0. Skeleton | Done: reviewer PASS | `a0da481` |
| 1. Catalog and landing (+ design pass) | Done: reviewer PASS (3 rounds), gatekeeper APPROVE | `ee936fd` |
| 2. Scheduling and slots | Done: reviewer PASS (3 rounds), gatekeeper APPROVE | `git log --grep "Stage 2"` |
| 3. Booking and SMS code | Not started | — |
| 4. Staff | Not started | — |
| 5. Reminders and privacy | Not started | — |
| 6. Deployment | Not started (hosting not chosen) | — |

**Next step:** stage 3 (booking and SMS code) as described in ARCHITECTURE.md → Roadmap:
`apps/bookings` (Client, Booking with a PostgreSQL exclusion constraint against double
booking, PhoneVerification, Consent, SMS outbox), the no-JS booking wizard, SMS OTP with
limits, SMS/email backends you can check locally (`/dev/outbox/`, Mailpit), legal pages.
`slots_view` and `days_view` must then pass a real `busy_provider` (bookings), not the
`no_bookings` default.

How to check stage 2 by hand: README → "Availability API".

## How the work is run

Each stage goes through the same loop. Do not skip steps.

1. Build the stage from its row in the ARCHITECTURE roadmap.
2. Run all checks (below). Everything must be green.
3. An independent **reviewer** checks the stage (read-only). Fix its findings and review
   again until it reports `VERDICT: PASS`.
4. An independent **gatekeeper** audits the review and the work against the plan and
   answers `GATE: APPROVE` or `GATE: REJECT`. Only APPROVE lets the next stage start.
5. Commit the stage locally (`Stage N: ...`). Nothing is pushed.
6. Update this file: the status table, decisions taken and the next step.

The reviewer and gatekeeper instructions live outside the repo, in
`~/.claude/agents/stage-reviewer.md` and `~/.claude/agents/stage-gatekeeper.md`. Any
assistant can follow the same checklists: they are summarized in "Checks" below.

## Run it locally

Requirements: Docker Desktop and [uv](https://docs.astral.sh/uv/). GNU gettext is not needed
on the host: translations are compiled in the container.

```bash
docker compose up -d --build                         # Postgres + Django dev server
docker compose exec web python manage.py seed_demo   # demo content (only in development)
docker compose exec web python manage.py createsuperuser
```

- Site: http://localhost:8000/ (redirects to `/pl/`; English at `/en/`)
- Admin: http://localhost:8000/admin/
- Health check: http://localhost:8000/healthz

Upgrading a database seeded in stage 1: run `seed_demo --reset` once, otherwise there are no
working hours and the site offers no slots. `--reset` does not remove shop-wide schedule
exceptions (barber-specific ones go with the barbers); delete those in the admin if needed.

## Checks (all must pass before a stage is closed)

```bash
uv run ruff check . && uv run ruff format --check . && uv lock --check
docker compose exec web sh -c "python manage.py compilemessages --ignore=.venv \
  && python manage.py makemigrations --check --dry-run && pytest -q -p no:cacheprovider"
docker compose run --rm -e DJANGO_SETTINGS_MODULE=config.settings.prod \
  -e DJANGO_SECRET_KEY=ci-check-0123456789-abcdefghijklmnopqrstuvwxyz-ABCDEFGHIJ \
  -e DJANGO_ALLOWED_HOSTS=example.pl -e DJANGO_ADMIN_URL=panel-ci/ \
  web python manage.py check --deploy --fail-level WARNING
```

Run pytest only like this, from the project root in the container: the tests then use
`config.settings.test` with in-memory file storage and never touch `media/`.

The reviewer also checks: acceptance criteria met with evidence; security (CSRF, XSS, no
`|safe` on user data, secrets, rate limits, hashed tokens); privacy by default (no cookies or
third-party requests on public pages, data minimization, masked phones in logs); i18n (all
strings translatable, complete Polish catalog); tests that assert behaviour.

## Translations

Source strings are English, Polish is the default language. After changing strings:

```bash
docker compose exec web python manage.py makemessages -l pl -l en --ignore=.venv --no-obsolete
# fill msgstr in locale/pl/LC_MESSAGES/django.po (no "fuzzy" entries may stay)
docker compose exec web python manage.py compilemessages --ignore=.venv
```

## Decisions taken without the owner

The owner handed the work over on 2026-12-19. Open questions were settled with these
defaults; change them if the owner decides otherwise.

- Landing design: "Polish neighbourhood barbershop" direction (mint tiles, bottle green,
  dark-green price board, neon red for actions; Big Shoulders Display, OFL, self-hosted).
  All colours and fonts are in `static/css/tokens.css`.
- Polish public holidays close the shop by default (`BOOKING_CLOSED_ON_PUBLIC_HOLIDAYS`);
  barbershops are not legally obliged to close, but most do.
- Availability API has no rate limit yet: it is read-only and bounded (max 31 days per
  request). Rate limits come with the write endpoints in stage 3.
- Orphaned uploads left by rolled-back transactions: accepted for now; a `cleanup_media`
  command is planned in stage 5.
- SMS provider SMSAPI.pl and SMTP email: no credentials yet. Stage 3 builds them behind
  backends, with a dev "outbox" page and Mailpit so everything can be checked locally.
- Hosting: not chosen; stage 6 will prepare the deployment files and docs without deploying.

## Known limitations carried forward

- `/healthz` goes through `ALLOWED_HOSTS`; container healthchecks via `localhost` need care
  (stage 6).
- Media files in production must be served by the reverse proxy (stage 6).
- `WorkingHours.end` must be after `start`: no shift ending at 24:00 and no overnight
  shifts (fine for a barbershop).
- `static/js/map.js` (click-to-load map) has no browser test yet; Playwright arrives in stage 3.

## If work stopped mid-stage

1. `git status` shows the uncommitted work of the current stage.
2. Run the checks above; fix what fails.
3. Continue the loop from step 3 (review) for that stage.
