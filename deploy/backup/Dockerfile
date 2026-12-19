# pg_dump of the same major version as the database, plus age for encryption.
FROM postgres:17-alpine
RUN apk add --no-cache age tzdata
COPY backup.sh restore.sh /usr/local/bin/
RUN chmod 755 /usr/local/bin/backup.sh /usr/local/bin/restore.sh
CMD ["backup.sh", "daily"]
