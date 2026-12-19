#!/bin/sh
# Encrypted backups: the database (pg_dump custom format) and the uploaded images, each
# streamed straight into `age`, so no unencrypted copy touches the disk. Only the public
# key (BACKUP_AGE_RECIPIENT) is on the server; the private key stays with the owner.
#
#   backup.sh now     one backup; exits non-zero if anything failed
#   backup.sh daily   every day at BACKUP_AT (local time, TZ), forever
#   backup.sh health  container healthcheck: a good backup in the last 26 hours (or the
#                     container started less than 26 hours ago)
#
# Old files are deleted only after a successful backup, so a broken dump never rotates
# the last good ones away. `.last-success` holds the time of the last good backup and
# `.last-failure` that of the last failed one; the container healthcheck and the
# scheduler's daily check_backups job watch them (both files are world-readable: they hold
# only a time, and the scheduler reads them as another user).
set -eu
set -o pipefail

: "${BACKUP_AGE_RECIPIENT:?BACKUP_AGE_RECIPIENT (age public key) is required}"
KEEP_DAYS="${BACKUP_KEEP_DAYS:-14}"
case "$KEEP_DAYS" in
'' | *[!0-9]* | 0*)
	# No leading zero: shell arithmetic would read 014 as octal and 08 as an error.
	echo "BACKUP_KEEP_DAYS must be a whole number of days (1 or more, no leading 0), got '$KEEP_DAYS'" >&2
	exit 2
	;;
esac
AT="${BACKUP_AT:-03:15}"
OWNER="${BACKUP_UID:-1000}:${BACKUP_GID:-1000}"
DIR=/backups
# An encrypted dump of this application's database is never this small.
MIN_DB_BYTES=4096

mark() {
	date +%s > "$DIR/$1"
	chown "$OWNER" "$DIR/$1"
	chmod 644 "$DIR/$1"
}

backup_now() {
	stamp=$(date +%Y%m%d-%H%M%S)
	umask 077
	db="$DIR/db-$stamp.dump.age"
	media="$DIR/media-$stamp.tar.age"
	# On exit: partial files of a failed run are removed (after success they are gone),
	# and a failure is recorded for check_backups.
	trap 'rc=$?; rm -f "$db.part" "$media.part"; [ "$rc" -eq 0 ] || mark .last-failure' EXIT
	pg_dump --format=custom --no-owner | age -r "$BACKUP_AGE_RECIPIENT" -o "$db.part"
	size=$(wc -c < "$db.part")
	if [ "$size" -lt "$MIN_DB_BYTES" ]; then
		echo "database dump is only $size bytes: refusing it" >&2
		rm -f "$db.part"
		exit 1
	fi
	tar -C /media -cf - . | age -r "$BACKUP_AGE_RECIPIENT" -o "$media.part"
	mv "$db.part" "$db"
	mv "$media.part" "$media"
	# Readable by the host user who copies backups off the server (BACKUP_UID).
	chown "$OWNER" "$db" "$media"
	chmod 600 "$db" "$media"
	mark .last-success
	# Rotation only after a good backup: files older than KEEP_DAYS days less 3 hours go,
	# so exactly KEEP_DAYS daily backups stay although run times shift by minutes from
	# night to night and by an hour when the clocks change.
	find "$DIR" -maxdepth 1 -name '*.age' -mmin "+$((KEEP_DAYS * 1440 - 180))" -delete
	find "$DIR" -maxdepth 1 -name '*.part' -mmin +240 -delete
	echo "backup $stamp done ($size bytes database)"
}

case "${1:-daily}" in
health)
	limit=$((26 * 3600))
	now=$(date +%s)
	if [ -f "$DIR/.last-success" ]; then
		[ $((now - $(cat "$DIR/.last-success"))) -lt "$limit" ]
	else
		[ $((now - $(stat -c %Y /proc/1))) -lt "$limit" ]
	fi
	;;
now)
	backup_now
	;;
daily)
	case "$AT" in
	[01][0-9]:[0-5][0-9] | 2[0-3]:[0-5][0-9]) ;;
	*)
		echo "BACKUP_AT must look like 03:15, got '$AT'" >&2
		exit 2
		;;
	esac
	echo "daily backups at $AT ($(date +%Z)), kept $KEEP_DAYS days"
	last=""
	while true; do
		today=$(date +%Y-%m-%d)
		if [ "$(date +%H:%M)" = "$AT" ] && [ "$last" != "$today" ]; then
			# A separate process, so `set -e` applies inside it (it would not here).
			if "$0" now; then :; else echo "backup FAILED" >&2; fi
			last=$today
		fi
		sleep 20
	done
	;;
*)
	echo "usage: backup.sh now|daily" >&2
	exit 2
	;;
esac
