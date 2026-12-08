#!/bin/sh
# Nightly backup for a Docker install (deploy/backup.sh is for installs without containers).
# Run from cron in the folder that holds docker-compose.yml:
#   0 2 * * * cd /opt/cardiotic && sh deploy/backup_docker.sh /backup/cardiotic >> /var/log/cardiotic-backup.log 2>&1
# Writes a consistent copy while the server runs, verifies its audit chain with the live audit key, compresses it and
# keeps 30 days. The copies contain patient data: encrypt them and keep copies off this server. The audit key
# (/data/cardiotic.db.audit.key inside the container) is NOT in the backup: keep a copy of it separately (see docs/OPERATIONS_RUNBOOK.md).
set -eu
DEST="${1:?usage: backup_docker.sh DIRECTORY}"
mkdir -p "$DEST"
STAMP=$(date +%Y%m%d-%H%M%S)
TMP="/data/backup-$STAMP.db"
docker compose exec -T cardiotic cardiotic-server backup "$TMP" > /dev/null
trap 'docker compose exec -T cardiotic rm -f "$TMP" > /dev/null 2>&1 || true' EXIT
docker compose exec -T -e CARDIOTIC_AUDIT_KEY_FILE=/data/cardiotic.db.audit.key cardiotic cardiotic-server --db "$TMP" verify-audit | grep -q "'ok': True" \
  || { echo "backup $STAMP: AUDIT CHAIN DOES NOT VERIFY - treat as a security incident (docs/OPERATIONS_RUNBOOK.md 5.4)"; exit 5; }
docker compose cp "cardiotic:$TMP" "$DEST/cardiotic-$STAMP.db" 2> /dev/null
gzip "$DEST/cardiotic-$STAMP.db"
find "$DEST" -name 'cardiotic-*.db.gz' -mtime +30 -delete
echo "backup $STAMP: $DEST/cardiotic-$STAMP.db.gz ($(du -h "$DEST/cardiotic-$STAMP.db.gz" | cut -f1)), audit chain ok"
