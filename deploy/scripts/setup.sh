#!/usr/bin/env bash
# Khalen K server setup. Idempotent: safe to run again.
set -euo pipefail
SRC=/tmp/khalen-deploy
APP=/opt/khalen-k
export DEBIAN_FRONTEND=noninteractive
find "$SRC" -type f -exec sed -i 's/\r$//' {} +
step() { echo; echo "===== $* ====="; }

step "1a. SSH: key-only"
sed -i -E 's/^\s*#?\s*PasswordAuthentication\s+.*/PasswordAuthentication no/' /etc/ssh/sshd_config
sed -i -E 's/^\s*#?\s*PubkeyAuthentication\s+.*/PubkeyAuthentication yes/' /etc/ssh/sshd_config
for f in /etc/ssh/sshd_config.d/*.conf; do
  [ -e "$f" ] && sed -i -E 's/^\s*PasswordAuthentication\s+.*/PasswordAuthentication no/' "$f"
done
sshd -t && echo "sshd -t: OK"
systemctl restart ssh
sshd -T | grep -Ei '^(port|passwordauthentication|pubkeyauthentication|permitrootlogin) '

step "1b. Swap 2G"
if swapon --show=NAME --noheadings | grep -qx /swapfile; then
  echo "/swapfile already active"
else
  [ -f /swapfile ] || fallocate -l 2G /swapfile || dd if=/dev/zero of=/swapfile bs=1M count=2048
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
fi
grep -qE '^/swapfile\s' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
grep -E '^/swapfile' /etc/fstab
swapon --show
free -h | head -n 3

step "1c. Packages"
# mirror.timeweb.ru is unreachable from this host; use the official NL mirror instead.
if grep -q 'mirror.timeweb.ru' /etc/apt/sources.list.d/ubuntu.sources 2>/dev/null; then
  cp -a /etc/apt/sources.list.d/ubuntu.sources /root/ubuntu.sources.bak
  sed -i 's#http://mirror.timeweb.ru/ubuntu/\?#http://nl.archive.ubuntu.com/ubuntu/#g' /etc/apt/sources.list.d/ubuntu.sources
  echo "apt mirror switched to nl.archive.ubuntu.com (backup: /root/ubuntu.sources.bak)"
fi
apt-get update -y -q >/dev/null 2>&1 || true
apt-get install -y -q python3 python3-venv python3-pip sqlite3 ufw curl >/dev/null
python3 --version
echo "sqlite3 $(sqlite3 --version | cut -d' ' -f1)"

step "1d. UFW"
SSH_PORT=$(sshd -T | awk '$1=="port"{p=$2} END{print p}')
if [ "$SSH_PORT" != "22" ]; then echo "SSH listens on $SSH_PORT, not 22 - refusing to enable UFW"; exit 1; fi
ufw default deny incoming >/dev/null
ufw default allow outgoing >/dev/null
ufw allow 22/tcp >/dev/null
ufw allow 80/tcp >/dev/null
ufw allow 443/tcp >/dev/null
ufw --force enable
ufw status verbose

step "1e. Google Gemini API reachability"
set +e
for url in "https://generativelanguage.googleapis.com/" "https://generativelanguage.googleapis.com/v1beta/models"; do
  curl -sS -m 15 -o /tmp/gem.out \
    -w "$url -> HTTP %{http_code}, ip %{remote_ip}, tls+connect %{time_appconnect}s, total %{time_total}s\n" "$url"
  echo "  body: $(head -c 300 /tmp/gem.out | tr '\n' ' ')"
done
rm -f /tmp/gem.out
set -e

step "2. Backend"
id khalen >/dev/null 2>&1 || useradd --system --home-dir "$APP" --no-create-home --shell /usr/sbin/nologin khalen
install -d -m 755 "$APP" "$APP/backend"
install -d -m 700 -o khalen -g khalen "$APP/data"
install -m 644 "$SRC/backend/app.py" "$SRC/backend/requirements.txt" "$APP/backend/"
[ -x "$APP/backend/venv/bin/python" ] || python3 -m venv "$APP/backend/venv"
"$APP/backend/venv/bin/pip" install -q --upgrade pip
"$APP/backend/venv/bin/pip" install -q -r "$APP/backend/requirements.txt"
"$APP/backend/venv/bin/pip" list 2>/dev/null | grep -Ei '^(fastapi|uvicorn|bcrypt|pyjwt|pydantic) '

if [ ! -f "$APP/.env" ]; then
  ( umask 077
    SECRET=$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')
    printf 'GEMINI_API_KEY=""\nJWT_SECRET="%s"\n' "$SECRET" > "$APP/.env" )
  echo ".env created with a new JWT_SECRET"
else
  echo ".env already exists - kept as is"
fi
chown root:root "$APP/.env"
chmod 600 "$APP/.env"
ls -l "$APP/.env"

install -m 644 "$SRC/khalen-backend.service" /etc/systemd/system/khalen-backend.service
systemctl daemon-reload
systemctl enable khalen-backend >/dev/null 2>&1
systemctl restart khalen-backend
for i in $(seq 1 15); do curl -fs http://127.0.0.1:8000/api/health >/dev/null && break; sleep 1; done
echo "service: $(systemctl is-active khalen-backend)"
curl -s http://127.0.0.1:8000/api/health; echo
echo "DB schema:"
runuser -u khalen -- sqlite3 "$APP/data/khalen.db" ".schema users" ".schema victories"

