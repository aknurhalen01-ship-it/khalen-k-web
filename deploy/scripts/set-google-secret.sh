#!/usr/bin/env bash
# Rotate GOOGLE_CLIENT_SECRET without the secret ever appearing in chat, shell history or the process list.
# Run from your computer:   ssh -t root@<SERVER_IP> /root/set-google-secret.sh
set -euo pipefail
ENV=/opt/khalen-k/.env

read -rsp "Новый GOOGLE_CLIENT_SECRET (ввод скрыт): " SECRET; echo
SECRET="$(printf '%s' "$SECRET" | tr -d '[:space:]')"
if ! printf '%s' "$SECRET" | grep -qE '^GOCSPX-[A-Za-z0-9_-]{20,}$'; then
  echo "Не похоже на секрет Google (ожидается GOCSPX-… латиницей и цифрами). .env не изменён."
  exit 1
fi

cp -a "$ENV" "$ENV.bak-$(date +%Y%m%d-%H%M%S)"
tmp="$(mktemp "$ENV.XXXX")"
grep -v '^GOOGLE_CLIENT_SECRET=' "$ENV" > "$tmp" || true
printf 'GOOGLE_CLIENT_SECRET="%s"\n' "$SECRET" >> "$tmp"
chown root:root "$tmp"; chmod 600 "$tmp"
mv "$tmp" "$ENV"
unset SECRET

systemctl restart khalen-backend
for i in $(seq 1 20); do curl -fs http://127.0.0.1:8000/api/health >/dev/null && break; sleep 1; done
echo "Секрет обновлён (окончание: …$(grep '^GOOGLE_CLIENT_SECRET=' "$ENV" | tr -d '"' | tail -c 5))."
echo "Бэкенд: $(systemctl is-active khalen-backend); вход через Google: $(curl -s http://127.0.0.1:8000/api/auth/providers)"
ls "$ENV".bak-* 2>/dev/null | head -n -3 | xargs -r rm -f   # keep only the 3 newest backups
