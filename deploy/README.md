# Khalen K — deployment

Production: `root@<SERVER_IP>` (Ubuntu, nginx 1.28, Python venv), domain `khalen-k.com`.
The repository mirrors the server one to one (checked 2026-12-10: every file of `backend/`, `web/`, the nginx
configs and the systemd units is byte-identical). Secrets never live in the repository — see «Secrets».

## Layout

| Repository | Server | What |
|---|---|---|
| `backend/*.py`, `requirements.txt` | `/opt/khalen-k/backend/` (+ `venv/`) | FastAPI app (`app.py`), modules, `seo.py`, `ping_indexnow.py` |
| `backend/tests/` | — (not deployed) | self-tests: `python -m pytest -q backend/tests/pytest_suite.py` (20 suites) |
| `web/` | `/var/www/html/` | SPA (`index.html`, `app.js`, `i18n.js`, `app.css`, `sw.js`), `robots.txt`, IndexNow key file, `kai/appk/*.apk` |
| `deploy/nginx/nginx.conf` | `/etc/nginx/nginx.conf` | main config (`access_log off`: no client IPs are logged) |
| `deploy/nginx/conf.d/khalen-ratelimit.conf` | `/etc/nginx/conf.d/` | rate-limit zones `khalen_api`, `khalen_hits`, `khalen_auth`, `khalen_post` |
| `deploy/nginx/khalen-*.conf` | `/etc/nginx/` | `app` (static + `/api/`), `headers` (CSP etc.), `proxy`, `seo-proxy`, `tls`, `nolog`; `http-bootstrap` only before TLS |
| `deploy/nginx/sites-available/khalen-k` | `/etc/nginx/sites-available/khalen-k` (symlinked in `sites-enabled/`) | the vhost |
| `deploy/systemd/khalen-backend.service` | `/etc/systemd/system/` | uvicorn on 127.0.0.1:8000, user `khalen`, `EnvironmentFile=/opt/khalen-k/.env` |
| `deploy/systemd/khalen-indexnow.{service,timer}` | `/etc/systemd/system/` | IndexNow ping every 6 h (see «SEO») |
| `deploy/systemd/warp-bridge.service`, `deploy/vpn/` | `/etc/systemd/system/`, `/opt/amnezia/amnezia-xray/` | Amnezia Xray VPN + NAT bridge to Cloudflare WARP (Gemini egress) — `deploy/vpn/README.md` |
| `deploy/scripts/backup.sh` | `/opt/khalen-k/backup.sh` (root, 700) | nightly DB + photo backup, root crontab `0 3 * * * /opt/khalen-k/backup.sh >/dev/null 2>&1` |
| `deploy/scripts/set-admin-password.sh` | `/root/set-admin-password.sh` | set the «khalen» admin password (stdin only) |
| — | `/opt/khalen-k/data/` | SQLite `khalen.db` (WAL) + SOS photos — **data, never in git** |
| — | `/opt/khalen-k/.env` (root, 600) | secrets — **never in git** |
| `backend/prompts.example.json` (format only) | `/opt/khalen-k/prompts/appk_prompts.json` (root:khalen, 640) | proprietary analyzer prompts (`APPK_PROMPT_FILE`) — **never in git**; without it the analyzer reports «unavailable» |
| `backend/local_node.py` (client only) | `/etc/k-ai-local/node.json` (root:khalen, 640) | address + token of the private LLM node — **never in git** |
| — | `/var/www/html/family-sos/`, older `kai/appk/K-Ai-APPK-v1.0.0…v1.0.8.apk` | server-only downloads, kept by the deploy (no `--delete`) |

## Everyday deploy (backend + web)

Needs the USB flash drive with `<drive>:\.ssh\id_ed25519` (the key exists nowhere else).

```powershell
.\deploy\scripts\update.ps1 -DryRun        # what would change
.\deploy\scripts\update.ps1                # backend + web, restart, health check
.\deploy\scripts\update.ps1 -WebOnly       # or -BackendOnly, -NoRestart
```