step "3. Nginx + frontend"
install -m 644 "$SRC/nginx-ratelimit.conf" /etc/nginx/conf.d/khalen-ratelimit.conf
install -m 644 "$SRC/khalen-proxy.conf" /etc/nginx/khalen-proxy.conf
install -m 644 "$SRC/khalen-headers.conf" /etc/nginx/khalen-headers.conf
install -m 644 "$SRC/nginx/khalen-app.conf" /etc/nginx/khalen-app.conf
if [ -s /etc/letsencrypt/live/khalen-k.com/fullchain.pem ]; then
  install -m 644 "$SRC/nginx/khalen-tls.conf" /etc/nginx/khalen-tls.conf
  install -m 644 "$SRC/nginx/khalen-k.conf" /etc/nginx/sites-available/khalen-k
else
  install -d -m 755 /var/www/letsencrypt
  install -m 644 "$SRC/nginx/khalen-http-bootstrap.conf" /etc/nginx/sites-available/khalen-k   # run tls.sh next
fi
ln -sf ../sites-available/khalen-k /etc/nginx/sites-enabled/khalen-k
rm -f /etc/nginx/sites-enabled/default
install -m 644 "$SRC/index.html" /var/www/html/index.html
nginx -t
systemctl reload nginx

step "Smoke test through Nginx"
U="smoke_$(date +%s)"
P="Sm0ke-$(openssl rand -hex 6)"
CK=$(mktemp)
DB="$APP/data/khalen.db"
# Registration needs a confirmed contact (e-mail code / Telegram bot): the account appears only after it.
# No real e-mail or bot message is sent here — the checks stop at the pending step, and the smoke
# account itself is written straight into the DB (bcrypt hash, current consent version).
reg() { curl -s -o /dev/null -w '%{http_code}' -H 'Content-Type: application/json' -d "$1" http://127.0.0.1/api/register; }
mkuser() {
  runuser -u khalen -- "$APP/backend/venv/bin/python" - "$DB" "$1" "$2" "$APP/backend/app.py" <<'PYEOF'
import datetime as dt, re, sqlite3, sys, bcrypt
db, u, p, src = sys.argv[1:5]
ver = re.search(r'CONSENT_VERSION = "([^"]+)"', open(src, encoding="utf-8").read()).group(1)
now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
c = sqlite3.connect(db, timeout=10)
with c:
    c.execute("INSERT INTO users (username, username_lc, password_hash, daily_requests_used, last_reset_date, created_at, "
              "consent_version, consent_given_at) VALUES (?, ?, ?, 0, ?, ?, ?, ?)",
              (u, u.lower(), bcrypt.hashpw(p.encode(), bcrypt.gensalt(12)).decode(), now.date().isoformat(),
               now.isoformat(), ver, now.isoformat()))
PYEOF
}
echo "weak password  -> $(reg "{\"username\":\"${U}x\",\"password\":\"12345\",\"consent\":true,\"channel\":\"telegram\"}") (expect 400)"
echo "no consent     -> $(reg "{\"username\":\"$U\",\"password\":\"$P\",\"channel\":\"telegram\"}") (expect 400)"
echo "no contact     -> $(reg "{\"username\":\"$U\",\"password\":\"$P\",\"consent\":true}") (expect 400: e-mail / Telegram required)"
echo "via Telegram   -> $(reg "{\"username\":\"$U\",\"password\":\"$P\",\"consent\":true,\"channel\":\"telegram\"}") (expect 202 = waits for the bot; 503 if the bot is not configured yet)"
echo "account before confirmation: $(runuser -u khalen -- sqlite3 "$DB" "SELECT COUNT(*) FROM users WHERE username='$U';") (expect 0)"
runuser -u khalen -- sqlite3 "$DB" "DELETE FROM pending_registrations WHERE username_lc = lower('$U');"
mkuser "$U" "$P"
echo "duplicate nick -> $(reg "{\"username\":\"$U\",\"password\":\"$P\",\"consent\":true,\"channel\":\"email\",\"email\":\"smoke@example.com\"}") (expect 409, no e-mail sent)"
echo "wrong password -> $(curl -s -o /dev/null -w '%{http_code}' -H 'Content-Type: application/json' -d "{\"username\":\"$U\",\"password\":\"wrong-pass\"}" http://127.0.0.1/api/login) (expect 401)"
echo "login          -> $(curl -s -o /dev/null -w '%{http_code}' -c "$CK" -H 'Content-Type: application/json' -d "{\"username\":\"$U\",\"password\":\"$P\"}" http://127.0.0.1/api/login) (expect 200)"
echo "me (cookie)    -> $(curl -s -b "$CK" http://127.0.0.1/api/me)"
echo "me (no auth)   -> $(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/api/me) (expect 401)"
echo "stored hash prefix: $(runuser -u khalen -- sqlite3 "$APP/data/khalen.db" "SELECT substr(password_hash,1,7) FROM users WHERE username='$U';")"
runuser -u khalen -- sqlite3 "$DB" "DELETE FROM users WHERE username='$U'; DELETE FROM pending_registrations WHERE username_lc = lower('$U');"
rm -f "$CK"
echo "smoke user removed"

rm -rf "$SRC"
echo; echo "ALL DONE"
