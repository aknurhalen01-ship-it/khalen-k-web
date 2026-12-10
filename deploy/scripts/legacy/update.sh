#!/usr/bin/env bash
# Khalen K app update: backend + web UI. Keeps users and the SQLite DB (backs it up first).
set -euo pipefail
SRC=/tmp/khalen-deploy
APP=/opt/khalen-k
WEB=/var/www/html
DB="$APP/data/khalen.db"
PDFJS_VER=3.11.174
find "$SRC" -type f \( -name '*.sh' -o -name '*.py' -o -name '*.conf' -o -name '*.txt' -o -name '*.service' \) -exec sed -i 's/\r$//' {} +
step() { echo; echo "===== $* ====="; }

step "Backup (DB + SOS photos)"
# the same script runs nightly at 03:00 from root's crontab; flock inside prevents overlaps
install -m 700 -o root -g root "$SRC/backup.sh" "$APP/backup.sh"
"$APP/backup.sh"
CRON_LINE='0 3 * * * /opt/khalen-k/backup.sh >/dev/null 2>&1'
( crontab -l 2>/dev/null | grep -vF '/opt/khalen-k/backup.sh' || true; echo "$CRON_LINE" ) | crontab -
echo "crontab: $(crontab -l | grep -F '/opt/khalen-k/backup.sh')"
echo "users before: $(runuser -u khalen -- sqlite3 "$DB" 'SELECT COUNT(*) FROM users;')"

step "Backend"
# dependencies first (new tests need them), then the tests run on the new code BEFORE it is installed;
# any failure aborts the deploy
"$APP/backend/venv/bin/pip" install -q -r "$SRC/backend/requirements.txt" pytest
if ! (cd "$SRC/backend" && "$APP/backend/venv/bin/python" -m pytest -v -p no:cacheprovider pytest_suite.py > /tmp/khalen-pytest.log 2>&1); then
  grep -E 'PASSED|FAILED|FAIL |Error|assert' /tmp/khalen-pytest.log | head -n 40; echo "pytest failed - deploy aborted"; exit 1
fi
grep -E 'PASSED|passed' /tmp/khalen-pytest.log | sed -E 's/^.*::test_suite\[(\w+)\] PASSED.*/pytest \1: PASSED/'; rm -f /tmp/khalen-pytest.log
# secret salt for the daily visitor hash — generated once, never printed
grep -q '^ANALYTICS_SALT=' "$APP/.env" || printf 'ANALYTICS_SALT="%s"\n' "$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')" >> "$APP/.env"
# secret salt for HMAC(e-mail / Telegram chat id) of confirmed contacts — generated once, never printed, never rotated
grep -q '^CONTACT_SALT=' "$APP/.env" || printf 'CONTACT_SALT="%s"\n' "$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')" >> "$APP/.env"
chmod 600 "$APP/.env"
install -m 700 "$SRC/set-admin-password.sh" /root/set-admin-password.sh
install -m 700 "$SRC/set-google-secret.sh" /root/set-google-secret.sh
install -m 644 "$SRC/backend/app.py" "$SRC/backend/pii.py" "$SRC/backend/messages.py" "$SRC/backend/mailer.py" \
  "$SRC/backend/regions.py" "$SRC/backend/photos.py" "$SRC/backend/telegram_bot.py" "$SRC/backend/gemini.py" "$SRC/backend/scope.py" "$SRC/backend/requirements.txt" "$APP/backend/"
install -m 700 -o root -g root "$SRC/backend/tg_setup.py" "$APP/backend/tg_setup.py"   # reads .env: root only
install -d -m 700 -o khalen -g khalen "$APP/data/sos_photos"     # SOS photos (EXIF-free JPEGs, kept until deleted)
# least privilege on the data: service user only (the service itself runs with UMask=0077)
chmod 700 "$APP/data" "$APP/data/sos_photos"
find "$APP/data/sos_photos" -type f -exec chmod 600 {} +
for f in "$DB" "$DB-wal" "$DB-shm"; do [ -e "$f" ] && chmod 600 "$f"; done
chmod 700 "$APP/backups" 2>/dev/null || true
# Telegram bot: webhook secret (once) + bot username from getMe into .env — before the restart reads it
"$APP/backend/venv/bin/python" "$APP/backend/tg_setup.py" env
chmod 600 "$APP/.env"

# GeoIP: DB-IP «IP to City Lite» (CC BY 4.0), refreshed monthly; the IP is only looked up in memory
GEO="$APP/data/geoip.mmdb"
if [ ! -s "$GEO" ] || [ -n "$(find "$GEO" -mtime +35 2>/dev/null)" ]; then
  for m in "$(date -u +%Y-%m)" "$(date -u -d "$(date -u +%Y-%m-15) -1 month" +%Y-%m)"; do
    if curl -fsSL -m 300 -o /tmp/khalen-geoip.mmdb.gz "https://download.db-ip.com/free/dbip-city-lite-$m.mmdb.gz"; then
      gunzip -f /tmp/khalen-geoip.mmdb.gz && install -m 640 -o khalen -g khalen /tmp/khalen-geoip.mmdb "$GEO"
      rm -f /tmp/khalen-geoip.mmdb; echo "GeoIP: DB-IP City Lite $m installed"; break
    fi
  done
