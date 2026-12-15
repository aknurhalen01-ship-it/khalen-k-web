#!/usr/bin/env bash
# Khalen K — deploy backend/ and web/ from this repository to production.
# Runs on Windows (Git Bash) or Linux/macOS; needs only ssh + tar locally (rsync is used on the server).
#
#   bash deploy/scripts/update.sh [--dry-run] [--backend-only | --web-only] [--with-apk] [--no-restart]
#
#   --dry-run       upload to a staging dir, show exactly which files WOULD change, change nothing
#   --backend-only  deploy only backend/  (restart + health check)
#   --web-only      deploy only web/      (static files: no restart needed)
#   --with-apk      also upload web/**/*.apk (skipped by default: big, and only the current ones are in the repo)
#   --no-restart    copy backend files but do not restart khalen-backend
#
# SSH key: ONLY from a USB flash drive, <drive>:\.ssh\id_ed25519 (searched on F:..Z:, or $KHALEN_SSH_KEY).
# No flash drive -> «Вставьте флешку с SSH-ключом для доступа к серверу», exit code 3.
#
# What it does:
#   1. local syntax check of backend/*.py
#   2. tar backend/ (without venv, __pycache__) and web/ (without *.apk) -> ssh -> /tmp/khalen-deploy.XXXX
#   3. on the server: syntax check with the service's venv python; backups: code-<ts>.tar.gz, web-<ts>.tar.gz,
#      /opt/khalen-k/backup.sh (DB + photos); rsync by checksum (no --delete: files that exist only on the
#      server — older APKs, /family-sos/ — are never removed); ownership; restart; /api/health;
#      automatic ROLLBACK of backend/ from code-<ts>.tar.gz if the health check fails
#   4. public check https://khalen-k.com/api/health
set -euo pipefail

HOST="${KHALEN_HOST:-root@khalen-k.com}"     # the server behind the domain; override: KHALEN_HOST=root@<SERVER_IP>
SITE="${KHALEN_SITE:-https://khalen-k.com}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

DRY=0; DO_BACKEND=1; DO_WEB=1; WITH_APK=0; RESTART=1
for a in "$@"; do
  case "$a" in
    --dry-run) DRY=1 ;;
    --backend-only) DO_WEB=0 ;;
    --web-only) DO_BACKEND=0 ;;
    --with-apk) WITH_APK=1 ;;
    --no-restart) RESTART=0 ;;
    -h|--help) sed -n 2,22p "$0"; exit 0 ;;
    *) echo "unknown option: $a" >&2; exit 2 ;;
  esac
done
[ $DO_BACKEND -eq 1 ] || [ $DO_WEB -eq 1 ] || { echo "--backend-only and --web-only together = nothing to do" >&2; exit 2; }

cd "$ROOT"
say() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }

# ---------------------------------------------------------------- 0. SSH key: only from the USB flash drive
# The key lives in <flash>:\.ssh\id_ed25519 (C:, D:, E: are internal disks here and are not searched).
# KHALEN_SSH_KEY overrides the search (update.ps1 passes the key it found on a removable drive).
NO_KEY_MSG="Вставьте флешку с SSH-ключом для доступа к серверу (нужен файл <флешка>:\\.ssh\\id_ed25519)"
KEY="${KHALEN_SSH_KEY:-}"
if [ -z "$KEY" ]; then
  for d in f g h i j k l m n o p q r s t u v w x y z; do
    [ -f "/$d/.ssh/id_ed25519" ] && { KEY="/$d/.ssh/id_ed25519"; break; }
    [ -f "/mnt/$d/.ssh/id_ed25519" ] && { KEY="/mnt/$d/.ssh/id_ed25519"; break; }   # WSL
  done
fi
if [ -z "$KEY" ] || [ ! -f "$KEY" ]; then
  echo "$NO_KEY_MSG" >&2
  exit 3
