# Deployment

How to put the site on a server for one barbershop. Written for whoever sets it up: a
developer, the owner's IT helper, or an AI assistant following it step by step.

Nothing here depends on a particular hosting company. You need one Linux server (VPS) in
the EU with Docker, and a domain.

## What runs

```
Internet ──► caddy (HTTPS, certificates, /media/ files)
                │
                ▼
             web (Gunicorn + Django, static files via WhiteNoise)
                │
                ▼
             db (PostgreSQL 17)

scheduler  runs the periodic jobs (holds, reminders, retention, media cleanup, backup check)
backup     encrypted daily dumps of the database and the images into ./backups
media-init one-off at start: makes the image volume writable for the app
```

All of it is in [`docker-compose.prod.yml`](../docker-compose.prod.yml), configured by one
file, `.env.production` (template: [`deploy/env.production.example`](../deploy/env.production.example)).

## 1. Before you start

- **Server:** a VPS in the EU (GDPR), 2 GB RAM, 1–2 vCPU, 20 GB disk is plenty. Ubuntu 24.04
  or Debian 12. Examples: Hetzner (Germany/Finland), OVHcloud (France/Poland), or a Polish
  provider. Sign a data processing agreement (DPA) with the provider.
- **Domain:** an `A` record (and `AAAA` for IPv6) for `barber.example.pl` pointing at the
  server, and optionally `www.barber.example.pl` (Caddy redirects `www` to the main name).
- **SMSAPI.pl:** an account, an OAuth token with SMS permission
  (Panel → API settings → OAuth tokens), and, if wanted, a registered sender name
  (takes a few days). Sign their DPA.
