#!/usr/bin/env bash
# Domain + Let's Encrypt TLS for khalen-k.com. Idempotent.
set -euo pipefail
SRC=/tmp/khalen-deploy
DOMAIN=khalen-k.com
WWW=www.khalen-k.com
IP="${SERVER_IP:?export SERVER_IP=<SERVER_IP> (the address khalen-k.com must resolve to)}"
ACME=/var/www/letsencrypt
export DEBIAN_FRONTEND=noninteractive
find "$SRC" -type f \( -name '*.sh' -o -name '*.py' -o -name '*.conf' -o -name '*.txt' -o -name '*.service' \) -exec sed -i 's/\r$//' {} +
step() { echo; echo "===== $* ====="; }

step "Packages"
apt-get install -y -q certbot bind9-dnsutils >/dev/null
certbot --version

step "1. DNS"
for attempt in $(seq 1 10); do
  ok=1
  for n in "$DOMAIN" "$WWW"; do
    for r in 8.8.8.8 1.1.1.1; do
      got=$(dig +short A "$n" @"$r" | grep -E '^[0-9.]+$' | sort -u | tr '\n' ' ')
      echo "$n @$r -> ${got:-none}"
      [ "$got" = "$IP " ] || ok=0
    done
  done
  [ $ok = 1 ] && break
  echo "DNS not ready yet (attempt $attempt/10), waiting 60s..."; sleep 60
done
[ $ok = 1 ] || { echo "DNS still does not point to $IP - stopping"; exit 1; }
echo "AAAA: $(dig +short AAAA $DOMAIN @8.8.8.8 | tr '\n' ' ')(empty is fine)"
echo "CAA:  $(dig +short CAA $DOMAIN @8.8.8.8 | tr '\n' ' ')(empty = any CA allowed)"

step "2. Nginx phase 1 (HTTP + ACME webroot)"
install -d -m 755 "$ACME/.well-known/acme-challenge"
install -m 644 "$SRC/khalen-headers.conf" /etc/nginx/khalen-headers.conf
install -m 644 "$SRC/khalen-proxy.conf" /etc/nginx/khalen-proxy.conf
install -m 644 "$SRC/nginx/khalen-app.conf" /etc/nginx/khalen-app.conf
if [ ! -s "/etc/letsencrypt/live/$DOMAIN/fullchain.pem" ]; then
  install -m 644 "$SRC/nginx/khalen-http-bootstrap.conf" /etc/nginx/sites-available/khalen-k
  nginx -t
  systemctl reload nginx
  sleep 2
fi
TOKEN="probe-$(openssl rand -hex 8)"
echo "$TOKEN" > "$ACME/.well-known/acme-challenge/$TOKEN"
for n in "$DOMAIN" "$WWW"; do
  echo "ACME webroot via http://$n -> $(curl -s -m 10 "http://$n/.well-known/acme-challenge/$TOKEN")"
done
rm -f "$ACME/.well-known/acme-challenge/$TOKEN"

step "3. Certificate"
certbot certonly --webroot -w "$ACME" -d "$DOMAIN" -d "$WWW" \
  --agree-tos --register-unsafely-without-email --non-interactive --keep-until-expiring
certbot certificates 2>/dev/null | grep -E 'Certificate Name|Domains|Expiry'

step "4. Nginx phase 2 (HTTPS + redirects)"
install -m 644 "$SRC/nginx/khalen-tls.conf" /etc/nginx/khalen-tls.conf
install -m 644 "$SRC/nginx/khalen-k.conf" /etc/nginx/sites-available/khalen-k
ln -sf ../sites-available/khalen-k /etc/nginx/sites-enabled/khalen-k
nginx -t
systemctl reload nginx
sleep 2

step "4b. Secure cookies"
ENV=/opt/khalen-k/.env
if grep -q '^COOKIE_SECURE=' "$ENV"; then sed -i 's/^COOKIE_SECURE=.*/COOKIE_SECURE="1"/' "$ENV"; else echo 'COOKIE_SECURE="1"' >> "$ENV"; fi
chmod 600 "$ENV"
grep -c '^COOKIE_SECURE="1"' "$ENV" | sed 's/^/COOKIE_SECURE lines: /'
systemctl restart khalen-backend
for i in $(seq 1 20); do curl -fs http://127.0.0.1:8000/api/health >/dev/null && break; sleep 1; done
sleep 3
echo "backend: $(systemctl is-active khalen-backend)"

