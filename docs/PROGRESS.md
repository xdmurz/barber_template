# Progress and handoff

This file says where the work stands and how to pick it up. It is written for a developer
or an AI assistant taking over without any earlier context. Read it first, then
[ARCHITECTURE.md](ARCHITECTURE.md), which is the source of truth for the design and roadmap.

_Last updated: 2026-12-19 (stage 4 done; stage 5 next)._

## Current status

| Stage | Status | Commit |
|---|---|---|
| 0. Skeleton | Done: reviewer PASS | `a0da481` |
| 1. Catalog and landing (+ design pass) | Done: reviewer PASS (3 rounds), gatekeeper APPROVE | `ee936fd` |
| 2. Scheduling and slots | Done: reviewer PASS (3 rounds), gatekeeper APPROVE | `515022d` |
| 3. Booking and SMS code | Done: reviewer PASS (2 rounds), gatekeeper APPROVE | `bc9fce5` |
| 4. Staff | Done: reviewer PASS (2 rounds), gatekeeper APPROVE | see `git log` ("Stage 4") |
| 5. Reminders and privacy | Not started | — |
| 6. Deployment | Not started (hosting not chosen) | — |

**Next step:** stage 5 (reminders and privacy) from the ARCHITECTURE roadmap: SMS
reminders (24 h and 2 h before), `expire_holds` and the other jobs as management commands
for cron, data retention (`apply_retention`, based on `Client.last_visit_at`), client data
export and anonymisation, SMS delivery reports and SMS log retention, `docs/privacy.md`.

How to check stage 2 by hand: README → "Availability API". Stage 3: README → "Online
booking and checking SMS and email". Stage 4: README → "Staff panel".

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
- Booking: http://localhost:8000/pl/rezerwacja/
- SMS outbox (staff login): http://localhost:8000/dev/outbox/
- Emails (Mailpit): http://localhost:8025/
- Staff panel: http://localhost:8000/pl/personel/ (log in with the superuser)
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
  -e SITE_URL=https://example.pl -e SMS_BACKEND=smsapi -e SMSAPI_TOKEN=ci \
  -e EMAIL_URL=smtp+tls://ci:ci@smtp.example.pl:587 -e STAFF_REQUIRE_2FA=True \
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
- Online cancellation until 120 minutes before the visit (`BOOKING_CANCEL_NOTICE_MIN`).
- SMS texts drop Polish letters by default (`SMS_ASCII_ONLY`): 160 instead of 70 characters
  per SMS, so each message costs one SMS.
- The shop is notified of new and cancelled bookings by email (`BOOKING_NOTIFY_EMAILS`),
  and each barber at their account email. Staff emails show the phone masked; the full
  number is revealed in the staff panel, and every reveal is logged.
- Staff log in with a password plus an authenticator code (TOTP). Five wrong codes lock the
  account's second step for 15 minutes. The first login enrols the authenticator, so the
  owner should do that first login together with each new staff member.
- The privacy policy and terms are templates written for this project, not legal advice;
  the owner must review them (ideally with a lawyer) before going live.
- Codes are hashed with HMAC keyed by `SECRET_KEY`: rotating the key invalidates codes in
  flight (at most 10 minutes of pending bookings), nothing else.

## Known limitations carried forward

- `/healthz` goes through `ALLOWED_HOSTS`; container healthchecks via `localhost` need care
  (stage 6).
- Media files in production must be served by the reverse proxy (stage 6).
- `WorkingHours.end` must be after `start`: no shift ending at 24:00 and no overnight
  shifts (fine for a barbershop).
- SMS are sent synchronously in the request (SMSAPI answers in well under a second;
  10 s timeout). A queue is not needed at this scale.
- SMS delivery reports (delivered/failed from SMSAPI callbacks) come in stage 5; today the
  log shows whether the provider accepted the message.
- `expire_holds` must run from cron in production (every 5 minutes); stage 6 sets it up.
  Without it, stale holds are still released whenever someone books that barber.
- The e2e browser test (`tests/e2e/`) runs against a live site and is not part of CI.
- Password guessing on the staff login page is not throttled in the app; the 2FA code still
  protects the account. Stage 6 adds a rate limit at the reverse proxy for the staff login
  and two-factor pages (this also caps parallel 2FA guesses, which today can exceed five by
  about one per worker).
- After `reset_2fa`, a still-open password session lands on authenticator setup (same risk
  as first-login enrolment). Stage 6 docs: reset 2FA together with a password change.
- The SMS log (phone numbers) has no retention limit yet: `apply_retention` in stage 5.
- Rate limits are count-then-insert without a lock: parallel requests can exceed them by a
  few messages. Acceptable at this scale; the daily cap bounds the cost.
- Staff emails are Polish only and the dev outbox page is English only (not translated).
- Booking status changes happen in the staff panel; in the admin bookings are read-only
  and cannot be deleted.
- The owner group gives panel access only; admin permissions are given in the admin (or
  the owner is a superuser).
- Two-step login uses TOTP typed in by hand (or the otpauth link): no QR code, to avoid a
  dependency. Recovery codes are not implemented; the owner resets a lost device.

## If work stopped mid-stage

1. `git status` shows the uncommitted work of the current stage.
2. Run the checks above; fix what fails.
3. Continue the loop from step 3 (review) for that stage.