- **Email:** SMTP credentials from an EU provider (Brevo, Mailgun EU, or the host's mail),
  with SPF/DKIM set for the sending domain. Sign their DPA.
- **Backup key:** create an encryption key pair on your own computer (not the server) with
  [age](https://age-encryption.org) (`age-keygen`; packages exist for Windows, macOS and
  Linux). With Docker and a checkout of this repository instead:

  ```bash
  docker build -t barber-backup deploy/backup && docker run --rm --entrypoint age-keygen barber-backup
  ```

  The output holds the **private key** (`AGE-SECRET-KEY-…`) and the **public key** (`age1…`).
  Keep the private key safe and off the server (password manager plus a printed copy).
  Without it backups cannot be read; whoever holds it can read them. Only the public key
  goes into `.env.production`.

## 2. Prepare the server

```bash
# as root, once
apt update && apt upgrade -y
apt install -y ca-certificates curl git ufw unattended-upgrades
curl -fsSL https://get.docker.com | sh          # Docker Engine + compose plugin
ufw allow OpenSSH && ufw allow 80 && ufw allow 443 && ufw enable
adduser --disabled-password barber && usermod -aG docker barber
```

Log in by SSH key only (`PasswordAuthentication no` in `/etc/ssh/sshd_config`).

## 3. Install

```bash
su - barber
git clone https://github.com/<you>/barber_template.git site && cd site
cp deploy/env.production.example .env.production
chmod 600 .env.production
mkdir -p backups                                  # owned by you: backups land here
id -u && id -g                                    # put these in BACKUP_UID / BACKUP_GID
nano .env.production
```

Fill in every value without a default:

| Setting | What |
|---|---|
| `SITE_DOMAIN`, `SITE_URL`, `DJANGO_ALLOWED_HOSTS` | the domain, e.g. `barber.example.pl`, `https://barber.example.pl` |
| `ACME_EMAIL` | email for Let's Encrypt notices |
| `DJANGO_SECRET_KEY` | `python3 -c "import secrets; print(secrets.token_urlsafe(64))"` |
| `DJANGO_ADMIN_URL` | a secret path such as `panel-7f3k2/` |
| `POSTGRES_PASSWORD` | `python3 -c "import secrets; print(secrets.token_hex(24))"` (letters and digits only) |
| `SMSAPI_TOKEN`, `SMSAPI_SENDER` | from SMSAPI |
| `SMSAPI_CALLBACK_TOKEN` | `python3 -c "import secrets; print(secrets.token_urlsafe(32))"` (delivery reports) |
| `EMAIL_URL`, `DEFAULT_FROM_EMAIL` | e.g. `smtp+tls://user:pass@smtp.example.eu:587` |
| `BOOKING_NOTIFY_EMAILS` | who hears about new and cancelled bookings |
| `ERROR_EMAILS` | who hears about server errors (developer) |
| `BACKUP_AGE_RECIPIENT` | the public key `age1…` |
| `BACKUP_UID`, `BACKUP_GID` | your user's ids from `id -u` / `id -g` (owner of the backup files) |

Everything else has sensible defaults; see `.env.example` for the full list (booking rules,
limits, reminders, retention).

Start it:

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production up -d --build
docker compose -f docker-compose.prod.yml --env-file .env.production ps -a
```

To type less, add an alias: `alias dc='docker compose -f docker-compose.prod.yml --env-file .env.production'`
(run it from the `site` folder; the rest of this page uses `dc`).

The first start builds the images, migrates the database and gets the HTTPS certificate
(port 80 must be reachable for that). `web`, `db` and `caddy` should show `healthy` or
`running`; `media-init` shows `exited (0)`, which is correct. `backup` shows `healthy`
until a day passes without a good backup.

## 4. First setup

```bash
dc exec web python manage.py check --deploy          # must say: no issues
dc exec web python manage.py createsuperuser         # the owner's account
```

1. Open `https://<domain>/<DJANGO_ADMIN_URL>` and log in. The first login asks you to set
   up an authenticator app (Google Authenticator, Aegis, 1Password, …): add an account in
   the app by typing the key shown on the page (or opening the `otpauth://` link on the
   phone), then enter the 6-digit code.
2. Fill in **Site settings** (name, address, phone, hours, photos, map), **Services**,
   **Barbers** (with their working hours) and optionally the **Gallery**. See
   [customization.md](customization.md).
3. Staff accounts: create a user per barber, link it on the barber's page (*staff account*)
   and let the barber log in at `/pl/personel/` **together with you** the first time (the
   first login sets up their authenticator).
4. Read the privacy policy and terms (`/pl/polityka-prywatnosci/`, `/pl/regulamin/`). They
   are templates: adjust them (ideally with a lawyer) and set `LEGAL_TEXT_VERSION`.

## 5. Check that it really works

```bash
dc exec web python manage.py send_test_sms +48XXXXXXXXX     # your own phone
dc exec web python manage.py send_test_email you@example.pl
```

Then book a visit on the site with your own phone: you should get the code, the
confirmation SMS and (with an email) the confirmation email with a calendar file; the shop
gets a notification email. In the admin, **SMS messages** shows each SMS; with
`SMSAPI_CALLBACK_TOKEN` set, the status changes to *delivered* within a minute or two.
Cancel the test visit with the link from the SMS.

Reminders: book a visit for 3 hours ahead; about an hour later (2 h before) the reminder
SMS arrives. Jobs can also be run by hand, e.g. `dc exec web python manage.py send_reminders`.

## 6. Backups

- Every day at `BACKUP_AT` (03:15, local time) the `backup` container writes two
  encrypted files into `./backups/` on the server: `db-<date>.dump.age` and
  `media-<date>.tar.age`, owned by `BACKUP_UID`. After a good backup only the last
  `BACKUP_KEEP_DAYS` (14) days of backups are kept; a failed backup deletes nothing.
- **Failures are visible:** a failed run logs `backup FAILED` (`dc logs backup`) and
  leaves a `.last-failure` marker; the scheduler's `check_backups` (daily at
  `SCHEDULER_DAILY_AT`, 03:30, after the backup) emails `ERROR_EMAILS` the same morning, and
  again every day while no good backup is newer. A night with no run at all (the
  `backup` container stopped or restarting) is emailed the next morning, when the last
  good backup is over `BACKUP_MAX_AGE_HOURS` (26) old; the container also turns
  `unhealthy` then (`dc ps`). If a run takes longer than 15 minutes, move
  `SCHEDULER_DAILY_AT` later.