`update.sh` (what `update.ps1` runs): syntax check → upload → backups (`code-<ts>.tar.gz`, `web-<ts>.tar.gz`,
`backup.sh`) → rsync by checksum without `--delete` → restart `khalen-backend` → `/api/health`; automatic rollback
of `backend/` if the health check fails. Options: `--backend-only`, `--web-only`, `--with-apk`, `--no-restart`.
It does **not** ship `backend/tests/`, nginx configs or systemd units — those are installed by hand (below).

After changing `web/`, bump `?v=N` in `index.html` (3×) and `CACHE` / `SHELL` in `sw.js`.

## SEO

Isolated add-on: `app.py` only has `app.include_router(seo_router)`; nothing else in the app depends on it.

- **`backend/seo.py`** — opens SQLite **read-only** (`file:…?mode=ro`, only `SELECT`), imports nothing from `app.py`.
  - `GET/HEAD /sitemap.xml`: `/`, `/arnur`, `/victories`, `/sos/reports`, every Arnur post, real victories
    (`is_demo = 0`), closed rescue reports only.
  - Pre-rendered pages `/arnur[/id]`, `/victories[/id]`, `/sos/reports`, `/sos/report/{id}`: the normal `index.html`
    with its own `<title>`, description, canonical, Open Graph, Schema.org JSON-LD (`Article` for posts; the home
    page carries `WebSite` + `SoftwareApplication` + `Person` with `sameAs` Telegram), the text inside `<main>`,
    «Читайте также / Другие разделы» links, and `<meta name="khalen-route">` for the SPA (CSP forbids inline JS;
    JSON-LD is a non-executable data block, so the CSP needs no hash).
  - Sleep mode → every page `503` + `Retry-After: 3600`. Missing / demo / not-public id → `404`.
- **Zero-PII for `/sos/report/{id}`:** only `status = 'resolved' AND report_text != ''` is published; the query
  never selects `contact_info`; active alerts (which still have a contact) answer `404` and are not in the sitemap.
- **Frontend:** clean URLs open the matching section (old `#…` links still work); the pre-rendered article stays
  until the live data has loaded, so a crawler that may not call `/api/` never renders an error (soft 404).
- **`web/robots.txt`:** allows the public sections, disallows `/api/`, `/family-sos/`, `/local-ai/`, `/m/`, links
  the sitemap.
- **nginx:** only `= /sitemap.xml`, `= /arnur`, `^~ /arnur/`, `= /victories`, `^~ /victories/`, `= /sos/reports`,
  `^~ /sos/report/` are proxied to the backend (`khalen-seo-proxy.conf`: no client IP forwarded, security headers).
- **IndexNow:** public key file `web/46a79eddf8b09a84a1f13fab631e2efb.txt`; `backend/ping_indexnow.py`
  (stdlib CLI, not imported by the app) sends every sitemap URL to `api.indexnow.org`. With `--if-changed` it sends
  only when the sitemap SHA-256 differs from the last accepted one (`/var/lib/khalen-indexnow/sitemap.sha256`,
  saved only after HTTP 200 / 202). `khalen-indexnow.timer` runs it every 6 h as user `khalen`.

```bash
/opt/khalen-k/backend/venv/bin/python /opt/khalen-k/backend/ping_indexnow.py --dry-run   # show the request
systemctl list-timers khalen-indexnow.timer; journalctl -u khalen-indexnow -n 5 -o cat
```

## Installing nginx configs and systemd units

```bash
# from the repository root, with the flash drive key; nginx -t BEFORE reload
tar -cf - -C deploy/nginx sites-available/khalen-k khalen-seo-proxy.conf | ssh khalen 'T=$(mktemp -d); tar -xf - -C $T;
  install -m 644 $T/khalen-seo-proxy.conf /etc/nginx/; install -m 644 $T/sites-available/khalen-k /etc/nginx/sites-available/;
  nginx -t && systemctl reload nginx'
tar -cf - -C deploy/systemd khalen-indexnow.service khalen-indexnow.timer | ssh khalen 'T=$(mktemp -d); tar -xf - -C $T;
  install -m 644 $T/khalen-indexnow.* /etc/systemd/system/; systemctl daemon-reload; systemctl enable --now khalen-indexnow.timer'
```

## Clean server (from zero)

