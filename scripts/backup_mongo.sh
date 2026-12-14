#!/bin/sh
# Nightly MongoDB backup for the prod server.
# Dumps birdiary_database from the running "mongodb" container as a gzip archive
# and keeps the last KEEP_DAYS days.
#
# Install on the server (crontab -e as ubuntu), e.g. daily at 03:30:
#   30 3 * * * /home/ubuntu/webserver/scripts/backup_mongo.sh >> /home/ubuntu/mongo-backup.log 2>&1
#
# Restore:
#   docker exec -i mongodb mongorestore --archive --gzip --drop < birdiary-YYYY-MM-DD.archive.gz
#
# Better still: copy BACKUP_DIR to another machine, a backup on the same disk
# does not survive a disk failure.
set -eu

BACKUP_DIR="${BACKUP_DIR:-$HOME/mongo-backups}"
KEEP_DAYS="${KEEP_DAYS:-14}"
target="$BACKUP_DIR/birdiary-$(date +%F).archive.gz"

mkdir -p "$BACKUP_DIR"
docker exec mongodb mongodump --db birdiary_database --archive --gzip > "$target.tmp"
mv "$target.tmp" "$target"
find "$BACKUP_DIR" -name 'birdiary-*.archive.gz' -mtime +"$KEEP_DAYS" -delete
echo "$(date '+%F %T') backup ok: $target ($(du -h "$target" | cut -f1))"