fi
SSH=(ssh -o BatchMode=yes -o IdentitiesOnly=yes -o IdentityAgent=none -o ConnectTimeout=15 -i "$KEY")
if ! err="$("${SSH[@]}" "$HOST" true 2>&1)"; then
  case "$err" in
    *"Permission denied"*) echo "$NO_KEY_MSG — ключ $KEY найден, но сервер его не принял" >&2 ;;
    *) echo "Нет связи с сервером $HOST: $err" >&2 ;;
  esac
  exit 3
fi
say "SSH key: $KEY"

# ---------------------------------------------------------------- 1. local checks
rev="$(git rev-parse --short HEAD 2>/dev/null || echo no-git)"
if [ -n "$(git status --porcelain -- backend web 2>/dev/null)" ]; then
  echo "WARNING: backend/ or web/ has uncommitted changes — deploying the working tree as it is:"
  git status --short -- backend web
  rev="$rev-dirty"     # /api/status attestation then says honestly that the live code is NOT exactly this commit
fi
say "deploy $rev -> $HOST  (backend=$DO_BACKEND web=$DO_WEB apk=$WITH_APK dry-run=$DRY)"

if [ $DO_BACKEND -eq 1 ]; then
  PY=""
  for c in python python3 py; do        # skip the Windows Store «python3» stub (it exits 49 without running)
    if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys' >/dev/null 2>&1; then PY="$c"; break; fi
  done
  if [ -n "$PY" ]; then
    "$PY" -c 'import ast,sys
for f in sys.argv[1:]:
    ast.parse(open(f, encoding="utf-8").read(), f)' backend/*.py
    say "local syntax check: ok"
  fi
fi

# ---------------------------------------------------------------- 2. upload to a staging dir
STAGE="$("${SSH[@]}" "$HOST" 'mktemp -d /tmp/khalen-deploy.XXXXXX')"
trap '"${SSH[@]}" "$HOST" "rm -rf \"$STAGE\"" >/dev/null 2>&1 || true' EXIT
parts=(); [ $DO_BACKEND -eq 1 ] && parts+=(backend); [ $DO_WEB -eq 1 ] && parts+=(web)
excl=(--exclude=venv --exclude=.venv --exclude=__pycache__ --exclude='*.pyc' --exclude=backend/tests --exclude=backend/models)   # tests stay in the repo; the model lives in data/models
[ $WITH_APK -eq 1 ] || excl+=(--exclude='*.apk')
tar -czf - "${excl[@]}" "${parts[@]}" | "${SSH[@]}" "$HOST" "tar -xzf - -C '$STAGE'"
say "uploaded to $HOST:$STAGE"

# ---------------------------------------------------------------- 3. apply on the server
"${SSH[@]}" "$HOST" bash -s -- "$STAGE" "$DRY" "$DO_BACKEND" "$DO_WEB" "$WITH_APK" "$RESTART" "$rev" <<'REMOTE'
set -euo pipefail
STAGE=$1 DRY=$2 DO_BACKEND=$3 DO_WEB=$4 WITH_APK=$5 RESTART=$6 REV=$7
APP=/opt/khalen-k
BACKEND=$APP/backend
WEB=/var/www/html
BK=$APP/backups
KEEP=20
# Code is owned by root and only READABLE by the service user / nginx (group), never writable by them:
# khalen-backend runs with ProtectSystem=strict and must not be able to change its own code.
BACKEND_OWNER=root:khalen
WEB_OWNER=root:www-data
TS=$(date +%Y%m%d-%H%M%S)

RS=(rsync -rlc --itemize-changes --exclude=venv/ --exclude=__pycache__/)
[ "$DRY" = 1 ] && RS+=(--dry-run)
WEB_RS=("${RS[@]}" --exclude=family-sos/)
[ "$WITH_APK" = 1 ] || WEB_RS+=(--exclude='*.apk')

