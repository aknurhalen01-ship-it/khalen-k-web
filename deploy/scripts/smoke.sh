#!/usr/bin/env bash
# Khalen K end-to-end smoke test (run on the server). Creates a throw-away account and deletes it.
set -uo pipefail
DB=/opt/khalen-k/data/khalen.db
if [ -s /etc/letsencrypt/live/khalen-k.com/fullchain.pem ]; then BASE=https://khalen-k.com; else BASE=http://127.0.0.1; fi
step() { echo; echo "===== $* ====="; }
code() { curl -s -o /dev/null -w '%{http_code}' "$@"; }
J=(-H 'Content-Type: application/json')

# The smoke test registers accounts and sends hits; snapshot today's analytics so they can be
# restored at the end and the real statistics are not inflated by deploys.
SNAP=$(mktemp)
chmod 644 "$SNAP"           # read back by the service user (only counters and hashes inside)
runuser -u khalen -- sqlite3 "$DB" ".mode list" ".separator |" \
  "SELECT 'D|' || metric || '|' || count FROM analytics_daily WHERE date = date('now');" \
  "SELECT 'U|' || date || '|' || visitor_hash FROM analytics_uniques;" > "$SNAP" 2>/dev/null || true
restore_analytics() {
  runuser -u khalen -- python3 - "$DB" "$SNAP" <<'PYEOF'
import sqlite3, sys, datetime as dt
db, snap = sys.argv[1], sys.argv[2]
day = dt.datetime.now(dt.timezone.utc).date().isoformat()
daily, uniques = {}, set()
for line in open(snap, encoding="utf-8"):
    kind, a, b = line.rstrip("\n").split("|", 2)
    if kind == "D": daily[a] = int(b)
    elif kind == "U": uniques.add((a, b))
c = sqlite3.connect(db, timeout=10)
with c:
    c.execute("DELETE FROM analytics_daily WHERE date = ?", (day,))
    c.executemany("INSERT INTO analytics_daily (date, metric, count) VALUES (?, ?, ?)", [(day, m, n) for m, n in daily.items()])
    for d, h in c.execute("SELECT date, visitor_hash FROM analytics_uniques").fetchall():
        if (d, h) not in uniques:
            c.execute("DELETE FROM analytics_uniques WHERE date = ? AND visitor_hash = ?", (d, h))
print("analytics restored to the pre-test snapshot")
PYEOF
  rm -f "$SNAP"
}
trap restore_analytics EXIT

step "Static + headers ($BASE)"
for p in / /app.js?v=40 /app.css?v=40 /sw.js /manifest.json /icons/icon-192.png /vendor/pdf.min.js /api/victories /api/victories/tags; do
  echo "GET $p -> $(curl -s -o /dev/null -w '%{http_code} %{content_type}' "$BASE$p")"
done
echo "page headers:"
curl -sI "$BASE/" | grep -iE '^(content-security-policy|x-content-type-options|x-frame-options|referrer-policy|permissions-policy|strict-transport-security|cache-control)' | sed 's/^/  /'
echo "api headers:"
curl -sI "$BASE/api/health" | grep -iE '^(cache-control|pragma|expires|content-security-policy)' | sed 's/^/  /'

step "Google sign-in"
echo "providers -> $(curl -s $BASE/api/auth/providers)"
GH=$(mktemp)
echo "GET /api/auth/google -> $(curl -s -o /dev/null -D "$GH" -w '%{http_code}' $BASE/api/auth/google) (expect 302)"
LOC=$(grep -i '^location:' "$GH" | tr -d '\r' | cut -d' ' -f2-)
echo "  host:          $(echo "$LOC" | cut -d'?' -f1)"
for p in response_type scope redirect_uri code_challenge_method prompt; do
  echo "  $p = $(echo "$LOC" | tr '?&' '\n\n' | grep "^$p=" | cut -d= -f2-)"
