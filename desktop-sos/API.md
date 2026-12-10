# «Семейный SOS» — серверный API (восстановлено из backend/app.py, строки ~1746–1930)

Исходники и сборки десктоп-приёмника (Windows tray app) на сервере НЕ найдены — только API ниже.
Основа: `https://khalen-k.com`. Ключи — в `_secrets/.env` (`FAMILY_SOS_TOKEN`, `FAMILY_RECEIVER_TOKEN`, ≥ 32 символов;
пустой/короткий ключ = канал закрыт, все запросы 403). Аккаунтов, cookie и UI на сайте нет.

## Отправитель (телефон мамы) — заголовок `X-Family-Token`
| Метод | Путь | Тело / ответ |
|---|---|---|
| POST | `/api/family-sos` | `{"note": "..."}` (≤300, пусто → «🆘 ПОЗВАТЬ НА ПОМОЩЬ») → 201 `{id, note, is_read, created_at, reply}`; лимит 10 сигналов / 10 мин → 429 `family_rate_limited` |
| GET | `/api/family-sos/status/{id}` | `{id, is_read, reply}` — опрос «прочитано ли» |

## Приёмник (телефон Арнура и Windows-приложение) — заголовок `X-Receiver-Token`
| Метод | Путь | Тело / ответ |
|---|---|---|
| GET | `/api/family-sos/list` | `{"alerts": [последние 20], "unread": N}` |
| POST | `/api/family-sos/ack/{id}` | `{"reply": "..."}` (необязательно, ≤200, пусто → «Принято!») → `{id, is_read: true, reply}` |
| GET | `/api/family-sos/events` | SSE-поток (см. ниже) |
| GET | `/api/family-sos/history?group=month\|week&tz=300` | вся история, новые сверху, сгруппированная (см. ниже) |

### `/api/family-sos/history` (с v57, 10.12.2026)
- `group=month` (по умолчанию) → `{"group","tz","total","unread","truncated","months":[{"key":"2026-12","label":"Декабрь 2026",
  "count","unread","weeks":[{"key":"2026-W50","year","week","start":"2026-12-07","end":"2026-12-13","count","unread",
  "alerts":[{id, note, is_read, created_at, reply, local_time}]}]}]}`
- `group=week` → то же без уровня месяцев: `"weeks":[…]`.
- `tz` — смещение приёмника от UTC в минутах (−720…840, по умолчанию 300 = UTC+5). Границы месяцев и ISO-недель (пн–вс)
  считаются в этом локальном времени; `local_time` — время сигнала в этом поясе.
- Неделя на стыке месяцев попадает в оба месяца, в каждом — только свои сигналы.
- Не более 10 000 последних сигналов (`truncated: true`, если их больше). Только чтение.

### SSE `/api/family-sos/events`
- `retry: 3000` в начале; `event: sos` + `id: <n>` + data `{id, note, is_read, created_at, reply}` — новый сигнал (~1 с).
- `event: ack` (без id) + data `{id, reply}` — сигнал подтвердил ЛЮБОЙ приёмник → другой должен выключить тревогу.
- `: ping` каждые 15 с; поток закрывается сервером через 25 мин — клиент переподключается с `Last-Event-ID`
  (пропущенные за офлайн сигналы доставляются один раз).
- nginx: отдельный `location = /api/family-sos/events` без буферизации (deploy/nginx/khalen-app.conf).

## Хранение
Таблица `family_sos_alerts (id, note, is_read, reply, created_at)`; записи хранятся постоянно
(автоудаление через 30 дней убрано в v57, 10.12.2026). `/list` по-прежнему отдаёт последние 20.
Дубль каждого сигнала уходит в Telegram админу (`ADMIN_TELEGRAM_CHAT_ID`).

## Минимальный клиент для Windows (что нужно повторить)
1. Держать SSE-соединение с `X-Receiver-Token`, переподключаться с `Last-Event-ID`.
2. На `sos` — громкая тревога + окно/уведомление; кнопка «Принято» (+ короткий ответ) → `POST /ack/{id}`.
3. На `ack` — выключить тревогу. При старте — `GET /list` для непрочитанных.
