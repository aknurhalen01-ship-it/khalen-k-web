#!/bin/bash
# Deploys the hidden /local-ai page. Backs up first; rolls back on any failed check.
set -euo pipefail
S=/root/local-ai-staging
B=/opt/khalen-k/backups
TS=$(date +%Y%m%d-%H%M%S)
APP=/opt/khalen-k/backend/app.py
NG=/etc/nginx/khalen-app.conf

# ---- 1. backups (same naming as the site's own backups)
tar -czf "$B/code-$TS-pre-local-ai.tar.gz" --exclude=venv --exclude=__pycache__ -C /opt/khalen-k backend
tar -czf "$B/web-nginx-$TS-pre-local-ai.tar.gz" -C / etc/nginx
chmod 600 "$B"/*-"$TS"-pre-local-ai.tar.gz
cp -p "$APP" "$S/app.py.orig"; cp -p "$NG" "$S/khalen-app.conf.orig"
echo "backups: $B/*-$TS-pre-local-ai.tar.gz"

rollback() {
  echo "!! ROLLBACK: $1"
  cp -p "$S/app.py.orig" "$APP"; cp -p "$S/khalen-app.conf.orig" "$NG"
  rm -f /opt/khalen-k/backend/local_node.py; rm -rf /var/www/html/local-ai
  nginx -t && systemctl reload nginx
  systemctl restart khalen-backend
  exit 1
}

# ---- 2. backend: new module + two lines in app.py
install -o root -g root -m 644 "$S/local_node.py" /opt/khalen-k/backend/local_node.py
if ! grep -q 'import local_node' "$APP"; then
  python3 - "$APP" <<'PY'
import sys
p = sys.argv[1]
s = open(p, encoding="utf-8").read()
anchor = 'app = FastAPI(title="Khalen K", lifespan=lifespan,\n              docs_url=None, redoc_url=None, openapi_url=None)\n'
assert s.count(anchor) == 1, "anchor not found"
s = s.replace(anchor, anchor + "\n# Hidden page /local-ai: proxy to the home GPU node k-ai-local (token stays on the server)\n"
              "import local_node  # noqa: E402\napp.include_router(local_node.router)\n", 1)
open(p, "w", encoding="utf-8").write(s)
PY
fi
cd /opt/khalen-k/backend
sudo -u khalen env PYTHONDONTWRITEBYTECODE=1 ./venv/bin/python -c "import ast,sys; ast.parse(open('app.py').read()); ast.parse(open('local_node.py').read())" || rollback "syntax"

# ---- 3. static page
install -d -o root -g root -m 755 /var/www/html/local-ai
install -o root -g root -m 644 "$S/index.html" "$S/local-ai.css" "$S/local-ai.js" /var/www/html/local-ai/

# ---- 4. nginx: insert the block right before the generic "location /api/ {"
if ! grep -q 'location = /api/local-node/ask' "$NG"; then
  python3 - "$NG" "$S/nginx-local-ai.conf" <<'PY'
import sys
p, blk = sys.argv[1], open(sys.argv[2], encoding="utf-8").read()
s = open(p, encoding="utf-8").read()
anchor = "location /api/ {\n"
assert s.count(anchor) == 1, "nginx anchor not found"
s = s.replace(anchor, blk.lstrip("\n") + anchor, 1)
open(p, "w", encoding="utf-8").write(s)
PY
fi
nginx -t 2>&1 || rollback "nginx -t"

# ---- 5. apply
systemctl restart khalen-backend
for i in $(seq 1 30); do
  curl -sf -m 2 http://127.0.0.1:8000/api/health >/dev/null && break
  sleep 1
done
curl -sf -m 2 http://127.0.0.1:8000/api/health >/dev/null || rollback "backend health"
systemctl reload nginx
curl -sf -m 5 https://khalen-k.com/api/health >/dev/null || rollback "site health"
echo "DEPLOY_OK $TS"
