#!/usr/bin/env bash
# Khalen K backup: SQLite DB (online «.backup», integrity-checked) + SOS photos (tar.gz).
# Installed as /opt/khalen-k/backup.sh (root, 700). Runs nightly from root's crontab at 03:00 and
# from update.sh before every deploy. Keeps the last 14 copies of each. Only root can read them.
set -euo pipefail
umask 077

APP=/opt/khalen-k
DB="$APP/data/khalen.db"
PHOTOS="$APP/data/sos_photos"
DEST="$APP/backups"
KEEP=14

# one backup at a time: the nightly cron run and a deploy never overlap (wait up to 10 min)
exec 9>/run/lock/khalen-backup.lock
if ! flock -w 600 9; then
  echo "backup: another backup is still running - giving up" >&2
  exit 1
fi
TS=$(date +%Y%m%d-%H%M%S)          # taken under the lock: two runs can never share a file name
sleep 1                             # …and the next run (waiting on the lock) gets a later second

install -d -m 700 -o root -g root "$DEST" "$DEST/db" "$DEST/photos"

# one-time migration of the older backup locations (khalen.db.bak-* in data/, data/photo-backups/)
for f in "$APP"/data/khalen.db.bak-*; do
  [ -e "$f" ] || continue
  case "$f" in
    *-shm|*-wal) rm -f "$f" ;;                                       # leftovers of opening a copy
    *) mv "$f" "$DEST/db/khalen-${f##*.bak-}.db" ;;
  esac
done
if [ -d "$APP/data/photo-backups" ]; then
  for f in "$APP"/data/photo-backups/sos_photos.bak-*.tar.gz; do
    [ -e "$f" ] || continue
    b=${f##*.bak-}; mv "$f" "$DEST/photos/sos_photos-$b"
  done
  rmdir "$APP/data/photo-backups" 2>/dev/null || true
fi

# 1) database: consistent online copy (safe while uvicorn writes), then verified
DBF="$DEST/db/khalen-$TS.db"
sqlite3 "$DB" ".backup '$DBF'"
check=$(sqlite3 "$DBF" "PRAGMA integrity_check;")
if [ "$check" != "ok" ]; then
  echo "backup: integrity check FAILED for $DBF" >&2
  exit 1
fi
users=$(sqlite3 "$DBF" "SELECT COUNT(*) FROM users;")
alerts=$(sqlite3 "$DBF" "SELECT COUNT(*) FROM sos_alerts;" 2>/dev/null || echo 0)

# 2) photos (they cannot be rebuilt from the DB)
PHF="$DEST/photos/sos_photos-$TS.tar.gz"
if [ -d "$PHOTOS" ]; then
  tar -czf "$PHF" -C "$APP/data" sos_photos
  nphotos=$(tar -tzf "$PHF" | grep -c '\.jpg$' || true)
else
  nphotos=0
fi

chmod 600 "$DEST"/db/* "$DEST"/photos/* 2>/dev/null || true
chown -R root:root "$DEST"

# 3) rotation: newest $KEEP of each kind
ls -1t "$DEST"/db/khalen-*.db 2>/dev/null | tail -n +$((KEEP + 1)) | xargs -r rm -f
ls -1t "$DEST"/photos/sos_photos-*.tar.gz 2>/dev/null | tail -n +$((KEEP + 1)) | xargs -r rm -f

summary="$(date -u +%Y-%m-%dT%H:%M:%SZ) ok db=$(du -h "$DBF" | cut -f1) users=$users alerts=$alerts photos=$nphotos kept_db=$(ls -1 "$DEST"/db | wc -l) kept_photos=$(ls -1 "$DEST"/photos | wc -l)"
echo "$summary" > "$DEST/last-backup.txt"
echo "backup: $summary"
echo "backup: restore DB  -> systemctl stop khalen-backend; install -o khalen -g khalen -m 600 $DBF $DB; systemctl start khalen-backend"
echo "backup: restore photos -> tar -xzf $PHF -C $APP/data"