step "4c. Auto-renewal"
install -d -m 755 /etc/letsencrypt/renewal-hooks/deploy
printf '#!/bin/sh\nsystemctl reload nginx\n' > /etc/letsencrypt/renewal-hooks/deploy/reload-nginx.sh
chmod 755 /etc/letsencrypt/renewal-hooks/deploy/reload-nginx.sh
systemctl enable --now certbot.timer >/dev/null 2>&1 || true
systemctl list-timers certbot.timer --no-pager | head -n 2
grep -E '^(authenticator|webroot_path)' "/etc/letsencrypt/renewal/$DOMAIN.conf" || true
DRY=$(certbot renew --dry-run 2>&1 || true)
echo "$DRY" | grep -iE 'Congratulations|success|fail|error' || true

step "5. Checks"
for u in "http://$DOMAIN/" "http://$WWW/" "https://$WWW/" "http://$IP/" "https://$DOMAIN/"; do
  echo "$u -> $(curl -s -o /dev/null -m 10 -w '%{http_code} %{redirect_url}' "$u")"
done
echo "TLS: $(echo | openssl s_client -connect $DOMAIN:443 -servername $DOMAIN 2>/dev/null | openssl x509 -noout -issuer -subject -enddate | tr '\n' ' ')"
echo "verify: $(curl -s -o /dev/null -w '%{ssl_verify_result}' https://$DOMAIN/) (0 = trusted)"
echo "HSTS: $(curl -sI https://$DOMAIN/ | grep -i strict-transport)"

U="smoke_$(date +%s)"
P="Sm0ke-$(openssl rand -hex 6)"
CK=$(mktemp); HDR=$(mktemp)
DB=/opt/khalen-k/data/khalen.db
# Registration needs a confirmed contact (e-mail code / Telegram bot): the account appears only after it.
# No real e-mail or bot message is sent here — the checks stop at the pending step, and the smoke
# account itself is written straight into the DB (bcrypt hash, current consent version).
reg() { curl -s -o /dev/null -w '%{http_code}' -H 'Content-Type: application/json' -d "$1" https://$DOMAIN/api/register; }
mkuser() {
  runuser -u khalen -- /opt/khalen-k/backend/venv/bin/python - "$DB" "$1" "$2" <<'PYEOF'
import datetime as dt, re, sqlite3, sys, bcrypt
db, u, p = sys.argv[1:4]
ver = re.search(r'CONSENT_VERSION = "([^"]+)"', open("/opt/khalen-k/backend/app.py", encoding="utf-8").read()).group(1)
now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
c = sqlite3.connect(db, timeout=10)
with c:
    c.execute("INSERT INTO users (username, username_lc, password_hash, daily_requests_used, last_reset_date, created_at, "
              "consent_version, consent_given_at) VALUES (?, ?, ?, 0, ?, ?, ?, ?)",
              (u, u.lower(), bcrypt.hashpw(p.encode(), bcrypt.gensalt(12)).decode(), now.date().isoformat(),
               now.isoformat(), ver, now.isoformat()))
PYEOF
}
echo "register, no contact  -> $(reg "{\"username\":\"$U\",\"password\":\"$P\",\"consent\":true}") (expect 400)"
echo "register via Telegram -> $(reg "{\"username\":\"$U\",\"password\":\"$P\",\"consent\":true,\"channel\":\"telegram\"}") (expect 202; 503 if the bot is not configured)"
echo "account before confirmation: $(runuser -u khalen -- sqlite3 "$DB" "SELECT COUNT(*) FROM users WHERE username='$U';") (expect 0)"
runuser -u khalen -- sqlite3 "$DB" "DELETE FROM pending_registrations WHERE username_lc = lower('$U');"
mkuser "$U" "$P"
echo "login    -> $(curl -s -o /dev/null -D "$HDR" -c "$CK" -w '%{http_code}' -H 'Content-Type: application/json' -d "{\"username\":\"$U\",\"password\":\"$P\"}" https://$DOMAIN/api/login)"
echo "cookie:  $(grep -i '^set-cookie' "$HDR" | sed -E 's/khalen_token=[^;]+/khalen_token=<jwt>/' | tr -d '\r')"
echo "me       -> $(curl -s -b "$CK" https://$DOMAIN/api/me)"
echo "bad pass -> $(curl -s -o /dev/null -w '%{http_code}' -H 'Content-Type: application/json' -d "{\"username\":\"$U\",\"password\":\"wrong-pass\"}" https://$DOMAIN/api/login)"
runuser -u khalen -- sqlite3 "$DB" "DELETE FROM users WHERE username='$U'; DELETE FROM pending_registrations WHERE username_lc = lower('$U');"
rm -f "$CK" "$HDR"
echo "smoke user removed; users: $(runuser -u khalen -- sqlite3 /opt/khalen-k/data/khalen.db 'SELECT COUNT(*) FROM users;')"

rm -rf "$SRC"
echo; echo "TLS DONE"