done
echo "  has state/nonce/code_challenge: $(echo "$LOC" | grep -c 'state=.*nonce=.*code_challenge=')"
echo "  cookie: $(grep -i '^set-cookie: khalen_oauth' "$GH" | tr -d '\r' | sed -E 's/khalen_oauth=[^;]+/khalen_oauth=<state.nonce.verifier>/')"
rm -f "$GH"
echo "callback without state cookie -> $(curl -s -o /dev/null -w '%{http_code} %{redirect_url}' "$BASE/api/auth/google/callback?code=x&state=y")"
echo "callback with error=access_denied -> $(curl -s -o /dev/null -w '%{http_code} %{redirect_url}' "$BASE/api/auth/google/callback?error=access_denied")"
echo "password login into a Google-only account is impossible: $(runuser -u khalen -- sqlite3 "$DB" "SELECT COUNT(*) FROM users WHERE google_sub_hash IS NOT NULL AND password_hash LIKE '\$2%';") accounts with both (expect 0)"

step "Registration + consent"
U="smoke_$(date +%s)"
P="Sm0ke-$(openssl rand -hex 6)"
CK=$(mktemp)
# a throw-away account exactly as a confirmed sign-up creates it (no real e-mail / Telegram is used here)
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
echo "register without consent  -> $(code "${J[@]}" -d "{\"username\":\"$U\",\"password\":\"$P\",\"channel\":\"telegram\"}" $BASE/api/register) (expect 400)"
echo "register consent=false    -> $(code "${J[@]}" -d "{\"username\":\"$U\",\"password\":\"$P\",\"consent\":false,\"channel\":\"telegram\"}" $BASE/api/register) (expect 400)"
echo "register without contact  -> $(code "${J[@]}" -d "{\"username\":\"$U\",\"password\":\"$P\",\"consent\":true}" $BASE/api/register) (expect 400: e-mail / Telegram required)"
echo "register via Telegram     -> $(code "${J[@]}" -d "{\"username\":\"$U\",\"password\":\"$P\",\"consent\":true,\"channel\":\"telegram\"}" $BASE/api/register) (expect 202: waits for the bot)"
echo "account before confirmation: $(runuser -u khalen -- sqlite3 "$DB" "SELECT COUNT(*) FROM users WHERE username='$U';") (expect 0)"
runuser -u khalen -- sqlite3 "$DB" "DELETE FROM pending_registrations WHERE username_lc = lower('$U');"
mkuser "$U" "$P"
echo "db consent: $(runuser -u khalen -- sqlite3 "$DB" "SELECT consent_version || ' @ ' || consent_given_at FROM users WHERE username='$U';")"
rm -f "$CK"; CK=$(mktemp)
echo "login                    -> $(code -c "$CK" "${J[@]}" -d "{\"username\":\"$U\",\"password\":\"$P\"}" $BASE/api/login) (expect 200)"
echo "me -> $(curl -s -b "$CK" $BASE/api/me)"

step "Victories: consent + server-side shredder"
BODY='{"title":"Тест Иванов Иван Иванович","before":"ИИН 8501 0130 0123, тел. +7 701 234 56 78, ivan@mail.kz, ЖТ-2026-0012345, г. Астана, ул. Абая, д. 5, кв. 12, заявитель Петров П.П.","after":"Жалоба удовлетворена, ответ отменён полностью","tags":["Акимат","ЖКХ","Хакер"]'
echo "post without consent -> $(code -b "$CK" "${J[@]}" -d "$BODY}" $BASE/api/victories) (expect 400)"
echo "post with consent    -> $(curl -s -b "$CK" "${J[@]}" -d "$BODY,\"consent\":true}" $BASE/api/victories)"
echo "stored: $(runuser -u khalen -- sqlite3 "$DB" "SELECT title || ' | ' || before_text || ' | tags=' || tags FROM victories v JOIN users u ON u.id = v.user_id WHERE u.username = '$U';")"
echo "post without login   -> $(code "${J[@]}" -d '{"title":"abc","before":"0123456789","after":"0123456789","consent":true}' $BASE/api/victories) (expect 401)"

