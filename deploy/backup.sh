#!/usr/bin/env sh
# Dump the MySQL database of this stack to ./backups, keep the last N days,
# optionally copy it off the server (rclone) and report success to a monitor.
#
# Run from cron in the stack folder, e.g. nightly:
#   15 2 * * *  cd /opt/bluebie-production && ./deploy/backup.sh >> backups/backup.log 2>&1
#
# Optional settings in .env:
#   RCLONE_REMOTE    rclone destination, e.g. onedrive:bluebie-backups/production
#   BACKUP_PING_URL  URL to request after success (healthchecks.io, Better Stack, ...)
#   KEEP_DAYS        local retention in days (default 14)
set -eu

cd "$(dirname "$0")/.."

# read a single KEY=value from .env without executing the file
env_get() { [ -f .env ] && sed -n "s/^$1=//p" .env | tail -n1 | sed 's/^["'\'']//; s/["'\'']$//' || true; }

KEEP_DAYS="${KEEP_DAYS:-$(env_get KEEP_DAYS)}"; KEEP_DAYS="${KEEP_DAYS:-14}"
RCLONE_REMOTE="${RCLONE_REMOTE:-$(env_get RCLONE_REMOTE)}"
BACKUP_PING_URL="${BACKUP_PING_URL:-$(env_get BACKUP_PING_URL)}"

fail() {
  echo "$(date -Is) BACKUP FAILED: $1" >&2
  [ -n "$BACKUP_PING_URL" ] && curl -fsS -m 10 --retry 3 "$BACKUP_PING_URL/fail" >/dev/null 2>&1 || true
  exit 1
}

mkdir -p backups
STAMP=$(date +%Y%m%d-%H%M%S)
FILE="backups/bluebie-${STAMP}.sql.gz"

# The root password is read inside the container, so it never appears in `ps` on the host.
docker compose exec -T db sh -c \
  'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" exec mysqldump -u root --single-transaction --routines --no-tablespaces "$MYSQL_DATABASE"' \
  | gzip > "$FILE" || { rm -f "$FILE"; fail "mysqldump"; }

# a dump that small means something went wrong
[ "$(gzip -dc "$FILE" | head -c 2048 | wc -c)" -ge 1024 ] || { rm -f "$FILE"; fail "dump is empty"; }

find backups -name 'bluebie-*.sql.gz' -mtime +"$KEEP_DAYS" -delete
echo "$(date -Is) backup written: $FILE ($(du -h "$FILE" | cut -f1))"

if [ -n "$RCLONE_REMOTE" ]; then
  rclone copy "$FILE" "$RCLONE_REMOTE" || fail "rclone copy to $RCLONE_REMOTE"
  # keep 90 days off-site
  rclone delete "$RCLONE_REMOTE" --min-age 90d --include 'bluebie-*.sql.gz' || true
  echo "$(date -Is) copied off-site to $RCLONE_REMOTE"
fi

[ -n "$BACKUP_PING_URL" ] && curl -fsS -m 10 --retry 3 "$BACKUP_PING_URL" >/dev/null 2>&1 || true

# Restore:
#   gunzip -c backups/bluebie-XXXX.sql.gz | docker compose exec -T db sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" exec mysql -u root "$MYSQL_DATABASE"'
