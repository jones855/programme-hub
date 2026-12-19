#!/bin/sh
# Run from the project folder (cron, daily). Saves the database and uploads; copy ./backups off the server too.
set -e
cd "$(dirname "$0")/.."
day=$(date +%F)
mkdir -p backups
docker compose exec -T app sh -c 'mkdir -p /data/backups && flask backup /data/backups/hub.db'
docker compose cp app:/data/backups/hub.db "backups/hub-$day.db"
docker compose cp app:/data/uploads "backups/uploads-$day"
find backups -mtime +30 -exec rm -rf {} + 2>/dev/null || true