if [ "$DO_BACKEND" = 1 ]; then
  $BACKEND/venv/bin/python - "$STAGE"/backend/*.py <<'PY'
import ast, sys
for f in sys.argv[1:]:
    ast.parse(open(f, encoding="utf-8").read(), f)
PY
  echo "server syntax check: ok"
fi

if [ "$DRY" = 1 ]; then
  [ "$DO_BACKEND" = 1 ] && { echo "--- backend changes (dry run):"; "${RS[@]}" "$STAGE/backend/" "$BACKEND/" | grep -v '^\.d' || echo "(none)"; }
  [ "$DO_WEB" = 1 ] && { echo "--- web changes (dry run):"; "${WEB_RS[@]}" "$STAGE/web/" "$WEB/" | grep -v '^\.d' || echo "(none)"; }
  exit 0
fi

# backups of what is live now (code + static), then DB + photos
umask 077
install -d -m 700 "$BK"
[ "$DO_BACKEND" = 1 ] && tar -czf "$BK/code-$TS.tar.gz" -C "$APP" --exclude=venv --exclude=__pycache__ backend
[ "$DO_WEB" = 1 ] && tar -czf "$BK/web-$TS.tar.gz" -C / --exclude='*.apk' --exclude=var/www/html/family-sos var/www/html
"$APP/backup.sh" | sed -n 1p      # sed reads to the end: no SIGPIPE under pipefail
for kind in code web; do       # rotation: only the plain «<kind>-YYYYmmdd-HHMMSS.tar.gz» made by this script
  ls -1t "$BK" | grep -E "^$kind-[0-9]{8}-[0-9]{6}\.tar\.gz$" | tail -n +$((KEEP + 1)) | sed "s|^|$BK/|" | xargs -r rm -f
done
umask 022

backend_changed=0
if [ "$DO_BACKEND" = 1 ]; then
  out=$("${RS[@]}" "$STAGE/backend/" "$BACKEND/" | grep -v '^\.d' || true)
  echo "--- backend: ${out:-(no changes)}"
  [ -n "$out" ] && backend_changed=1
  find "$BACKEND" -path "$BACKEND/venv" -prune -o -exec chown "$BACKEND_OWNER" {} +
fi
if [ "$DO_WEB" = 1 ]; then
  out=$("${WEB_RS[@]}" "$STAGE/web/" "$WEB/" | grep -v '^\.d' || true)
  echo "--- web: ${out:-(no changes)}"
  find "$WEB" -path "$WEB/family-sos" -prune -o -exec chown "$WEB_OWNER" {} +
fi

# public attestation (/api/status → attestation.commit): the git commit of what is live now — no secrets
printf '%s\n' "$REV" > "$BACKEND/BUILD_COMMIT"
chown "$BACKEND_OWNER" "$BACKEND/BUILD_COMMIT"; chmod 644 "$BACKEND/BUILD_COMMIT"

health() {
  for _ in $(seq 1 20); do curl -fs http://127.0.0.1:8000/api/health >/dev/null && return 0; sleep 1; done
  return 1
}
if [ "$DO_BACKEND" = 1 ] && [ "$RESTART" = 1 ] && [ "$backend_changed" = 1 ]; then
  systemctl restart khalen-backend
  if health; then
    echo "khalen-backend: $(systemctl is-active khalen-backend), health: $(curl -s http://127.0.0.1:8000/api/health)"
  else
    echo "!!! health check FAILED — rolling back backend/ from $BK/code-$TS.tar.gz" >&2
    journalctl -u khalen-backend --since "-2min" --no-pager | tail -15 >&2
    tar -xzf "$BK/code-$TS.tar.gz" -C "$APP"
    systemctl restart khalen-backend
    health && echo "rollback: ok, old code is live again" >&2 || echo "rollback: backend STILL DOWN" >&2
    exit 1
  fi
elif [ "$DO_BACKEND" = 1 ]; then
  echo "khalen-backend: not restarted ($([ "$backend_changed" = 1 ] && echo '--no-restart' || echo 'no backend changes'))"
fi
echo "$(date -u +%FT%TZ) deploy $REV backend=$DO_BACKEND web=$DO_WEB" >> "$BK/deploy.log"
REMOTE

# ---------------------------------------------------------------- 4. public check
if [ $DRY -eq 0 ]; then
  say "public: $(curl -s --max-time 15 "$SITE/api/health" || echo 'NO ANSWER')"
fi
say "done"
