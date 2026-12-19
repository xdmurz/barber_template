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
   PostgreSQL           cron → send_reminders, expire_holds, apply_retention
        │
   External services (EU): SMSAPI.pl, SMTP provider
```

## Repository layout

```
barber_template/
├── pyproject.toml, uv.lock, manage.py, .env.example
├── Dockerfile, docker-compose.yml, Caddyfile (stage 6)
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
Client            first_name, phone (E.164), email?, language, created_at, last_visit_at
Booking           client, barber, service, starts_at, ends_at (UTC), language,
                  status (pending_verification | confirmed | cancelled | completed | no_show),
                  hold_expires_at, manage_token_hash, created_at
PhoneVerification booking, phone, code_hash, attempts, sent_count, expires_at, verified_at
Consent           client, kind (booking | marketing), text_version, given_at, withdrawn_at
AccessLog         who opened which personal data, and when
```

**No double booking:** a PostgreSQL `ExclusionConstraint` forbids overlapping
`[starts_at, ends_at)` ranges for the same barber among bookings in status
`pending_verification` or `confirmed`.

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
   the barber and owner are notified. Wrong code → retry within the attempt limit.
6. No code within 10 minutes → `expire_holds` releases the slot.

**OTP and SMS budget protection:**
- the code lives 5 minutes; only its hash is stored; comparison is constant-time;
- at most 5 attempts; resend no sooner than 60 s; at most 3 SMS per booking;
- rate limits per phone number and per IP, hourly and daily;
- only **+48** numbers by default (country list configurable): protection from SMS pumping;
- honeypot field in the form; no Google reCAPTCHA.

## Testing the site end to end (owner requirement)

The owner must be able to check that SMS, email and the other functions really work, both
locally and on a staging server, without guessing:
- **Pluggable SMS backend** (`SMS_BACKEND` in `.env`), like Django's email backends:
  - `console`: prints the SMS to the log;
  - `outbox`: stores sent SMS in the database and shows them on a dev-only page
    (`/dev/outbox/`, staff only, disabled in production), with the code readable there;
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
- only strictly necessary cookies (session, CSRF), so no cookie banner; public pages set none;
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
