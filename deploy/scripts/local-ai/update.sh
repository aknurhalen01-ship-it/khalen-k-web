#!/bin/bash
# Updates ONLY the /local-ai files (backend module + static page). Backs up first; rolls back on a failed check.
set -euo pipefail
S=/root/local-ai-staging
TS=$(date +%Y%m%d-%H%M%S)
BK=/opt/khalen-k/backups/local-ai-$TS
mkdir -p "$BK" && chmod 700 "$BK"
cp -p /opt/khalen-k/backend/local_node.py /var/www/html/local-ai/index.html /var/www/html/local-ai/local-ai.css \
      /var/www/html/local-ai/local-ai.js "$BK/"
echo "backup: $BK"

rollback() {
  echo "!! ROLLBACK: $1"
  install -o root -g root -m 644 "$BK/local_node.py" /opt/khalen-k/backend/local_node.py
  install -o root -g root -m 644 "$BK/index.html" "$BK/local-ai.css" "$BK/local-ai.js" /var/www/html/local-ai/
  systemctl restart khalen-backend
  exit 1
}

/opt/khalen-k/backend/venv/bin/python -c "import ast; ast.parse(open('$S/local_node.py').read())" \
  || { echo "syntax error in new local_node.py — nothing changed"; exit 1; }
install -o root -g root -m 644 "$S/local_node.py" /opt/khalen-k/backend/local_node.py
install -o root -g root -m 644 "$S/index.html" "$S/local-ai.css" "$S/local-ai.js" /var/www/html/local-ai/

systemctl restart khalen-backend
for i in $(seq 1 30); do curl -sf -m 2 http://127.0.0.1:8000/api/health >/dev/null && break; sleep 1; done
curl -sf -m 2 http://127.0.0.1:8000/api/health >/dev/null || rollback "backend health"
curl -sf -m 10 http://127.0.0.1:8000/api/local-node/status >/dev/null || rollback "local-node status"
curl -sf -m 5 https://khalen-k.com/local-ai/ >/dev/null || rollback "page"
echo "UPDATE_OK $TS"