step "Nickname"
NICK="Қыран-$(openssl rand -hex 2)"
echo "PATCH nick -> $(curl -s -o /dev/null -w '%{http_code}' -b "$CK" -X PATCH "${J[@]}" -d "{\"username\":\"$NICK\"}" $BASE/api/me/username) (expect 200)"
echo "reload: /api/me username = $(curl -s -b "$CK" $BASE/api/me | python3 -c 'import sys,json; print(json.load(sys.stdin)["username"])') (expect $NICK)"
echo "second change at once -> $(curl -s -o /dev/null -w '%{http_code}' -b "$CK" -X PATCH "${J[@]}" -d '{"username":"Другой ник"}' $BASE/api/me/username) (expect 429)"
echo "IIN as nick -> $(curl -s -o /dev/null -w '%{http_code}' -b "$CK" -X PATCH "${J[@]}" -d '{"username":"850101300123"}' $BASE/api/me/username) (expect 400)"
echo "no login -> $(curl -s -o /dev/null -w '%{http_code}' -X PATCH "${J[@]}" -d '{"username":"Кто-то"}' $BASE/api/me/username) (expect 401)"
U2="smoke2_$(date +%s)"; CK2=$(mktemp)
mkuser "$U2" "$P"
curl -s -o /dev/null -c "$CK2" "${J[@]}" -d "{\"username\":\"$U2\",\"password\":\"$P\"}" $BASE/api/login
NICK_UP=$(python3 -c "import sys; print(sys.argv[1].upper())" "$NICK")
echo "taken nick in other case -> $(curl -s -b "$CK2" -X PATCH "${J[@]}" -d "{\"username\":\"$NICK_UP\"}" $BASE/api/me/username) (expect 409)"
echo "login with new nick -> $(code "${J[@]}" -d "{\"username\":\"$NICK\",\"password\":\"$P\"}" $BASE/api/login) (expect 200)"
curl -s -o /dev/null -b "$CK2" -X DELETE $BASE/api/me; rm -f "$CK2"

step "SOS: Paws (read-only: no alerts are created, so no real volunteer gets an e-mail)"
echo "sos/config -> $(curl -s $BASE/api/sos/config | python3 -c 'import sys,json; d=json.load(sys.stdin); print(len(d["regions"]), "regions, email:", d["email"], "telegram:", d["telegram"])')"
echo "geo/detect (this server, NL IP) -> $(curl -s $BASE/api/geo/detect) (expect region null, available true)"
echo "sos feed -> $(code $BASE/api/sos?region=ala) (expect 200)"
echo "sos post as guest -> $(code "${J[@]}" -d '{"region":"ala","category":"lost","landmark":"abc","description":"0123456789","contact_info":"@test_x","consent":true}' $BASE/api/sos) (expect 401)"
echo "telegram webhook without secret -> $(code "${J[@]}" -d '{"update_id":1}' $BASE/api/telegram/webhook) (expect 403)"
echo "telegram webhook wrong secret -> $(code "${J[@]}" -H 'X-Telegram-Bot-Api-Secret-Token: nope' -d '{"update_id":1}' $BASE/api/telegram/webhook) (expect 403)"
echo "sos/config telegram_bot -> $(curl -s $BASE/api/sos/config | python3 -c 'import sys,json; print(json.load(sys.stdin).get("telegram_bot") or "-")')"
echo "rescue reports feed ->$(code "$BASE/api/sos?view=reports") (expect 200)"
echo "one-click close is gone -> $(code -b "$CK" -X POST $BASE/api/sos/1/resolve) (expect 410)"
echo "photo report as guest -> $(code "${J[@]}" -d '{"text":"0123456789","photos":[]}' $BASE/api/sos/1/report) (expect 401)"
echo "photo report by a non-volunteer -> $(curl -s -b "$CK" "${J[@]}" -d '{"text":"0123456789 test","photos":[]}' $BASE/api/sos/999999/report | python3 -c 'import sys,json; print(json.load(sys.stdin).get("code"))') (expect volunteer_required)"
echo "AI Response Analyzer without a confirmed contact -> $(curl -s -b "$CK" -X POST $BASE/api/lawyer/run | python3 -c 'import sys,json; print(json.load(sys.stdin).get("code"))') (expect verification_required)"
echo "AI Response Analyzer as guest -> $(code -X POST $BASE/api/lawyer/run) (expect 401)"
echo "me: contact_verified / can_close_reports -> $(curl -s -b "$CK" $BASE/api/me | python3 -c 'import sys,json; d=json.load(sys.stdin); print(d["contact_verified"], d["can_close_reports"])') (expect False False)"
echo "subscribe bad e-mail ->$(code "${J[@]}" -d '{"region":"ala","email":"nope","consent":true}' $BASE/api/sos/subscribe) (expect 400)"
echo "admin volunteers, normal user -> $(code -b "$CK" $BASE/api/admin/sos/volunteers) (expect 403)"
echo "unsubscribe with a bogus token -> $(curl -s -o /dev/null -w '%{http_code} %{redirect_url}' "$BASE/api/sos/unsubscribe?token=bogus")"

