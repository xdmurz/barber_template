# Customization

How to adapt the template to a particular barbershop. Most of it is done in the admin,
without touching code; the rest is a few clearly marked files.

## 1. Content (admin, no code)

Admin at `https://<domain>/<DJANGO_ADMIN_URL>`.

| Admin section | What it controls |
|---|---|
| **Site settings** | shop name, tagline and "about" text (PL/EN), address, phone, email, opening hours (PL/EN), Facebook and Instagram links, hero photo, map image, map link and optional interactive map (OpenStreetMap or Google embed link) |
| **Services** | name and description (PL/EN), duration, price (optionally "from"), visible or not, order |
| **Barbers** | name, photo, bio (PL/EN), services they do (with their own duration or price if different), staff account, active or not |
| **Working hours** | per barber and weekday; several rows per day for split shifts |
| **Schedule exceptions** | days off, holidays, changed hours, breaks: per barber or for the whole shop |
| **Gallery** | photos with descriptions (PL/EN), order |

Photos can be any JPEG/PNG/WebP up to 8 MB; they are resized to at most 2000 px, converted
to WebP and stripped of metadata (GPS and the like). An empty English field falls back to
the Polish text.

Polish public holidays are closed automatically (`BOOKING_CLOSED_ON_PUBLIC_HOLIDAYS`);
to open on one, add shop-wide hours for that date as a schedule exception.

## 2. Booking rules (`.env.production`)

| Setting | Default | Meaning |
|---|---|---|
| `BOOKING_SLOT_STEP_MIN` | 15 | slots start every N minutes |
| `BOOKING_MIN_LEAD_TIME_MIN` | 60 | earliest booking, minutes from now |
| `BOOKING_MAX_DAYS_AHEAD` | 30 | how far ahead clients can book |
| `BOOKING_BUFFER_MIN` | 0 | free minutes kept after each visit |
| `BOOKING_CANCEL_NOTICE_MIN` | 120 | online cancellation allowed until N minutes before |
| `BOOKING_REMINDERS_MIN` | 1440,120 | SMS reminders N minutes before; empty = none |
| `BOOKING_PHONE_PREFIXES` | +48 | country codes accepted online (staff can enter any) |
| `DATA_RETENTION_MONTHS` | 24 | months without a booking before client data is erased |

Restart after changes: `dc up -d`. The full list with abuse limits is in `.env.example`.

## 3. Look and feel

- **Colours, fonts, spacing:** [`static/css/tokens.css`](../static/css/tokens.css) is the
  one file to edit for a rebrand. Change the palette variables (`--color-*`); keep enough
  contrast (text on background at least 4.5:1). `--color-neon` is the call-to-action colour.
- **Display font:** the headings use a self-hosted font in `static/fonts/`. To change it,
  put the new `.woff2` file there (with its licence), update the `@font-face` rule and
  `--font-display` in `tokens.css`. Do not link Google Fonts or other CDNs: that would send
  visitors' IP addresses to a third party and the Content Security Policy blocks it anyway.
  Body text uses the system font.
- **Layout and sections:** `templates/core/home.html` (landing page), `templates/base.html`
  (header and footer), `static/css/components.css`. Booking pages: `templates/booking/`,
  `static/css/booking.css`. Staff panel: `templates/staff/`, `static/css/staff.css`.
- No inline `<style>` or `<script>`, and no external scripts: the Content Security Policy
  forbids them. Put CSS in `static/css/` and JavaScript in `static/js/`.

After changing static files on the server: `dc up -d --build` (the image collects them).

## 4. Texts and translations

- Page texts are in the templates, written in English and translated to Polish in
  `locale/pl/LC_MESSAGES/django.po`. SMS and email texts are there too (search for
  `booking confirmed`, `reminder of your visit`, …) and in `templates/emails/`.
- After editing templates or Python texts:

  ```bash
  docker compose exec web python manage.py makemessages -l pl -l en --ignore=.venv
  # translate new or changed entries in locale/pl/LC_MESSAGES/django.po (remove "fuzzy")
  docker compose exec web python manage.py compilemessages --ignore=.venv
  ```

- **SMS length:** one SMS holds 160 characters without Polish letters (they are replaced
  automatically, `SMS_ASCII_ONLY`). Long shop or service names can push a message to two
  SMS; keep SMS texts short.
- **Legal texts:** `templates/core/legal/privacy_pl.html`, `privacy_en.html`, `terms_pl.html`,
  `terms_en.html`. They fill in the shop's name, address and settings (retention, notice
  period) automatically. After changing them, set a new `LEGAL_TEXT_VERSION` (e.g. the
  date): each client's consent records which version they accepted.

## 5. Another language

Adding a language (e.g. Ukrainian) takes a developer:

1. add it to `LANGUAGES` in `config/settings/base.py`;
2. add `*_uk` columns next to `*_pl` / `*_en` in the models (services, barbers, site
   settings, gallery) and `makemigrations`;
3. `makemessages -l uk`, translate, `compilemessages`;
4. add translated URL paths (they come from the `.po` file) and the language switcher entry
   in `templates/base.html`.

## 6. Integrations

- **Facebook / Instagram:** links only (Site settings). No pixel or SDK by default: they
  need consent and a cookie banner.
- **Map:** a static image by default; the interactive map loads from OpenStreetMap or
  Google only after a click.
- **Analytics:** none. If the shop insists, prefer a cookieless, EU-hosted tool and extend
  `CONTENT_SECURITY_POLICY` in the settings for its domain only.

## 7. Second shop

The template serves one shop per installation. For another shop, deploy a second copy on
its own server, with its own domain, `.env.production` and database. Two copies on one
server would share the compose project, volumes and ports 80/443; that needs a shared
reverse proxy and separate project names, which this template does not set up.
