# Privacy and personal data (RODO / GDPR)

This page is for the shop owner (the data controller) and whoever runs the site. It lists
what personal data the site stores, for how long, who processes it, and how to answer a
client's request. It is a technical description, not legal advice: review it with a lawyer
or data protection adviser before going live, and adapt the public privacy policy
(`templates/core/legal/privacy_pl.html`, `privacy_en.html`) to match.

## What is stored

| Data | Where | Why (legal basis) | How long |
|---|---|---|---|
| First name, phone (E.164), optional email, language | `Client` | Booking, SMS code, messages about the visit (art. 6(1)(b)) | Until no booking for `DATA_RETENTION_MONTHS` (24), then anonymized |
| Visits: service, barber, time, price, status | `Booking` | The booking itself; the shop's statistics | Kept; after anonymization they no longer point to a person |
| Unconfirmed booking (code never entered) | `Booking`, `Client` | Holding the time while the code is entered | Deleted after 24 h (`expire_holds`) |
| Hash of the SMS code, attempts, phone; the form's name and email until the code is verified (then emptied) | `PhoneVerification` | Phone verification | Deleted `VERIFICATION_RETENTION_DAYS` (30) after the booking was made |
| SMS log: phone, text (codes and links masked with a real provider), status, delivery report | `SmsMessage` | Proof of sending, abuse limits, delivery problems (art. 6(1)(f)) | Deleted after `SMS_LOG_RETENTION_DAYS` (90) |
| Keyed hash of the IP address (the address cannot be read back) | `Booking.ip_hash`, `SmsMessage.ip_hash` | Abuse limits (art. 6(1)(f)) | With the booking / SMS log; cleared on anonymization |
| Consent: kind, text version, date | `Consent` | Proof of consent (art. 7(1)) | As long as the client's data; deleted on anonymization |
| Staff access log: who revealed a phone, opened, exported or erased a client | `AccessLog` | Accountability (art. 5(2)) | Deleted after `ACCESS_LOG_RETENTION_MONTHS` (24) |
| Manage link | only a SHA-256 hash in `Booking.manage_token_hash` | Lets the client cancel | Cleared on anonymization |
| Admin history: which staff member changed which record, with the record's name (for a client: first name and masked phone) | `django_admin_log` | Accountability | Client names are replaced with "anonymized client #id" on anonymization |
| Failed staff logins: keyed hashes of the username and the IP address | `LoginFailure` | Protection against password guessing (art. 6(1)(f), art. 32) | Deleted after 1 day |
| Encrypted backups of all of the above and the uploaded images | `./backups` on the server, copied off-site | Recovery after failure (art. 32(1)(c)) | `BACKUP_KEEP_DAYS` (14) days on the server, `BACKUP_KEEP_DAYS` + 1 (15) days in the off-site copy (storage lifecycle rule, old versions included); erased data disappears from backups after that |
| Container logs: errors and warnings, with booking links masked; no access log, no client IPs | Docker logs | Operation | Rotated, at most 5 × 10 MB per container |

Not stored: surnames, accounts or passwords of clients, IP addresses in readable form,
cookies other than session and CSRF, analytics, access logs. Caddy's error log drops the
client address and the requested path.

## Anonymization

`anonymize_client` (used by `apply_retention` and by the admin action) does this in one
transaction:

- the client's first name and email are emptied, the phone becomes `anon-<id>`, and
  `anonymized_at` is set;
- their SMS log entries (to their number or about their bookings), SMS code records and
  consents are deleted;
- the admin history keeps the changes but shows "anonymized client #id" instead of the name;
- the manage-link hash and the IP hash of their bookings are cleared;
- the bookings stay (service, barber, time, price, status) for statistics.

A client with an upcoming visit is never anonymized: cancel the visit first. If the same
person books again later, a new client record is created.

## Scheduled jobs

Run from cron (see README → "Scheduled jobs, reminders and privacy"):

- `apply_retention`, daily. `--dry-run` shows what it would do.
- `expire_holds`, every 5 minutes.
- `cleanup_media`, daily: deletes uploaded images no record uses.
- `send_reminders`, every 5–10 minutes. Reminders are part of the service the client booked
  (art. 6(1)(b)). Set `BOOKING_REMINDERS_MIN=` (empty) to turn them off.

## Answering a client's request

Identify the person first: the request should come from the phone number or email stored
for them (for example, call back the stored number). Answer within one month (art. 12(3)).

- **Access / copy / portability (art. 15, 20):** admin → Clients → select the client →
  "Eksportuj dane (JSON, jeden klient)". The JSON file holds the client record, bookings,
  consents, SMS log, SMS code records and when staff opened the data (needs the "change
  client" permission). Send it by a channel the client agrees to.
- **Erasure (art. 17):** admin → Clients → select → "Usuń dane (anonimizacja)" → confirm.
  Refused while the client has upcoming visits: cancel them in the staff panel first.
- **Rectification (art. 16):** edit the client's first name or email in the admin. The phone
  is the client's identity: for a new number, the client simply books with it.
- **Objection to SMS reminders:** tick "no SMS reminders" on the client's page in the
  admin. Messages the booking needs (code, confirmation, cancellation) are still sent.

Every export and erasure is written to the access log (admin → Access log).

## Processors

All must be in the EU/EEA and need a data processing agreement (art. 28):

| Processor | Data | Notes |
|---|---|---|
| SMSAPI.pl (LINK Mobility Poland) | phone, SMS text | sends codes, confirmations, reminders; delivery reports |
| Email provider (SMTP, chosen by the shop) | client email, message text | only for clients who give an email; staff notifications |
| Hosting provider (to be chosen; EU only) | everything in the database, logs and backups | servers in the EU |
| Off-site backup storage (to be chosen; EU only) | encrypted database dumps and image archives | encrypted on the server before upload; the provider cannot read them |

No third-party scripts, fonts or trackers are loaded. The interactive map loads from its
provider only after the visitor clicks it.

## Security measures (art. 32), in short

- staff log in with a password and a one-time code (TOTP); the admin path is secret;
- barbers see phones masked, and every reveal is logged;
- only hashes of SMS codes and manage links are stored;
- phones are masked in logs and in staff emails;
- HTTPS with HSTS, a strict Content Security Policy, and secure cookies;
- staff and admin logins throttled against password guessing;
- encrypted backups (the decryption key is kept off the server), tested restores
  (docs/deployment.md), plus a breach procedure: notify UODO within 72 hours (art. 33).

## Records of processing (art. 30)

Small shops are often exempt, but processing of client data for bookings is regular, so
keeping a short record is recommended. The table above can serve as its base: purposes,
categories of data and people, recipients, retention, security measures.
