# Architecture

Source of truth for the design of **barber_template**: a booking website template for
barbershops in Poland. One deployment serves one shop; the design keeps a later move to
multi-tenancy possible.

## Decisions

| Topic | Decision |
|---|---|
| Product | Landing page, services and prices, barbers, online booking |
| Market | Poland; languages Polish (default) and English |
| Stack | Python 3.13, Django 5.2 LTS, Django templates, plain CSS, vanilla JS, no Node build |
| Database | PostgreSQL |
| Payments | None. Clients pay in the shop after the visit |
| Notifications | SMS (SMSAPI.pl) and email (SMTP, EU provider). No Telegram |
| Facebook | Links and a "Zarezerwuj" button only. No SDK, no Pixel by default |
| Booking confirmation | Mandatory SMS code (OTP) |
| Client accounts | None: first name and phone only |
| Privacy | Privacy by design and by default (RODO / GDPR art. 25) |

### Open questions

1. Hosting: decided before stage 6. Requirement: servers in the EU. Everything ships in Docker.
2. Email provider (Brevo, Mailgun EU or the host's mail): needed by stage 3; only SMTP settings.
3. Skipping the SMS code for returning clients: default **no**, a code is asked every time.

## Components

```
Browser (HTML + CSS + vanilla JS)
        │ HTTPS
   Caddy (TLS, reverse proxy)
        │
   Gunicorn → Django
        ├── core           shop settings, landing page, legal pages
        ├── catalog        services, barbers
        ├── scheduling     working hours, exceptions, slot calculation (pure Python)
        ├── bookings       booking wizard, manage-booking page (token link)
        ├── verification   SMS codes
        ├── notifications  SMS and email, reminders
        └── privacy        consents, retention, export and erasure
        │
   PostgreSQL           scheduler → expire_holds, send_reminders, apply_retention, …
        │
   External services (EU): SMSAPI.pl, SMTP provider
```

## Repository layout

```
barber_template/
├── pyproject.toml, uv.lock, manage.py, .env.example
├── Dockerfile, docker-compose.yml, docker-compose.prod.yml, deploy/ (Caddyfile, backup)
├── config/     settings/(base, dev, prod, test), urls.py
├── apps/       core, catalog, scheduling, bookings, verification, notifications, privacy
├── templates/  base, core, booking, staff, emails, sms
├── static/     css/(tokens, base, components), js/, fonts/, img/
├── locale/     pl/, en/
├── docs/       ARCHITECTURE.md, privacy.md, deployment.md, customization.md
└── tests/
```

Apps are added in the stage that needs them; no empty placeholder apps.

## Data model

```
SiteSettings      name, address, phone, social links, texts PL/EN (single row)
Service           name/description PL+EN, duration_min, price_pln, is_active, sort
Barber            display_name, photo, bio PL+EN, is_active, user
BarberService     barber, service, [duration/price override]
WorkingHours      barber, weekday, start, end
ScheduleException barber, date, start?, end?, kind (day_off | custom_hours | break)
Client            first_name, phone (E.164), email?, language, created_at, last_visit_at,
                  no_reminders, anonymized_at
Booking           public_id (UUID), client, barber, service, starts_at, ends_at,
                  blocked_until (= ends_at + buffer) (UTC), duration/price snapshot, language,
                  status (pending_verification | confirmed | cancelled | completed | no_show
                  | expired), hold_expires_at, manage_token_hash, ip_hash, created_at,
                  confirmed_at, cancelled_at, source, created_by, cancelled_by,
                  last_reminder_min
PhoneVerification booking, phone, code_hash, attempts, sent_count, last_sent_at, expires_at,
                  verified_at, first_name, email (form details, applied after verification)
Consent           client, booking, kind (booking | marketing), text_version, given_at,
                  withdrawn_at
SmsMessage        phone, body (code masked for real providers), kind, status, backend,
                  provider_id, error, delivery_code, delivery_at, booking, ip_hash,
                  created_at
AccessLog         who opened which personal data, and when (stage 4)
```

**No double booking:** a PostgreSQL `ExclusionConstraint` (extension `btree_gist`) forbids
overlapping `[starts_at, blocked_until)` ranges for the same barber among bookings in status
`pending_verification` or `confirmed`. Because each range includes the buffer after the
visit, the database also enforces the buffer.

**Time:** all datetimes are stored in UTC and displayed in `Europe/Warsaw`. Slot math must
handle DST transitions.

## Content and media (stage 1)

- **Bilingual fields:** one column per language (`name_pl`, `name_en`) and a `Translated`
  attribute (`name`) that returns the active language, falling back to Polish. No extra
  dependency; adding a language means adding columns.
- **SiteSettings** is a single row (pk = 1); reading it never writes. It is exposed to all
  templates as `site` by a context processor.
- **Uploaded images** (hero, map, barbers, gallery) are re-encoded to WebP at most 2000 px,
  without EXIF/GPS or other metadata, under random file names; old files are deleted when
  replaced or when the object is deleted. Max upload 8 MB. In development Django serves
  `MEDIA_ROOT`; in production the reverse proxy does (stage 6).
- **Map:** a static image by default. An interactive map (OpenStreetMap or Google embed
  links only, checked by an allowlist) is inserted by `static/js/map.js` after a click; only
  that page's CSP gets `frame-src` for the provider's origin (`response.csp_update`).
- **SEO:** Schema.org `HairSalon` JSON-LD (escaped like `json_script`), canonical, OpenGraph,
  hreflang + `x-default`, `sitemap.xml` with alternates, `robots.txt` (admin path not listed).
- `manage.py seed_demo` fills demo content with generated images (no downloads).

### Visual design

Direction: a Polish neighbourhood barbershop rather than a generic dark "luxury" theme.
Pale mint wall tiles as the page, bottle-green ink, a dark-green price board ("cennik") with
dotted leaders as the signature element, barbers in arched mirror frames, and the red of an
old neon "Fryzjer" sign reserved for actions. Display type is Big Shoulders Display (OFL,
self-hosted woff2 subset with Polish glyphs, licence in `static/fonts/`); body text uses the
system font. One motion only: the shop name lights up once like a neon tube (disabled with
`prefers-reduced-motion`). Rebranding means editing `static/css/tokens.css` only.

## Slot calculation (stage 2, `apps/scheduling/`)

Working hours → minus exceptions and breaks → minus existing bookings with buffer → cut with
step `SLOT_STEP_MIN` → filter by `MIN_LEAD_TIME` and `MAX_DAYS_AHEAD`. For "any barber" the
slots of all barbers are merged and the booking goes to the least busy barber.

- `slots.py` is pure Python on half-open UTC intervals. Wall-clock times are interpreted in
  `Europe/Warsaw`; slots align to the local clock, so DST days are correct (spring forward:
  no 02:xx slots; fall back: the 02:xx hour exists twice as distinct instants).
- `WorkingHours`: weekly hours per barber; several rows per day make a split shift;
  overlaps are rejected (model `clean()` and the admin inline formset), `end > start` in DB.
- `ScheduleException` for one date, per barber or for the whole shop (barber empty):
  `day_off` closes the day; a barber's `custom_hours` replace their weekly hours; the shop's
  `custom_hours` limit everyone (e.g. a short day); `break` is cut out. DB constraints tie
  the times to the kind.
- Polish public holidays (fixed dates, Easter-based feasts, Wigilia from 2025) close the
  shop automatically (`BOOKING_CLOSED_ON_PUBLIC_HOLIDAYS`, default on) unless shop-wide
  hours are entered for that date.
- Rules from the environment: `BOOKING_SLOT_STEP_MIN` (15, must divide a day),
  `BOOKING_MIN_LEAD_TIME_MIN` (60), `BOOKING_MAX_DAYS_AHEAD` (30, at most 365),
  `BOOKING_BUFFER_MIN` (0); lead time and buffer at most 30 days, none negative. Read
  through `apps/scheduling/rules.py` and validated at startup (`SchedulingConfig.ready`):
  a bad value stops the server from starting instead of failing requests.
- `services.available_slots()` loads hours and exceptions for a date range in constant
  queries. Busy time comes from a `busy_provider`; until bookings exist (stage 3) it is empty.
- API (read-only, JSON, no cookies, `Cache-Control: no-store, private` (Django `never_cache`)):
  `GET /api/slots?service=&date=YYYY-MM-DD[&barber=<id>|any]` → start times (local ISO and
  HH:MM) with the free barber ids; `GET /api/days?service=&start=&days=1..31[&barber=]` →
  which dates have a free slot. Dates must be `YYYY-MM-DD` and lie within
  [today − 31, today + `BOOKING_MAX_DAYS_AHEAD` + 31] days, otherwise 400 ("outside the
  bookable period"); other bad input → 400, unknown/inactive service or barber → 404.
- The landing page shows opening hours computed from all active barbers' weekly hours
  (and `openingHoursSpecification` in JSON-LD) unless free text is entered in settings.

## Booking flow with SMS code

1. The client picks a service, a barber (or "any"), a date and a time.
2. Enters first name, phone, optional email, and ticks the consent to data processing.
3. The server creates a `Booking` in `pending_verification`; the slot is **held for 10 minutes**.
4. An SMS with a 6-digit code is sent.
5. Correct code → `confirmed`; the client gets SMS and email (with `.ics` and a cancel link);
   the shop is notified by email (`BOOKING_NOTIFY_EMAILS`; per-barber notifications come
   with staff accounts in stage 4). Wrong code → retry within the attempt limit.
6. No code within 10 minutes → the booking becomes `expired` and the slot is free (checked
   on every new booking for that barber, and by the `expire_holds` command).

### Implementation (stage 3)

- Apps: `bookings` (Client, Booking, wizard, manage page, lifecycle in `services.py`,
  messages in `notify.py`), `verification` (PhoneVerification, `codes.py`),
  `notifications` (SmsMessage, SMS backends, `.ics`, dev outbox, test-send commands),
  `privacy` (Consent). Phone handling is shared in `core/phone.py`.
- **Wizard without JavaScript:** each step is a plain link; the choice so far travels in the
  query string (`service`, `barber`, `date`, `at` with UTC offset), so no session is needed.
  Only the contact form and the code/manage forms set the CSRF cookie (strictly necessary).
  URLs are translated: `/pl/rezerwacja/…`, `/en/booking/…`.
- **Creating a hold** re-checks the time with the same slot calculation, expires stale
  holds of the candidate barbers, then inserts inside a savepoint; an exclusion violation
  means someone was faster (409 "taken"). For "any barber" the least busy free barber that
  day is tried first, then the next one.
- Slot calculation now gets busy time from bookings (`SCHEDULING_BUSY_PROVIDER` =
  `apps.bookings.services.busy_intervals`): confirmed bookings and unexpired holds.
- **Client data only after verification:** the form never changes an existing client. The
  submitted first name and email wait on `PhoneVerification` and are applied when the code
  is right, so someone typing another person's phone cannot redirect their messages.
- **Code:** 6 digits from `secrets`, stored as HMAC-SHA256 (keyed with `SECRET_KEY`, salted
  with the booking UUID), compared with `hmac.compare_digest`, row-locked while checked.
  Five wrong codes expire the booking. If the first SMS cannot be sent the hold is released.
- **Manage link:** `/pl/rezerwacja/wizyta/<token>/`, 256-bit random token, only its SHA-256
  stored; in the SMS log the link is masked like the code (except with the development
  backends console/outbox, whose purpose is to show it). Online cancellation until `BOOKING_CANCEL_NOTICE_MIN` (120) minutes before.
  Booking pages send `X-Robots-Tag: noindex` and `no-store`; the site-wide
  `Referrer-Policy: same-origin` keeps the token from other sites (`no-referrer` would make
  browsers send `Origin: null`, which fails Django's CSRF check).
- **Limits** are counted from the database (no cache server): codes per phone per hour/day,
  bookings per IP hash per hour/day, and a global daily SMS cap. The client IP is
  `REMOTE_ADDR`, or the address added by our own proxy when `DJANGO_NUM_PROXIES` is set.
- **Messages** use the booking's language. Polish letters are transliterated in SMS
  (`SMS_ASCII_ONLY`) so a message fits 160 characters. A failed confirmation or
  cancellation message never undoes the booking; it stays in the SMS log as failed.
- **Housekeeping:** `expire_holds` deletes unconfirmed bookings older than a day, with their
  consents and clients who have no other bookings. The SMS log stays (rate limits); it is
  deleted after 90 days by `apply_retention` (stage 5).
- `check --deploy` warns when SMS go to console/outbox (unless `SMS_ALLOW_FAKE_BACKEND`),
  when email is not really sent, and when `SITE_URL` is not HTTPS.

**OTP and SMS budget protection:**
- the code lives 5 minutes; only its hash is stored; comparison is constant-time;
- at most 5 attempts; resend no sooner than 60 s; at most 3 SMS per booking;
- rate limits per phone number and per IP, hourly and daily;
- only **+48** numbers by default (country list configurable): protection from SMS pumping;
- honeypot field in the form; no Google reCAPTCHA.

## Staff (stage 4, `apps/staff/`)

- **Roles.** Owner: a superuser or a member of the `owner` group (created by migration);
  sees every barber (including a deactivated one with visits that day) and books for
  anyone. Barber: a user linked to an active barber profile
  (`Barber.user`); sees and manages only their own visits. Other accounts get 403. The
  admin is for the owner (catalog, hours, settings); barbers need only the panel.
- **Panel** at `/pl/personel/` (`/en/staff/`), own login page: one column per barber with the
  day's visits, previous/next day and a date picker. Actions are POST forms:
  - *Show phone*: reveals the full number for that visit once and writes an `AccessLog`
    entry; everywhere else phones are masked (`+48••••••700`);
  - *Came* / *Did not come* once the visit has started (`completed` / `no_show`;
    `completed` updates the client's `last_visit_at` for retention);
  - *Cancel visit* before it starts, optionally telling the client (SMS, email with a
    cancelled `.ics`); `cancelled_by` records client or shop.
- **Manual booking** (phone call, walk-in): barber, service, day, time, first name, phone,
  optional email; confirmed at once, no SMS code; staff may book outside the online grid,
  only overlaps are refused (same database constraint). Foreign numbers are allowed here,
  with a message language per client; the day must be within a month back and a year
  ahead, and no messages are sent for visits already past.
  An existing client's details are kept. The client gets the usual confirmation with the
  manage link if "send confirmation" is ticked. `Booking.source = staff`, `created_by`.
- **Two-step login (TOTP, RFC 6238)** for the panel, the admin and the dev outbox:
  after the password, a 6-digit code from an authenticator app; set up on first login by
  typing the key (or the `otpauth://` link) into the app. Codes cannot be reused (atomic
  check of the last step). Five wrong codes lock the account's second step for 15 minutes
  and log the user out; the counter is kept on the device, so logging in again gives no
  new attempts. The session remembers which device passed: removing it (lost phone: the
  owner deletes it in the admin or runs `manage.py reset_2fa <username>`) ends the second
  step of every open session. Note: the first login with the password enrols the
  authenticator, so the owner should log in once with new accounts or hand over the
  password in person. `STAFF_REQUIRE_2FA` (default on; off in the local
  Docker setup); `check --deploy` warns when it is off.
- **AccessLog** (read-only in the admin): phone reveals in the panel and every opening of a
  client's page in the admin. Client lists in the admin show masked phones.
- **Staff notifications:** new and cancelled online bookings are emailed to
  `BOOKING_NOTIFY_EMAILS` and to the barber's account email; visits the owner enters or
  cancels for a barber are emailed to that barber. Staff emails show the client's phone
  masked, with a link to the panel. Bookings cannot be deleted in
  the admin (they are cancelled; old data is anonymized by `apply_retention`).

## Reminders and privacy (stage 5)

- **Reminders** (`apps/bookings/reminders.py`, command `send_reminders`, every 5
  min): offsets in `BOOKING_REMINDERS_MIN` (default 1440, 120). Only the nearest due
  reminder is sent; `Booking.last_reminder_min` is claimed by a conditional update before
  sending, so a reminder goes out once even with parallel or late runs. A reminder that fell
  due before the visit was confirmed is skipped. Failed reminders are not retried.
  Clients with `no_reminders` get none. The text has no manage link (only its hash is
  stored); it points to the confirmation SMS and the shop phone. Reminders do not count
  toward `SMS_DAILY_CAP`.
- **Retention** (`apps/privacy/retention.py`, command `apply_retention`, daily):
  anonymizes clients with no booking of any status in `DATA_RETENTION_MONTHS`, and deletes
  SMS log entries after `SMS_LOG_RETENTION_DAYS` (90), SMS code records after
  `VERIFICATION_RETENTION_DAYS` (30, never while pending) and access log entries after
  `ACCESS_LOG_RETENTION_MONTHS` (24). `--dry-run` only counts.
- **Anonymization** keeps bookings for statistics: name and email emptied, phone
  `anon-<id>`, SMS log (to their number or about their bookings), code records and
  consents deleted, manage and IP hashes cleared, admin history entries renamed to
  "anonymized client #id". Refused while the client has upcoming visits. Erased clients are read-only in
  the admin; the staff panel shows "data erased" and cannot reveal anything.
- **Data requests** in the admin (Clients): "Export data" (JSON of the client record with
  the no-reminders flag, bookings, consents, SMS log, SMS code records, and when staff
  opened the data; needs the change permission) and "Erase data" (with a confirmation
  page; needs the delete permission). Both go to `AccessLog`. Clients cannot be deleted in
  the admin, only erased. New bookings lock the client row (`client_for_booking`), so a
  booking and an anonymization of the same client cannot interleave.
- **Delivery reports:** with `SMSAPI_CALLBACK_TOKEN` set, every SMSAPI request carries
  `notify_url=SITE_URL/sms/delivery/<token>/`. SMSAPI calls it with GET and up to five
  comma-separated `MsgId`/`status` pairs, and expects the body `OK`. Status 404 marks the
  message delivered; 401, 402, 405, 406, 407 and 412 mark it not delivered; other codes are
  stored without changing the status, and a final status is never overwritten. A wrong
  token gives 404.
- **`cleanup_media`** (daily) deletes files in the upload folders (`RandomName`) that no
  record references and that are older than 24 h.
- Details for the owner: `docs/privacy.md`.

## Deployment (stage 6)

- `docker-compose.prod.yml`: `caddy` (HTTPS via Let's Encrypt, `www` redirect, serves
  `/media/` read-only with `nosniff` and `default-src 'none'`, answers 404 for `/healthz`,
  no access log), `web` (migrate, then Gunicorn; static files by WhiteNoise; healthcheck on
  `/healthz`), `db` (PostgreSQL 17, not published), `scheduler` (`run_scheduler`),
  `backup` (daily `pg_dump` and media tar streamed into `age` public-key encryption; the
  private key never touches the server; `pipefail`, a size floor, rotation only after a
  good backup, `.last-success` / `.last-failure` markers watched by a healthcheck and the
  daily `check_backups` job; `restore.sh` replaces the whole schema in one transaction), `media-init` (one-off `chown` of the uploads
  volume; other services mount it with `nocopy`). Logs rotated (json-file, 5 × 10 MB).
  Configuration: `.env.production` (`deploy/env.production.example`). One stack per server.
- `HealthzMiddleware` (first in `MIDDLEWARE`) answers `/healthz` before host validation and
  the HTTPS redirect, so container healthchecks work with production `ALLOWED_HOSTS`.
- **Scheduler** (`apps/core/scheduler.py`): `expire_holds` and `send_reminders` every 5
  minutes, `apply_retention`, `cleanup_media` and `check_backups` daily at
  `SCHEDULER_DAILY_AT` (not on the
  first day if started later). A failing job is logged and does not stop the others; all
  jobs are idempotent.
- **Login throttling** (`apps/staff/throttle.py`): failed password logins on the staff and
  admin login pages are stored as keyed hashes of username and IP (`LoginFailure`). An
  address over `STAFF_LOGIN_LIMIT_PER_USER` failures for one account, or
  `STAFF_LOGIN_LIMIT_PER_IP` in total, within 15 minutes is refused. The lock is per
  address so nobody can lock the staff out; many-address guessing still meets the 2FA
  lockout. Success clears the account's failures; `unlock_logins` clears by hand; rows
  older than a day are deleted by `apply_retention`.
- **Error emails** (`config/reporting.py`): to `ERROR_EMAILS`, message and traceback only
  (no request data or variables), long URL segments (tokens) masked, each error at most once
  per 10 minutes. Django's own error emails are switched off (they include request data).
- **No access logs** in Gunicorn or Caddy: request lines carry manage links, and client IPs
  are personal data. `MaskSecretsFilter` masks token-like path segments in every console
  log line (Django logs 4xx paths); Caddy's error log drops client address, URI and
  headers.
- CI validates the production compose file and the Caddyfile, builds the images, and runs
  a real backup (as another owner uid) and a failing one against a throwaway PostgreSQL.
- Operations: `docs/deployment.md`; adapting to a shop: `docs/customization.md`.

## Testing the site end to end (owner requirement)

The owner must be able to check that SMS, email and the other functions really work, both
locally and on a staging server, without guessing:
- **Pluggable SMS backend** (`SMS_BACKEND` in `.env`), like Django's email backends:
  - `console`: prints the SMS to the log;
  - `outbox`: stores sent SMS in the database and shows them on a dev-only page
    (`/dev/outbox/`, staff only, 404 unless `SMS_BACKEND=outbox`; production refuses it in
    `check --deploy` unless `SMS_ALLOW_FAKE_BACKEND` is set for a staging server), with the
    code readable there;
  - `smsapi`: real sending through SMSAPI.pl, with its `test` flag available for a dry run;
- **Email in development** goes to Mailpit (a local container with a web inbox at
  `localhost:8025`), so emails and `.ics` attachments can be opened and checked;
- **Test send command** `manage.py send_test_sms +48…` and `send_test_email` to check real
  provider credentials on a server before going live;
- **Delivery status**: SMSAPI delivery reports are stored per message (sent, delivered,
  failed) and visible in the admin;
- reminders and hold expiry can be triggered by hand (`manage.py send_reminders`,
  `expire_holds`) to test them without waiting for cron.

Delivered in stage 3 (SMS, email) and stage 5 (reminders, delivery reports).

## Privacy by design and by default

By default:
- only strictly necessary cookies (session, CSRF), so no cookie banner; public pages set none
  (the booking forms set only the CSRF cookie);
- language is chosen by URL prefix (`/pl/`, `/en/`), not by cookie;
- zero third-party requests: local fonts, a static map image (interactive map only on click),
  social networks as plain links;
- analytics and Meta Pixel off; if enabled, they run only after explicit consent;
- marketing consent is not pre-checked and is separate from the booking consent.

In the architecture:
- data minimization: first name and phone, no surname, no accounts;
- automatic anonymization of old data (`apply_retention`, `DATA_RETENTION_MONTHS`);
- export and erasure of a client's data in the admin;
- only hashes of tokens and codes in the database; phones and emails masked in logs;
- barbers see client phones masked; revealing one is written to `AccessLog`;
- admin: 2FA, path from `.env`; strict CSP, HSTS, secure cookies;
- all processors are in the EU, listed in `docs/privacy.md` (for data processing agreements);
- Privacy policy and booking terms templates in PL and EN.

## Security baseline (from stage 0)

- `DEBUG` is off everywhere except `dev`; `prod` refuses to start without `ALLOWED_HOSTS`,
  a long random `SECRET_KEY` and a non-default admin path.
- Strict first-party CSP and Permissions-Policy on every response (`SecurityHeadersMiddleware`);
  later integrations extend `CONTENT_SECURITY_POLICY` explicitly.
- `X-Frame-Options: DENY`, `nosniff`, `Referrer-Policy: same-origin`, COOP `same-origin`.
- Production: HTTPS redirect, HSTS, secure cookies; `/healthz` is exempt from the redirect.

## Roadmap

| Stage | Scope | Result |
|---|---|---|
| 0. Skeleton | Django project, uv, dev/prod settings, `.env.example`, Docker Compose, ruff, pytest, CI, i18n PL/EN with URL prefixes, `base.html`, CSS tokens | `docker compose up` shows an empty page in two languages; tests green |
| 1. Catalog and landing | `SiteSettings`, `Service`, `Barber`, `BarberService` + admin; landing (hero, services, barbers, gallery, contacts, map on click); `seed_demo`; SEO (Schema.org `HairSalon`, hreflang, sitemap) | Landing filled from the admin in PL and EN |
| 2. Scheduling and slots | `WorkingHours`, `ScheduleException`, `slots.py` fully unit-tested; `GET /api/slots` | Correct slots with hours, breaks and buffers |
| 3. Booking and SMS code (MVP core) | Wizard (works without JS); `Booking` with exclusion constraint and hold; verification with limits and +48; SMSAPI, SMTP email with `.ics`; manage page by token; `Consent`; legal pages; Playwright e2e | A client can book, verify by code, get confirmation and cancel; SMS and email checkable via outbox page, Mailpit and test-send commands |
| 4. Staff | Day calendar `/staff/`, owner/barber roles, manual booking; `completed` / `no_show`; masked phones, `AccessLog`, 2FA; staff notifications | The shop runs fully on the system |
| 5. Reminders and privacy | cron `send_reminders` (24 h, 2 h), `expire_holds`, `apply_retention`, `cleanup_media` (orphaned uploads left by rolled-back transactions); export and anonymization; `docs/privacy.md` | Fewer no-shows; RODO compliance |
| 6. Deployment | Caddy, Gunicorn, WhiteNoise, encrypted backups, error monitoring; `docs/deployment.md`, `docs/customization.md` | Template deployable for a new shop |

Later (outside the MVP): Google review request after a visit, Booksy CSV import, cookieless
analytics, optional deposit, multi-tenancy.

## Working process

Each stage starts only with the owner's consent. After a stage, an independent read-only
reviewer checks it; findings are fixed and re-reviewed until it passes.
