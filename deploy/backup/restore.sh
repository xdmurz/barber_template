#!/bin/sh
# Restore a backup. The private key is needed: mount it only for the restore.
#
#   dc stop web scheduler
#   dc run --rm -v ~/backup-key.txt:/key.txt:ro backup restore.sh db /backups/db-<stamp>.dump.age
#   dc run --rm -v ~/backup-key.txt:/key.txt:ro -v barber_media:/restore backup \
#       restore.sh media /backups/media-<stamp>.tar.age
#   dc start web scheduler
#
# "db" replaces the whole database schema with the backup in one transaction: tables added
# after the backup are dropped too, and if anything fails the database is left as it was.
# "media" unpacks the images into /restore (the media volume, read-write) and gives them
# to the application user (uid 1000).
set -eu
set -o pipefail
KEY=/key.txt
[ -r "$KEY" ] || { echo "mount the private key at $KEY" >&2; exit 2; }
[ -r "${2:-}" ] || { echo "backup file not found: ${2:-}" >&2; exit 2; }
case "${1:-}" in
db)
	dump=$(mktemp)
	sql=$(mktemp)
	trap 'rm -f "$dump" "$sql"' EXIT
	age -d -i "$KEY" "$2" > "$dump"
	# The whole script is written before anything touches the database, so a broken
	# backup file stops here. Then: empty the schema and load the dump, in one transaction.
	echo "DROP SCHEMA public CASCADE; CREATE SCHEMA public;" > "$sql"
	pg_restore --no-owner -f - "$dump" >> "$sql"
	psql -X -q -v ON_ERROR_STOP=1 --single-transaction -d "$PGDATABASE" -f "$sql" >/dev/null
	;;
media)
	[ -d /restore ] || { echo "mount the media volume at /restore" >&2; exit 2; }
	age -d -i "$KEY" "$2" | tar -C /restore -xf -
	# The web and scheduler containers run as uid 1000 (Dockerfile).
	chown -R 1000:1000 /restore
	;;
*)
	echo "usage: restore.sh db|media <file.age>" >&2
	exit 2
	;;
esac
echo "restored $1 from $2"
