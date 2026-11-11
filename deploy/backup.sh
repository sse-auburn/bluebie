#!/usr/bin/env sh
# Dump the MySQL database of this stack to ./backups and keep the last N days.
# Run from the repo folder on the server, e.g. nightly via cron:
#   15 2 * * *  cd /opt/bluebie-production && ./deploy/backup.sh >> backups/backup.log 2>&1
set -eu

KEEP_DAYS="${KEEP_DAYS:-14}"
cd "$(dirname "$0")/.."
mkdir -p backups

STAMP=$(date +%Y%m%d-%H%M%S)
FILE="backups/bluebie-${STAMP}.sql.gz"

# The root password is read inside the container, so it never appears in `ps` on the host.
docker compose exec -T db sh -c \
  'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" exec mysqldump -u root --single-transaction --routines --no-tablespaces "$MYSQL_DATABASE"' \
  | gzip > "$FILE"

find backups -name 'bluebie-*.sql.gz' -mtime +"$KEEP_DAYS" -delete
echo "$(date -Is) backup written: $FILE ($(du -h "$FILE" | cut -f1))"

# Restore:
#   gunzip -c backups/bluebie-XXXX.sql.gz | docker compose exec -T db sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" exec mysql -u root "$MYSQL_DATABASE"'
