#!/usr/bin/env bash
# Consistent snapshot of the portal's SQLite database (uses the sqlite3 online backup API inside the
# portal container), gzip + optional age/gpg encryption, 14-day rotation, optional rclone off-site copy.
#   ./scripts/backup.sh                 → backups/portal-YYYYmmdd-HHMMSS.db.gz
#   BACKUP_GPG_RECIPIENT=you@x ./scripts/backup.sh     → .gpg encrypted
#   RCLONE_REMOTE=gdrive:beta-backups ./scripts/backup.sh → also copied off-site
# Cron (daily 03:15):  15 3 * * * cd /opt/secure_beta_hosting && ./scripts/backup.sh >> backups/backup.log 2>&1
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p backups
STAMP="$(date +%Y%m%d-%H%M%S)"
OUT="backups/portal-${STAMP}.db"
COMPOSE=(docker compose --env-file deploy/.env -f deploy/docker-compose.yml -f deploy/generated/compose.apps.yml)

# Python's sqlite3 module performs an online backup → consistent even while the portal is running.
"${COMPOSE[@]}" exec -T portal python - <<'PY' > "$OUT"
import sqlite3, sys, tempfile, os
src = sqlite3.connect("/data/portal.db")
fd, tmp = tempfile.mkstemp(); os.close(fd)
dst = sqlite3.connect(tmp)
src.backup(dst); dst.close(); src.close()
sys.stdout.buffer.write(open(tmp, "rb").read()); os.unlink(tmp)
PY
gzip -f "$OUT"; OUT="${OUT}.gz"
if [[ -n "${BACKUP_GPG_RECIPIENT:-}" ]]; then
  gpg --yes --batch -r "$BACKUP_GPG_RECIPIENT" -e "$OUT" && rm -f "$OUT"; OUT="${OUT}.gpg"
fi
chmod 600 "$OUT"
echo "backup written: $OUT ($(du -h "$OUT" | cut -f1))"
find backups -name 'portal-*.db.gz*' -mtime +14 -delete
if [[ -n "${RCLONE_REMOTE:-}" ]] && command -v rclone >/dev/null; then
  rclone copy "$OUT" "$RCLONE_REMOTE" && echo "copied to $RCLONE_REMOTE"
fi