fi
echo "GeoIP database: $(ls -lh "$GEO" 2>/dev/null | awk '{print $5, $6, $7}' || echo missing)"
cp -a /etc/systemd/system/khalen-backend.service /tmp/khalen-backend.service.prev 2>/dev/null || true
install -m 644 "$SRC/khalen-backend.service" /etc/systemd/system/khalen-backend.service
systemctl daemon-reload
systemctl restart khalen-backend
for i in $(seq 1 20); do curl -fs http://127.0.0.1:8000/api/health >/dev/null && break; sleep 1; done
sleep 4  # let every worker finish startup before checking
if ! curl -fs http://127.0.0.1:8000/api/health >/dev/null; then
  echo "BACKEND DID NOT START with the new unit:"; journalctl -u khalen-backend -n 30 --no-pager | tail -n 30
  if [ -s /tmp/khalen-backend.service.prev ]; then           # roll the unit back so the site stays up
    install -m 644 /tmp/khalen-backend.service.prev /etc/systemd/system/khalen-backend.service
    systemctl daemon-reload; systemctl restart khalen-backend; sleep 5
    echo "rolled back the systemd unit; backend: $(systemctl is-active khalen-backend)"
  fi
  exit 1
fi
rm -f /tmp/khalen-backend.service.prev
echo "workers: $(pgrep -c -f 'multiprocessing.spawn|uvicorn' || true)"
echo "service: $(systemctl is-active khalen-backend)"
curl -s http://127.0.0.1:8000/api/health; echo
echo "users after:  $(runuser -u khalen -- sqlite3 "$DB" 'SELECT COUNT(*) FROM users;')"
echo "victories:    $(runuser -u khalen -- sqlite3 "$DB" 'SELECT COUNT(*) || " (demo: " || SUM(is_demo) || ")" FROM victories;')"

step "pdf.js $PDFJS_VER (self-hosted)"
install -d -m 755 "$WEB/vendor"
for f in pdf.min.js pdf.worker.min.js; do
  if [ ! -s "$WEB/vendor/$f" ]; then
    curl -fsSL -m 60 -o "$WEB/vendor/$f.tmp" "https://cdnjs.cloudflare.com/ajax/libs/pdf.js/$PDFJS_VER/$f"
    mv "$WEB/vendor/$f.tmp" "$WEB/vendor/$f"
  fi
  chmod 644 "$WEB/vendor/$f"
done
ls -l "$WEB/vendor/"
head -c 120 "$WEB/vendor/pdf.min.js"; echo

step "Web UI"
install -d -m 755 "$WEB/icons"
install -m 644 "$SRC/web/index.html" "$SRC/web/app.css" "$SRC/web/i18n.js" "$SRC/web/app.js" "$SRC/web/sw.js" "$SRC/web/manifest.json" "$WEB/"
install -m 644 "$SRC/web/icons/"* "$WEB/icons/"

step "Nginx"
install -m 644 "$SRC/khalen-headers.conf" /etc/nginx/khalen-headers.conf
install -m 644 "$SRC/khalen-proxy.conf" /etc/nginx/khalen-proxy.conf
install -m 644 "$SRC/nginx/khalen-app.conf" /etc/nginx/khalen-app.conf
install -m 644 "$SRC/nginx/khalen-nolog.conf" /etc/nginx/khalen-nolog.conf
install -m 644 "$SRC/nginx-ratelimit.conf" /etc/nginx/conf.d/khalen-ratelimit.conf
if [ -s /etc/letsencrypt/live/khalen-k.com/fullchain.pem ]; then
  install -m 644 "$SRC/nginx/khalen-tls.conf" /etc/nginx/khalen-tls.conf
  install -m 644 "$SRC/nginx/khalen-k.conf" /etc/nginx/sites-available/khalen-k
else
  install -m 644 "$SRC/nginx/khalen-http-bootstrap.conf" /etc/nginx/sites-available/khalen-k
fi
# Zero-Log at the top level too: the distribution default logs every request with the client IP
sed -i -E 's#^(\s*)access_log\s+/var/log/nginx/access\.log[^;]*;#\1access_log off;#' /etc/nginx/nginx.conf
sed -i -E 's#^(\s*)error_log\s+/var/log/nginx/error\.log\s*;#\1error_log /var/log/nginx/error.log emerg;#' /etc/nginx/nginx.conf
nginx -t
systemctl reload nginx
sleep 2
# old log files written before the Zero-Log config (they hold client IPs): emptied, rotated copies removed
for f in /var/log/nginx/*.log; do
  [ -f "$f" ] && grep -qE '([0-9]{1,3}\.){3}[0-9]{1,3}|client: ' "$f" && : > "$f"
done
rm -f /var/log/nginx/*.log.[0-9]* /var/log/nginx/*.gz
echo "nginx logs: $(cat /var/log/nginx/*.log 2>/dev/null | wc -l) lines on disk"

step "Telegram webhook"
"$APP/backend/venv/bin/python" "$APP/backend/tg_setup.py" webhook

bash "$SRC/smoke.sh"

rm -rf "$SRC"
echo; echo "UPDATE DONE"