- Run one now: `dc exec backup backup.sh now` (it exits with an error if anything failed).
- **Copy them off the server.** A backup on the same disk does not survive losing the
  server. Use EU object storage (or the provider's backup space) with two settings made
  on the storage side, not on the server:
  - a **lifecycle rule** that deletes files older than `BACKUP_KEEP_DAYS` + 1 days (15),
    so the copy holds about the same two weeks as the server (older backups would keep
    data of clients erased since). With versioning or object lock, also expire old
    (noncurrent) versions after the same days and keep any lock period no longer, or
    deleted files stay as old versions forever;
  - server credentials that **can add files but not delete or overwrite them**
    (write-only key, or object lock / versioning). Then someone who breaks into the
    server, or an emptied `./backups` folder, cannot destroy the off-site copies.

  Copy from your user's crontab (`crontab -e`), e.g. every night at 04:00:

  ```cron
  0 4 * * * rclone copy --immutable --include '*.age' ~/site/backups remote:barber
  ```

  `--include '*.age'` copies only finished backups (not the status markers, which change
  every night, nor a backup still being written). `rclone copy` only adds files; never use `rsync --delete` or `rclone sync` here, as
  they would mirror a wiped server onto the copy. The files are encrypted, so the storage
  provider cannot read them.
- **Test a restore** after setting up, and then a few times a year:

  ```bash
  # copy the private key to the server temporarily: ~/backup-key.txt (chmod 600)
  dc stop web scheduler
  dc run --rm -v ~/backup-key.txt:/key.txt:ro backup \
     restore.sh db /backups/db-<date>.dump.age
  dc run --rm -v ~/backup-key.txt:/key.txt:ro -v barber_media:/restore backup \
     restore.sh media /backups/media-<date>.tar.age
  dc start web scheduler
  shred -u ~/backup-key.txt
  ```

  The database restore replaces the whole database with the backup (tables created after
  it are dropped too) in one transaction: if it fails, the database stays as it was. The
  images restore gives the files to the application user.

  To move to a new server: install as above, start once, then restore both files.

## 7. Updates

```bash
cd ~/site
dc exec backup backup.sh now                 # a fresh backup first
git pull
dc up -d --build                             # migrations run on start
dc exec web python manage.py check --deploy
```

If something breaks: `git checkout <previous commit>`, `dc up -d --build`, and if the
update changed the database, restore the backup taken just before it (section 6; it
replaces the whole database, so a later update migrates cleanly again).

## 8. Monitoring

- **Errors:** set `ERROR_EMAILS`. Each server error is emailed once per 10 minutes, with
  the message and traceback only: no form data or variables, secret parts of URLs masked.
  An exception message itself can name a value, so send these emails to the developer
  only.
- **Uptime:** use any external monitor (or a self-hosted Uptime Kuma) on
  `https://<domain>/pl/`; `/healthz` is for the containers and answers 404 from outside.
- **Logs:** `dc logs --tail 200 web`, `dc logs scheduler`, `dc logs backup`. There are no
  access logs; booking links in logged paths are masked and Caddy's error log drops client
  addresses and paths. Container logs are rotated (5 × 10 MB per container).
- **Disk:** `df -h` and `du -sh ./backups` now and then.
- **Certificates** renew automatically (Caddy).

## 9. Security in place

- HTTPS only (HSTS), strict Content Security Policy, secure cookies.
- Admin at a secret path; admin and staff panel need password + authenticator code.
- Password guessing: an address that fails `STAFF_LOGIN_LIMIT_PER_USER` (10) times for one
  account, or `STAFF_LOGIN_LIMIT_PER_IP` (30) times in total, within 15 minutes is refused
  for the rest of the 15 minutes. The lock is per address, so a stranger cannot lock the
  staff out. Five wrong authenticator codes lock the account's second step for 15 minutes.
  Locked out by mistake: `dc exec web python manage.py unlock_logins [<username>]`.
- Booking and SMS abuse limits (see `.env.example`).
- PostgreSQL is not exposed outside the Docker network.

Lost authenticator: another owner removes the device in the admin, or on the server:
`dc exec web python manage.py reset_2fa <username>` (change the password too).

## 10. Staging server (optional)

A second copy for testing, on its own server (two copies of this stack cannot share one
server: same project name and volumes, and both need ports 80 and 443), with fake SMS: `SMS_BACKEND=outbox` and
`SMS_ALLOW_FAKE_BACKEND=True` in its `.env.production`. SMS then appear at `/dev/outbox/`
(staff only) instead of being sent. Do not use real client data there.

## 11. Trying the production stack on your own computer

```
SITE_DOMAIN=localhost  SITE_URL=https://localhost:8443  DJANGO_ALLOWED_HOSTS=localhost
HTTP_PORT=8080  HTTPS_PORT=8443  SMS_BACKEND=outbox  SMS_ALLOW_FAKE_BACKEND=True
EMAIL_URL=consolemail://
```

`docker compose -p barber-local -f docker-compose.prod.yml --env-file .env.production up -d --build`,
then open `https://localhost:8443/pl/`. Caddy uses its own local certificate authority, so
the browser warns about the certificate: accept it for this test. Antivirus programs that
inspect HTTPS (Kaspersky, for example) may block such a local certificate completely; test
with `curl -k` then, or pause HTTPS scanning for `localhost`. The browser test accepts it
with `E2E_INSECURE=1`. With non-standard ports
the http→https redirect points to port 443; type the https address directly. Demo content:
`… exec web python manage.py seed_demo --force`.

## 12. Troubleshooting

| Symptom | Likely cause |
|---|---|
| No certificate, Caddy log shows ACME errors | DNS not pointing at the server yet, or port 80 closed |
| "Bad Request (400)" | the domain is missing from `DJANGO_ALLOWED_HOSTS` |
| "Forbidden (403) CSRF" on forms | `SITE_URL` or `DJANGO_ALLOWED_HOSTS` does not match the address in the browser |
| web restarts with `ImproperlyConfigured` | a required setting is missing or invalid; `dc logs web` says which |
| SMS not sent, the SMS log shows an SMSAPI error | 101: wrong `SMSAPI_TOKEN`; 13: invalid number; 14: sender name not approved yet |
| Images do not show | `dc ps -a` shows `media-init` failed; check `dc logs media-init` |
| `backup` is `unhealthy` | `dc logs backup`: wrong `BACKUP_AGE_RECIPIENT`, full disk, or the database was down; run `dc exec backup backup.sh now` |
| Staff cannot log in: "too many failed logins" | wait 15 minutes or `dc exec web python manage.py unlock_logins <username>` |
| Emails not arriving | `send_test_email`; check SPF/DKIM and the provider's log |

## 13. Go-live checklist

- [ ] `check --deploy` reports no issues
- [ ] HTTPS works, `www` redirects, http redirects to https
- [ ] Test SMS and test email arrive; a full test booking and cancellation work
- [ ] Delivery reports show *delivered*
- [ ] Owner and every barber have logged in once and set up the authenticator
- [ ] Site settings, services, barbers, hours, photos filled in, in PL and EN
- [ ] Privacy policy and terms reviewed; `LEGAL_TEXT_VERSION` set
- [ ] DPAs signed: hosting, SMSAPI, email provider, backup storage
- [ ] Backup ran, is copied off the server (add-only key, 15-day lifecycle rule), and a restore was tested
- [ ] `ERROR_EMAILS` set; an uptime monitor watches the site
- [ ] Demo data removed (do not run `seed_demo` on the real server)
