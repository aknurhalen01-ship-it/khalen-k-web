# FamilySOS Desktop — где лежит сборка

Исходники: `desktop-sos/` (familysos.py, build.bat). Контракт API: `desktop-sos/API.md`.

## Текущая сборка (10.12.2026, v57: история «По месяцам / По неделям»)
| | |
|---|---|
| Файл | `FamilySOS.exe`, 21 300 856 байт, PyInstaller one-file, Python 3.12 |
| SHA256 | `f11b43f3d494ae90cda29977776a00ee5d3c6d0a8efc1aa79f8beaebaa997c68` |
| Скачать | https://khalen-k.com/family-sos/FamilySOS.exe (+ `FamilySOS.exe.sha256`) |
| На сервере (раздача) | `/var/www/html/family-sos/` (www-data:www-data, 644) — отдаётся общим `location /` nginx, отдельного правила нет |
| На сервере (копия) | `/opt/khalen-k/desktop-sos-bin/` (root:root) |

## Важно
- **Токена в .exe нет.** `config.json` (с `receiver_token`) кладётся рядом с .exe только на ПК получателя.
  Локально: `desktop-sos/config.json` (в .gitignore); источник токена — `_secrets/.env` → `FAMILY_RECEIVER_TOKEN`.
  На сервер config.json не загружается (`/family-sos/config.json` → 404, проверено).
- **Ночной бэкап `/opt/khalen-k/backup.sh` эту папку НЕ сохраняет** — он копирует только БД и SOS-фото.
  Сборка восстанавливается из исходников: `desktop-sos\build.bat`.
- Ссылка публичная: страница о ней не знает, но файл скачает любой, у кого есть URL. Без токена программа бесполезна
  (все запросы → 403), а пути API и так видны в коде сайта.

## Обновить сборку
```powershell
C:\khalen-k-web\desktop-sos\build.bat
```
```powershell
scp C:\khalen-k-web\desktop-sos\dist\FamilySOS.exe C:\khalen-k-web\desktop-sos\dist\FamilySOS.exe.sha256 root@<SERVER_IP>:/var/www/html/family-sos/
```
```powershell
ssh root@<SERVER_IP> "cd /var/www/html/family-sos && sha256sum -c FamilySOS.exe.sha256 && chown www-data:www-data * && cp -p FamilySOS.exe FamilySOS.exe.sha256 /opt/khalen-k/desktop-sos-bin/"
```
(SHA256-файл пересоздать перед загрузкой: `Get-FileHash dist\FamilySOS.exe -Algorithm SHA256`.)