`deploy/scripts/setup.sh` / `tls.sh` date from the first install: they expect a flat upload in `/tmp/khalen-deploy`
and install only `app.py`. On a new server follow these steps instead (as root):

1. Packages: `apt-get install -y python3 python3-venv sqlite3 nginx ufw curl rsync`; `ufw allow 22,80,443/tcp`;
   SSH key-only login.
2. User and folders: `useradd --system --home-dir /opt/khalen-k --no-create-home --shell /usr/sbin/nologin khalen`;
   `install -d -m 755 /opt/khalen-k /opt/khalen-k/backend`; `install -d -m 700 -o khalen -g khalen /opt/khalen-k/data`.
3. Code: copy `backend/` (without `tests/`) to `/opt/khalen-k/backend/` and `web/` to `/var/www/html/`;
   `python3 -m venv /opt/khalen-k/backend/venv && /opt/khalen-k/backend/venv/bin/pip install -r /opt/khalen-k/backend/requirements.txt`.
4. Secrets: create `/opt/khalen-k/.env` (root, 600) with the variables below; put the analyzer prompts into
   `/opt/khalen-k/prompts/appk_prompts.json` (root:khalen 640, from your private copy); restore `khalen.db` + photos from
   the latest backup into `/opt/khalen-k/data/` (owner `khalen`), or start empty (the schema is created at start).
5. nginx: `nginx.conf`, `conf.d/khalen-ratelimit.conf`, `khalen-*.conf` → `/etc/nginx/`; first the
   `khalen-http-bootstrap.conf` vhost, get the certificate (`certbot certonly --webroot -w /var/www/letsencrypt
   -d khalen-k.com -d www.khalen-k.com`), then `sites-available/khalen-k` + `ln -s` into `sites-enabled/`;
   `nginx -t && systemctl reload nginx`.
6. systemd: `khalen-backend.service`, `khalen-indexnow.{service,timer}` (and `warp-bridge.service` with the VPN,
   `deploy/vpn/README.md`) → `/etc/systemd/system/`; `systemctl daemon-reload; systemctl enable --now
   khalen-backend khalen-indexnow.timer`.
7. Backups: `install -m 700 deploy/scripts/backup.sh /opt/khalen-k/backup.sh`; root crontab
   `0 3 * * * /opt/khalen-k/backup.sh >/dev/null 2>&1`.
8. Admin: `set-admin-password.sh`; check `curl -s https://khalen-k.com/api/health`, `https://khalen-k.com/sitemap.xml`.

## Secrets

`/opt/khalen-k/.env` — names only, values never leave the server: `JWT_SECRET`, `ANALYTICS_SALT`, `CONTACT_SALT`,
`GOOGLE_SUB_SALT`, `GEMINI_API_KEY`, `GEMINI_PROXY_URL`, `GEMINI_MODEL` / `_LITE_MODEL` / `_FALLBACK_MODEL`,
`GEMINI_DAILY_LIMIT`, `GEMINI_BUDGET`, `GEMINI_TIMEOUT`, `RESEND_API_KEY`, `RESEND_FROM` / `RESEND_FROM_EMAIL`,
`TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_USERNAME`, `TELEGRAM_WEBHOOK_SECRET`, `ADMIN_TELEGRAM_CHAT_ID`,
`GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI`, `FAMILY_SOS_TOKEN`, `FAMILY_RECEIVER_TOKEN`,
optional `APPK_PROMPT_FILE`, `KHALEN_DB`, `SOS_PHOTO_DIR`, `GEOIP_PATH`, `COOKIE_SECURE`, `KHALEN_ENV`, `LOCAL_NODE_FILE`, `SEO_WEB_ROOT`.
`.gitignore` keeps `.env`, databases, backups, keys, archives and build output out of git.

## Rollback of the SEO add-on

```bash
cp /etc/nginx/sites-available/khalen-k.backup_seo /etc/nginx/sites-available/khalen-k && rm -f /etc/nginx/khalen-seo-proxy.conf \
  && nginx -t && systemctl reload nginx
systemctl disable --now khalen-indexnow.timer
# code: git revert the SEO commits and deploy, or restore /opt/khalen-k/backend_backup_seo and /var/www/html_backup_seo
```
