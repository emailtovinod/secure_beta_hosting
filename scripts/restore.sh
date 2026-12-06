#!/usr/bin/env bash
# Restore a backup produced by backup.sh. Stops the portal, replaces the DB, starts it again.
#   ./scripts/restore.sh backups/portal-20260101-031500.db.gz
set -euo pipefail
cd "$(dirname "$0")/.."
SRC="${1:?usage: restore.sh <backup file>}"
COMPOSE=(docker compose --env-file deploy/.env -f deploy/docker-compose.yml -f deploy/generated/compose.apps.yml)
TMP="$(mktemp)"
case "$SRC" in
  *.gpg) gpg -d "$SRC" | gunzip -c > "$TMP" ;;
  *.gz)  gunzip -c "$SRC" > "$TMP" ;;
  *)     cp "$SRC" "$TMP" ;;
esac
python3 -c "import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); assert c.execute('PRAGMA integrity_check').fetchone()[0]=='ok'; print('integrity ok')" "$TMP"
read -r -p "Replace the live database with $SRC? [y/N] " ans; [[ "$ans" == "y" ]] || { rm -f "$TMP"; exit 1; }
"${COMPOSE[@]}" stop portal
"${COMPOSE[@]}" run --rm --no-deps --entrypoint sh -v "$TMP:/restore.db:ro" portal -c 'rm -f /data/portal.db /data/portal.db-wal /data/portal.db-shm && cp /restore.db /data/portal.db'
"${COMPOSE[@]}" start portal
rm -f "$TMP"
echo "restored."
