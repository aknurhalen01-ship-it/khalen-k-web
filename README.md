# Khalen K

**🇷🇺 Русский** · [🇬🇧 English](#english)

Гражданская платформа для Казахстана: ИИ-анализ ответов госорганов по АППК РК, «Лента побед» граждан,
помощь животным «SOS: Хвостатые» и авторский блог «Arnur». Принцип — **Zero-PII**: персональные данные
не собираются и не хранятся.

- Платформа: **https://khalen-k.com**
- Telegram-канал автора: **https://t.me/khalen_k**
- 📄 **[Технический паспорт](docs/TECHNICAL_PASSPORT.md)** — архитектура Zero-PII, потоки данных, криптография,
  удаление метаданных, соответствие законам РК № 94-V, № 230-VIII, № 42-VI и публичная аттестация кода

## Модули

| Модуль | Что делает |
|---|---|
| **K-Ai APPK** — ИИ-анализатор отписок | Разбирает ответ госоргана по АППК РК: матрица требований (ответил по существу / отписка / проигнорировал), проверки сроков, компетенции, заслушивания; готовит проект жалобы в **eOtinish** или административного иска в **СМАС**. Веб-версия на сайте и автономное Android-приложение. |
| **Лента побед** | Обезличенные истории «Было → Стало»: как граждане добились ответа по существу. |
| **SOS: Хвостатые** | Сигналы о животных в беде по регионам и архив фото-отчётов спасения «До → После». Контакт автора сигнала виден только во время активного сигнала и безвозвратно удаляется при закрытии. |
| **Arnur** | Манифесты, инструкции по АППК РК и монологи автора. |

## Архитектура Zero-PII

- **PDF читается локально в браузере** (pdf.js, `FileReader`) — файл не загружается на сервер.
- **Двойное обезличивание:** ИИН, ФИО, телефоны, адреса, номера обращений заменяются метками сначала
  в браузере (`web/app.js`), затем повторно на сервере (`backend/pii.py`) — до любого обращения к ИИ.
- **Нет логов IP-адресов:** `access_log off` в nginx, uvicorn без access-лога, прокси не передаёт IP клиента.
- **Контакты не хранятся:** контакт в SOS-сигнале удаляется при закрытии; публичные страницы и `sitemap.xml`
  отдают только закрытые отчёты, без `contact_info`.
- Строгий CSP (`script-src 'self'`, без inline-скриптов), rate-limiting в nginx, админ-API только для администратора.
- **Маркировка ИИ** (ст. 21 Закона РК № 230-VIII) вшита в интерфейс и в экспорт на ҚАЗ / РУС / ENG и не может
  быть удалена ответом модели.
- **Проверяемый бэкенд:** `GET https://khalen-k.com/api/status` отдаёт коммит и SHA-256 работающих `app.py`,
  `seo.py`, `app.js`, `index.html` — сверка с этим репозиторием одной командой
  ([паспорт, раздел 7](docs/TECHNICAL_PASSPORT.md#7-публичная-криптографическая-аттестация-verifiable-backend)).

## Android-приложение K-Ai APPK (Zero-Server)

Бесплатное приложение без регистрации и без серверов Khalen K: PDF читается и обезличивается на телефоне,
в Google Gemini API напрямую уходит только обезличенный текст, архив разборов хранится только на устройстве.
Разрешения — только сеть и установка обновления; нет доступа к контактам, геолокации, камере, нет трекеров.

- Актуальная версия: **v1.0.9** (versionCode 10). Административные иски в СМАС временно на доработке: в приложении
  и на сайте они включаются одним переключателем в админ-панели ME (поле `smasDisabled` в
  `/kai/appk/version.json`), без перевыпуска APK. Жалоба в eOtinish и первичное обращение работают.
- Исходный код: [`android-app/`](android-app/) (тексты промпта заменены заглушками — закрытая часть Open Core)
- Скачать APK: **https://khalen-k.com/kai/appk/** · [GitHub Releases](../../releases/latest)

## Модель развития (Open Core и собственная LLM)

- **Открыто для аудита** (этот репозиторий, лицензия Elastic License 2.0): веб-платформа, ядро Zero-PII
  (обезличивание в браузере и на сервере), SEO-модуль, конфигурация сервера. Любой может проверить,
  что персональные данные не собираются.
- **Бесплатно:** автономное Android-приложение K-Ai APPK (без регистрации и без серверов Khalen K)
  и базовые функции сайта.
- **Закрытые компоненты** (не входят в репозиторий): собственная языковая модель Khalen K (веса, данные,
  обучение), её узлы инференса, системные промпты анализатора и будущие коммерческие тарифы веб-платформы.
  Сервер обращается к узлу только через `backend/local_node.py`; адрес и токен узла хранятся на сервере.

Лицензия ELv2 разрешает читать, изучать, изменять и использовать код, но **запрещает** предоставлять его
третьим лицам как облачный сервис (SaaS) и обходить механизмы лицензирования и тарифных ограничений.
Это лицензия с открытым исходным кодом для аудита (source-available), а не OSI open source.

## Структура

`backend/` — FastAPI (`app.py`, `pii.py`, `gemini.py`, `seo.py`, `local_node.py`, `ping_indexnow.py`), тесты в
`backend/tests/` · `web/` — SPA · `android-app/` — Android K-Ai APPK (Kotlin) · `docs/` — техпаспорт · `deploy/` — nginx, systemd, скрипты деплоя, VPN; подробности — [deploy/README.md](deploy/README.md).

```bash
python -m pytest -q backend/tests/pytest_suite.py      # 20 наборов самопроверок
```

---

<a id="english"></a>

# Khalen K (English)

A civic platform for Kazakhstan: AI analysis of state bodies' answers under the Administrative Procedural Code
(APPK RK), a citizens' «victories» feed, the «SOS: Tails» animal help service and the author's blog «Arnur».
Built on **Zero-PII**: no personal data is collected or stored.

- Platform: **https://khalen-k.com**
- Author's Telegram channel: **https://t.me/khalen_k**
- 📄 **[Technical Passport](docs/TECHNICAL_PASSPORT.md)** (in Russian) — Zero-PII architecture, data flows,
  cryptography, metadata removal, compliance with RK laws No. 94-V, 230-VIII, 42-VI and public code attestation

## Modules

| Module | What it does |
|---|---|
| **K-Ai APPK** — AI analyzer of formal replies | Checks a state body's answer against the APPK RK: requirement matrix (answered / formal reply / ignored), deadlines, competence, hearing; drafts a complaint via **eOtinish** or an administrative claim to the **SMAS** court. Web version and a standalone Android app. |
| **Victories feed** | Anonymised «before → after» stories of citizens who got a real answer. |
| **SOS: Tails** | Regional alerts about animals in trouble and an archive of rescue photo reports. The reporter's contact is visible only while the alert is active and is irreversibly deleted when it closes. |
| **Arnur** | Manifestos, APPK guides and the author's monologues. |

## Zero-PII architecture

- **PDFs are read locally in the browser** (pdf.js, `FileReader`) — the file is never uploaded.
- **Double anonymisation:** IINs, names, phones, addresses and case numbers are replaced with labels first in the
  browser (`web/app.js`), then again on the server (`backend/pii.py`) — before any AI call.
- **No IP logs:** nginx `access_log off`, uvicorn without an access log, the proxy does not forward client IPs.
- **No stored contacts:** an SOS reporter's contact is deleted on closing; public pages and `sitemap.xml` show
  closed reports only, never `contact_info`.
- Strict CSP (`script-src 'self'`, no inline scripts), nginx rate limiting, admin API for the administrator only.
- **AI labelling** (Art. 21 of RK Law No. 230-VIII) is hardcoded into the UI and every export in KZ / RU / EN and
  cannot be removed by the model's answer.
- **Verifiable backend:** `GET https://khalen-k.com/api/status` returns the commit and the SHA-256 of the live
  `app.py`, `seo.py`, `app.js`, `index.html` — one command compares them with this repository (Passport, section 7).

## Android app K-Ai APPK (Zero-Server)

A free app with no account and no Khalen K servers: PDFs are read and anonymised on the phone, only anonymised
text goes directly to the Google Gemini API, and the analysis archive stays on the device. Permissions: network
and update installation only — no contacts, location, camera or trackers.

- Current version: **v1.0.9** (versionCode 10). Administrative claims to the SIAC (SMAS) are temporarily under
  revision: on the site and in the app they are switched by one toggle in the admin panel ME (`smasDisabled` in
  `/kai/appk/version.json`), with no new APK. The eOtinish complaint and the first application keep working.
- Source code: [`android-app/`](android-app/) (prompt texts replaced by placeholders — the closed part of Open Core)
- Download the APK: **https://khalen-k.com/kai/appk/** · [GitHub Releases](../../releases/latest)

## Development model (Open Core and our own LLM)

- **Open for audit** (this repository, Elastic License 2.0): the web platform, the Zero-PII core (browser and
  server anonymisation), the SEO module, the server configuration — anyone can verify that no personal data is kept.
- **Free:** the standalone K-Ai APPK Android app (no account, no Khalen K servers) and the basic site features.
- **Closed components** (not in this repository): the Khalen K language model (weights, data, training), its
  inference nodes, the analyzer's system prompts and future commercial plans of the web platform. The server
  reaches the node only through `backend/local_node.py`; the node address and token stay on the server.

ELv2 lets you read, study, modify and use the code, but **forbids** offering it to third parties as a hosted /
managed service (SaaS) and circumventing license keys or plan limits. It is source-available, not OSI open source.

## License

[Elastic License 2.0](LICENSE) — Copyright (c) 2026 Khalen K. Third-party components keep their own licenses
([NOTICE](NOTICE)): pdf.js — Apache License 2.0.