step "Admin + analytics"
echo "admin stats, no login   -> $(code $BASE/api/admin/stats) (expect 401)"
echo "admin stats, normal user -> $(code -b "$CK" $BASE/api/admin/stats) (expect 403)"
echo "admin users, normal user -> $(code -b "$CK" $BASE/api/admin/users) (expect 403)"
echo "admin delete, normal user -> $(code -b "$CK" -X DELETE $BASE/api/admin/victories/1) (expect 403)"
echo "register «khalen» via form -> $(code "${J[@]}" -d '{"username":"Khalen","password":"Str0ng-pass-123","consent":true}' $BASE/api/register) (expect 400)"
echo "/api/me is_admin for normal user: $(curl -s -b "$CK" $BASE/api/me | python3 -c 'import sys,json; print(json.load(sys.stdin)["is_admin"])') (expect False)"
PV0=$(runuser -u khalen -- sqlite3 "$DB" "SELECT COALESCE(SUM(count),0) FROM analytics_daily WHERE date=date('now') AND metric='page_views';")
echo "hit page_view -> $(code "${J[@]}" -d '{"event":"page_view"}' $BASE/api/analytics/hit) (expect 204)"
echo "hit with DNT  -> $(code "${J[@]}" -H 'DNT: 1' -d '{"event":"page_view"}' $BASE/api/analytics/hit) (expect 204, not counted)"
echo "hit unknown   -> $(code "${J[@]}" -d '{"event":"evil"}' $BASE/api/analytics/hit) (expect 400)"
PV1=$(runuser -u khalen -- sqlite3 "$DB" "SELECT COALESCE(SUM(count),0) FROM analytics_daily WHERE date=date('now') AND metric='page_views';")
echo "page_views today: $PV0 -> $PV1 (expect +1)"
echo "uniques table holds only 64-hex hashes: $(runuser -u khalen -- sqlite3 "$DB" "SELECT COUNT(*) FROM analytics_uniques WHERE length(visitor_hash) != 64 OR visitor_hash GLOB '*[^0-9a-f]*';") bad rows (expect 0)"
SRVIP=$(curl -s -4 -m 5 https://api.ipify.org 2>/dev/null || echo "<SERVER_IP>")
echo "server IP present anywhere in DB: $(runuser -u khalen -- sqlite3 "$DB" .dump | grep -c "$SRVIP") (expect 0)"

step "Delete account"
echo "DELETE /api/me -> $(curl -s -b "$CK" -X DELETE $BASE/api/me)"
echo "me after delete -> $(code -b "$CK" $BASE/api/me) (expect 401: old session is dead)"
echo "rows left for $U: users=$(runuser -u khalen -- sqlite3 "$DB" "SELECT COUNT(*) FROM users WHERE username='$U';"), victories with NULL author since delete: n/a"
echo "login after delete -> $(code "${J[@]}" -d "{\"username\":\"$U\",\"password\":\"$P\"}" $BASE/api/login) (expect 401)"
rm -f "$CK"

step "No IPs in logs"
echo "nginx access_log directives active: $(nginx -T 2>/dev/null | grep -E '^\s*access_log' | sort | uniq -c | tr -s ' ' | tr '\n' ';')"
echo "uvicorn flags: $(systemctl show khalen-backend -p ExecStart | grep -oE -- '--no-access-log|--proxy-headers' | tr '\n' ' ')"
echo "journal lines with IPv4 in last 5 min: $(journalctl -u khalen-backend --since '-5min' --no-pager -o cat | grep -cE '([0-9]{1,3}\.){3}[0-9]{1,3}')"
echo "users now: $(runuser -u khalen -- sqlite3 "$DB" 'SELECT COUNT(*) FROM users;')"

step "Security perimeter (live)"
sec() { if eval "$2"; then echo "SEC PASS  $1"; else echo "SEC FAIL  $1"; fi; }
H=$(curl -sI https://khalen-k.com/)
sec "HSTS 2y + includeSubDomains + preload" "grep -qi 'strict-transport-security: max-age=63072000; includeSubDomains; preload' <<<\"\$H\""
sec "CSP script-src 'self', no unsafe" "grep -i '^content-security-policy' <<<\"\$H\" | grep -q \"script-src 'self';\" && ! grep -i '^content-security-policy' <<<\"\$H\" | grep -qi unsafe"
sec "X-Frame-Options DENY" "grep -qi '^x-frame-options: DENY' <<<\"\$H\""
sec "X-Content-Type-Options nosniff" "grep -qi '^x-content-type-options: nosniff' <<<\"\$H\""
sec "Referrer-Policy no-referrer" "grep -qi '^referrer-policy: no-referrer' <<<\"\$H\""
sec "Permissions-Policy present" "grep -qi '^permissions-policy: camera=()' <<<\"\$H\""
sec "no nginx version / X-Powered-By" "! grep -qiE '^server: nginx/|^x-powered-by' <<<\"\$H\""
for p in /docs /redoc /openapi.json /.env /.git/config /api/sos/photos/..%2f..%2f.env; do
  sec "$p -> 404" "[ \"\$(curl -s -o /dev/null -w '%{http_code}' https://khalen-k.com$p)\" = 404 ]"
done
sec "TLS 1.1 refused" "! (echo | timeout 5 openssl s_client -connect khalen-k.com:443 -tls1_1 2>/dev/null | grep -q 'Cipher is [A-Z]')"
sec "TLS 1.3 offered" "echo | timeout 5 openssl s_client -connect khalen-k.com:443 -tls1_3 2>/dev/null | grep -q TLSv1.3"
sec "CSRF: foreign Origin POST -> 403" "[ \"\$(curl -s -o /dev/null -w '%{http_code}' -X POST -H 'Origin: https://evil.example' https://khalen-k.com/api/logout)\" = 403 ]"
sec "422 does not echo input" "! curl -s -X POST -H 'Content-Type: application/json' -d '{\"username\":\"<b>x</b>\",bad' https://khalen-k.com/api/login | grep -q '<b>'"
sec ".env 600 root" "[ \"\$(stat -c '%a %U' /opt/khalen-k/.env)\" = '600 root' ]"
sec "data dir 700, DB 600" "[ \"\$(stat -c %a /opt/khalen-k/data)\" = 700 ] && [ \"\$(stat -c %a /opt/khalen-k/data/khalen.db)\" = 600 ]"
sec "sos_photos 700, every photo 600" "[ \"\$(stat -c %a /opt/khalen-k/data/sos_photos)\" = 700 ] && [ -z \"\$(find /opt/khalen-k/data/sos_photos -type f ! -perm 600)\" ]"
sec "backups 700, files not group/world-readable" "[ \"\$(stat -c %a /opt/khalen-k/backups)\" = 700 ] && [ -z \"\$(find /opt/khalen-k/backups -type f -perm /077)\" ]"
sec "backend listens on 127.0.0.1:8000 only" "ss -ltn | grep -q '127.0.0.1:8000 ' && ! ss -ltn | grep -qE '(0\.0\.0\.0|\*|\[::\]):8000 '"
sec "WARP proxy on 127.0.0.1:40000 only" "! ss -ltn | grep -qE '(0\.0\.0\.0|\*|\[::\]):40000 '"
sec "ufw active, default deny incoming" "ufw status verbose | grep -q 'Status: active' && ufw status verbose | grep -q 'deny (incoming)'"
sec "ufw allows only 22, 80, 443 (VPN port is published by Docker itself)" "[ -z \"\$(ufw status | awk '/ALLOW/ {print \$1}' | grep -vE '^(22|80|443)/tcp$')\" ]"
SSHD=$(sshd -T 2>/dev/null || true)     # captured first: «sshd -T | grep -q» dies of SIGPIPE under pipefail
sec "SSH: no passwords, key-only root" "grep -q '^passwordauthentication no' <<<\"\$SSHD\" && grep -q '^permitrootlogin prohibit-password' <<<\"\$SSHD\""
sec "nginx logs hold no client IPs" "! cat /var/log/nginx/*.log 2>/dev/null | grep -qE '([0-9]{1,3}\.){3}[0-9]{1,3}'"
sec "nginx.conf: no access_log to a file" "! nginx -T 2>/dev/null | grep -qE '^\s*access_log\s+/'"
sec "backend unit: UMask 0077 + sandbox" "systemctl show khalen-backend -p UMask | grep -q 0077 && systemctl show khalen-backend -p PrivateDevices | grep -q yes"
