# VPN на сервере <SERVER_IP> — AmneziaVPN «XRay» (VLESS + Reality)

Снято с продакшна 10.12.2026 (только чтение). Секреты — в `_secrets/vpn/` (в Git не попадают).

## Архитектура
```
клиент (Amnezia / v2rayN / Hiddify)
   │  VLESS + XTLS-Vision + REALITY, TCP 54321 (маскировка под TLS к ya.ru:443)
   ▼
хост :54321/tcp+udp ── docker DNAT ──► контейнер amnezia-xray (172.29.172.2 в сети amnezia-dns-net / мост amn0)
                                          xray 26.10.31, /opt/amnezia/xray/server.json
                                          ├─ outbound «direct» (freedom) — весь трафик по умолчанию
                                          └─ outbound «warp» → SOCKS5 172.29.172.1:40000 — только для доменов из routing.rules
                                                  │ host: iptables DNAT 172.29.172.1:40000 → 127.0.0.1:40000 (route_localnet=1)
                                                  ▼
                                          warp-svc (Cloudflare WARP, режим proxy, 127.0.0.1:40000)
```
| | |
|---|---|
| Протокол | VLESS, `flow: xtls-rprx-vision`, `security: reality`, `network: tcp` |
| Порт | **54321** (tcp; udp тоже проброшен, xray слушает tcp) |
| Reality | `dest: ya.ru:443`, `serverNames: [ya.ru]`, 1 shortId, x25519-ключи в `xray_private.key` / `xray_public.key` |
| Клиенты | 4 UUID в `server.json` (3 с именами в `clientsTable` + исходный UUID из `xray_uuid.key`) |
| Образ | `amnezia-xray`, собран из `Dockerfile` (alpine 3.15 + xray v26.10.31), `/opt/amnezia/amnezia-xray/Dockerfile` |
| Контейнер | `--restart always --privileged --cap-add NET_ADMIN --log-driver none`, том `amnezia-xray-data` → `/opt/amnezia/xray` |
| Логи | нет: `--log-driver none` (`docker logs` не работает), xray `loglevel: error` |
| Ещё | `/opt/amnezia/amnezia-awg2/Dockerfile` — заготовка AmneziaWG, контейнера нет |

## Соседство с nginx и сайтом
- **Конфликта нет:** nginx занимает 80/443 (khalen-k.com), VPN — отдельный порт 54321. Никакого `stream {}` /
  `ssl_preread` / SNI-маршрутизации на 443 нет. Reality сам «притворяется» ya.ru — на 443 сайта он не влияет.
- **ufw** разрешает только 22/80/443, но 54321 всё равно открыт: Docker публикует порт через свои цепочки
  (`DOCKER` в nat + `DOCKER-FORWARD`), которые срабатывают раньше правил ufw. Это поведение Docker, не ошибка.
- `start.sh` внутри контейнера ставит свои iptables (в namespace контейнера, не на хосте).
- Хостовые настройки: `net.ipv4.ip_forward = 1`, BBR + fq (`/etc/sysctl.d/99-bbr-fast.conf`).

## Мост к WARP: `warp-bridge.service` (с 10.12.2026)
Правила `DNAT 172.29.172.1:40000 → 127.0.0.1:40000`, `INPUT ACCEPT … --dport 40000` и `route_localnet=1`
раньше были добавлены вручную и терялись бы при перезагрузке. Теперь их ставит `warp-bridge.service`
(`deploy/systemd/warp-bridge.service` → `/etc/systemd/system/`, скрипт `/opt/amnezia/amnezia-xray/warp-bridge.sh`):
- запускается при загрузке после ufw, Docker и warp-svc; `PartOf=docker.service` — перезапускается вместе с Docker;
- скрипт идемпотентен (правило проверяется перед добавлением), привязки к интерфейсу `amn0` нет — пересоздание
  docker-сети правила не ломает;
- `route_localnet` дополнительно закреплён в `/etc/sysctl.d/99-warp-bridge.conf`.
Проверка: `systemctl status warp-bridge`, `docker exec amnezia-xray nc -zv -w 3 172.29.172.1 40000`.
Восстановить вручную: `systemctl restart warp-bridge`.

## Файлы здесь
| Файл | Что |
|---|---|
| `server.example.json` | структура рабочего `server.json`, ключи/UUID/shortId заменены на `<…>` |
| `Dockerfile` | копия `/opt/amnezia/amnezia-xray/Dockerfile` |
| `start.sh` | скрипт, который Amnezia кладёт в контейнер (в образе его нет — только заглушка) |
| `run-xray.sh` | пересоздать контейнер с теми же параметрами (данные в томе сохраняются) |
| `warp-bridge.sh` | хостовый мост к WARP (запускается `warp-bridge.service`) |
| `99-warp-bridge.conf` | `/etc/sysctl.d/`: `route_localnet = 1` |

В `_secrets/vpn/`: `volume/` (полная копия тома: server.json, clientsTable, ключи), `amnezia-xray-data.tar.gz`
(тот же том архивом), `clients-links.txt` (готовые `vless://` ссылки для всех 4 клиентов).

## Добавить клиента
**Проще всего — через приложение AmneziaVPN** на ПК администратора (сервер → XRay → «Поделиться» / новый пользователь):
оно само допишет UUID в `server.json` и `clientsTable` и перезапустит xray.

Вручную на сервере:
```bash
U=$(docker exec amnezia-xray xray uuid)
docker exec amnezia-xray cp /opt/amnezia/xray/server.json /opt/amnezia/xray/server.json.bak
# добавить {"flow":"xtls-rprx-vision","id":"$U"} в inbounds[0].settings.clients (jq есть на хосте? иначе — редактором):
V=/var/lib/docker/volumes/amnezia-xray-data/_data
jq --arg u "$U" '.inbounds[0].settings.clients += [{"flow":"xtls-rprx-vision","id":$u}]' $V/server.json > /tmp/s.json \
  && docker exec amnezia-xray xray run -test -c /dev/stdin < /tmp/s.json \
  && install -m 0401 /tmp/s.json $V/server.json && rm /tmp/s.json
docker restart amnezia-xray
```
Ссылка клиента: `vless://<UUID>@<SERVER_IP>:54321?encryption=none&flow=xtls-rprx-vision&security=reality&sni=ya.ru&fp=chrome&pbk=<PUBLIC_KEY>&sid=<SHORT_ID>&type=tcp#имя`
(`PUBLIC_KEY` — `xray_public.key`, `SHORT_ID` — `xray_short_id.key`). Удалить клиента — убрать его объект и перезапустить.

## Сбой: проверить и восстановить
```bash
docker ps -a --filter name=amnezia-xray                    # Up?
docker exec amnezia-xray pgrep -x xray                       # xray внутри жив?
docker exec amnezia-xray xray run -test -c /opt/amnezia/xray/server.json   # конфиг валиден?
ss -tlnp | grep 54321                                        # порт слушается (docker-proxy)?
docker restart amnezia-xray                                  # обычный перезапуск
bash /opt/amnezia/amnezia-xray/run-xray.sh                   # пересоздать контейнер (том с ключами сохранится)
bash /opt/amnezia/amnezia-xray/run-xray.sh --rebuild         # + пересобрать образ
systemctl restart warp-bridge                                # мост к WARP (обычно не нужно — поднимается сам)
```
Если том потерян: создать том и залить копию — `docker volume create amnezia-xray-data`, затем
`tar -xzf amnezia-xray-data.tar.gz -C /var/lib/docker/volumes/amnezia-xray-data/_data` и `run-xray.sh`.
