for d in /tmp/tmp*; do [ -f "$d/t.db" ] && rm -rf "$d"; done
echo "tmp left: $(ls -d /tmp/tmp* /tmp/khalen-* 2>/dev/null | wc -l)"
ls /opt/khalen-k/backups | tail -3
cd /opt/khalen-k/backend && sha256sum app.py gemini.py messages.py pii.py | cut -c1-16,65-
cd /var/www/html && sha256sum app.js i18n.js app.css index.html sw.js | cut -c1-16,65-