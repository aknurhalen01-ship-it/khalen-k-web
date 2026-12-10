#!/usr/bin/env bash
# Create the administrator account «khalen» or set a new password for it.
# The admin login is closed for public registration; this is the only way to set its password.
# Run from your computer:   ssh -t root@<SERVER_IP> /root/set-admin-password.sh
set -euo pipefail
DB=/opt/khalen-k/data/khalen.db
PY=/opt/khalen-k/backend/venv/bin/python

read -rsp "Новый пароль для khalen (ввод скрыт, от 10 символов): " P1; echo
read -rsp "Повторите пароль: " P2; echo
if [ "$P1" != "$P2" ]; then echo "Пароли не совпадают — ничего не изменено."; exit 1; fi
if [ "${#P1}" -lt 10 ]; then echo "Нужно не меньше 10 символов — ничего не изменено."; exit 1; fi

# the password goes through stdin only (never argv / history); runs as the service user so the DB stays theirs
printf '%s' "$P1" | runuser -u khalen -- "$PY" -c '
import sys, sqlite3, datetime as dt, bcrypt
pw = sys.stdin.read().encode("utf-8")[:72]
h = bcrypt.hashpw(pw, bcrypt.gensalt(rounds=12)).decode()
now = dt.datetime.now(dt.timezone.utc)
c = sqlite3.connect(sys.argv[1], timeout=10)
with c:
    r = c.execute("SELECT id FROM users WHERE username_lc = ?", ("khalen",)).fetchone()
    if r:
        c.execute("UPDATE users SET password_hash = ?, is_admin = 1 WHERE id = ?", (h, r[0]))
        print("Пароль администратора khalen обновлён (ID %d)." % r[0])
    else:
        c.execute("INSERT INTO users (username, username_lc, password_hash, daily_requests_used, "
                  "last_reset_date, created_at, is_admin) VALUES (?, ?, ?, 0, ?, ?, 1)",
                  ("khalen", "khalen", h, now.date().isoformat(), now.isoformat(timespec="seconds")))
        print("Аккаунт администратора khalen создан.")
' "$DB"
unset P1 P2
echo "Войдите на https://khalen-k.com/#account с логином khalen — появится вкладка «ME»."
