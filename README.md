# Khalen K

**🇷🇺 Русский** · [🇬🇧 English](#english)

Гражданская платформа для Казахстана: ИИ-анализ ответов госорганов по АППК РК, «Лента побед» граждан,
помощь животным «SOS: Хвостатые» и авторский блог «Arnur». Принцип — **Zero-PII**: персональные данные
не собираются и не хранятся.

- Платформа: **https://khalen-k.com**
- Telegram-канал автора: **https://t.me/khalen_k**
- 📄 **[Технический паспорт](docs/TECHNICAL_PASSPORT.md)** — архитектура Zero-PII, потоки данных, криптография,
  удаление метаданных, соответствие законам РК № 94-V, № 230-VIII, № 42-VI и публичная аттестация кода

## ✅ Проверьте сами: на khalen-k.com работает код из этого репозитория

`GET https://khalen-k.com/api/status` в реальном времени отдаёт коммит и SHA-256 работающих на сервере `app.py`,
`seo.py`, `app.js`, `index.html`. Команда ниже скачивает те же файлы этого коммита из GitHub и сравнивает хэши
примерно за 10 секунд. Нужен только Windows PowerShell, без регистрации:

```powershell
$s=(Invoke-RestMethod https://khalen-k.com/api/status).attestation; $c=$s.commit -replace '-dirty$',''; $h=[Security.Cryptography.SHA256]::Create(); foreach($f in 'backend/app.py','backend/seo.py','web/app.js','web/index.html'){ $n=Split-Path $f -Leaf; $b=(New-Object Net.WebClient).DownloadData("https://raw.githubusercontent.com/aknurhalen01-ship-it/khalen-k-web/$c/$f") | Where-Object { $_ -ne 13 }; $g=-join ($h.ComputeHash([byte[]]$b) | ForEach-Object { $_.ToString('x2') }); if($g -eq $s.sha256.$n){"OK       $n"}else{"MISMATCH $n"} }
```

Четыре строки `OK` = продакшн исполняет ровно опубликованный код. Вариант для Linux / macOS и подробности —
[паспорт, раздел 7](docs/TECHNICAL_PASSPORT.md#7-публичная-криптографическая-аттестация-verifiable-backend).

## Модули

Состояние на 10.12.2026. Статусы «на доработке» задаются переключателями администратора и проверяются сервером
(403), а не только интерфейсом. Все флаги видны публично в `GET /api/status`
([паспорт, раздел 1.1](docs/TECHNICAL_PASSPORT.md#11-управляемые-модули-переключатели-состояния)).

| Модуль | Что делает | Статус |
|---|---|---|
| **K-Ai APPK** — ИИ-анализатор отписок | Разбирает ответ госоргана по АППК РК: матрица требований (ответил по существу / отписка / проигнорировал), проверки сроков, компетенции, заслушивания; готовит проект жалобы в **eOtinish**, первичного обращения или административного иска в **СМАС**. | ✅ веб-версия работает; иски в СМАС на доработке (`smas_disabled`) |
| **Лента побед** | Обезличенные истории «Было → Стало»: как граждане добились ответа по существу. | ✅ лента открыта; приём новых историй на доработке (`victories_submit_disabled`) |
| **SOS: Хвостатые** | Сигналы о животных в беде по регионам и архив фото-отчётов спасения «До → После». Контакт автора сигнала виден только во время активного сигнала и безвозвратно удаляется при закрытии. | 🛠 на доработке (`sos_disabled`): новые сигналы и подписки не принимаются; отписка по e-mail и `/stop` в Telegram работают всегда |
| **Arnur** | Манифесты, инструкции по АППК РК и монологи автора. | ✅ работает |
| **Поддержать проект** (`#support`) | Добровольная безвозмездная поддержка инициативы (Закон РК № 42-VI, не является оплатой услуг и не даёт преимуществ): обычная внешняя ссылка на **https://www.donationalerts.com/r/khalenk**. Средства идут на сервер и резервное хранилище, квоты Gemini, почтовый шлюз и домен, собственный вычислительный узел для локального ИИ. | ✅ работает |

Режим технического обслуживания — флаг `sleep_mode` (сейчас выключен).

## Архитектура Zero-PII

- **PDF читается локально в браузере** (pdf.js, `FileReader`) — файл не загружается на сервер.
- **Двойное обезличивание:** ИИН, ФИО, телефоны, адреса, номера обращений заменяются метками сначала
  в браузере (`web/app.js`), затем повторно на сервере (`backend/pii.py`) — до любого обращения к ИИ.
  Серверная очистка работает на всех маршрутах ИИ: и для облачного Google Gemini API, и для гибридного
  локального GPU-узла (`/api/local-node/ask`: вопрос, история диалога, поля `case_state`).
- **ИИ без подмены ответов:** один проход Gemini со строгой JSON-схемой. Каскад моделей
  `gemini-3.5-flash-lite` → `gemini-3.5-flash` → `gemini-3.6-flash`, попытка до 55 с, общий бюджет 120 с.
  При `503` — один повтор через 1,5 с, при `429` — сразу следующая модель. Если не ответила ни одна модель,
  пользователь получает честное «временно недоступен», а не шаблонный текст. Ссылки на нормы проверяются по
  эталонному банку ИПС «Әділет» (`adilet.zan.kz`).
- **Нет логов IP-адресов:** `access_log off` в nginx, uvicorn без access-лога, прокси не передаёт IP клиента.
- **Контакты не хранятся:** контакт в SOS-сигнале удаляется при закрытии; публичные страницы и `sitemap.xml`
  отдают только закрытые отчёты, без `contact_info`.
- Строгий CSP (`script-src 'self'`, без inline-скриптов), rate-limiting в nginx, админ-API только для администратора.
- **Восстановление пароля без хранения контактов:** по e-mail или Telegram, подтверждённому при регистрации, — сервер
  сверяет только `HMAC-SHA256` контакта и присылает одноразовую ссылку (15 минут; повторно — не раньше чем через
  15 минут после отправки, сайт показывает таймер; если аккаунт с таким e-mail не найден — сразу сообщение, без письма и без ожидания). Ссылка открывает форму нового пароля сразу; токен в ссылке стоит после `#`, на
  сервер и в Referer не уходит, в БД — только его HMAC. До смены пароля аккаунт не меняется; после неё все прежние
  сеансы завершаются. Администратор и аккаунты Google так не восстанавливаются.
- **Блокировка аккаунтов без удаления данных:** администратор в окне «Управление аккаунтами» (серверная пагинация,
  поиск, фильтр) блокирует аккаунт с причиной — она очищается от ИИН, телефонов, e-mail и ФИО; все сеансы завершаются
  сразу, вход и восстановление пароля закрыты (при попытке сброса — уведомление с причиной на e-mail или в Telegram), журнал `admin_actions` без IP. Учётная запись администратора защищена.
- **Вход по логину или подтверждённому e-mail:** одно поле «Логин или E-mail»; адрес нормализуется и сверяется только по HMAC-SHA256 с `verified_hash`, не сохраняется и не пишется в журналы; ошибка пароля — обычный ответ без раскрытия аккаунта или блокировки; администратор входит только по логину.
- **ИИ-антиспам «SOS: Хвостатые» и «Ленты побед»:** перед публикацией локальные эвристики (бессмыслица, ссылки и реклама, повтор своего текста) и быстрая проверка Gemini обезличенного текста (общий пул ключей, WARP и очередь анализатора). «Лента» — 12 с, иначе премодерация; SOS сохраняется сразу (202), проверка до 5 минут в фоне, страница показывает статус и очередь. Спам (уверенность ≥ 0,85) — отклонение и тревога в «ME» без IP и контактов; пересмотр человеком — t.me/khalen_kk.
- **Поддержка без слежки:** в разделе «Поддержать» нет виджетов, скриптов, `iframe` и трекеров DonationAlerts —
  только внешняя ссылка с `target="_blank" rel="noopener noreferrer"`. До осознанного клика сторонний сервис не
  получает ни IP-адрес посетителя, ни адрес страницы.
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
- Страница приложения: **https://khalen-k.com/kai/appk/**. 🧪 Статус: финальное тестирование перед релизом,
  скачивание APK с сайта временно закрыто («В разработке · Скоро»). Пока разбор отписок доступен в веб-версии
  на khalen-k.com. Так же сейчас устроен K-Chat (`/kchat/`).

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
python -m pytest -q backend/tests/pytest_suite.py      # 23 теста: 18 наборов самопроверок + 5 сквозных проверок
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

## ✅ Check it yourself: khalen-k.com runs the code from this repository

`GET https://khalen-k.com/api/status` returns, in real time, the commit and the SHA-256 of the live `app.py`,
`seo.py`, `app.js` and `index.html`. The command below downloads the same files of that commit from GitHub and
compares the hashes in about 10 seconds (Windows PowerShell, no account needed):

```powershell
$s=(Invoke-RestMethod https://khalen-k.com/api/status).attestation; $c=$s.commit -replace '-dirty$',''; $h=[Security.Cryptography.SHA256]::Create(); foreach($f in 'backend/app.py','backend/seo.py','web/app.js','web/index.html'){ $n=Split-Path $f -Leaf; $b=(New-Object Net.WebClient).DownloadData("https://raw.githubusercontent.com/aknurhalen01-ship-it/khalen-k-web/$c/$f") | Where-Object { $_ -ne 13 }; $g=-join ($h.ComputeHash([byte[]]$b) | ForEach-Object { $_.ToString('x2') }); if($g -eq $s.sha256.$n){"OK       $n"}else{"MISMATCH $n"} }
```

Four `OK` lines = production runs exactly the published code. A Linux / macOS variant is in Passport section 7.

## Modules

Status as of 10.12.2026. «Under revision» states are admin switches enforced by the server (403), not just by
the UI; every flag is public in `GET /api/status` (Passport, section 1.1).

| Module | What it does | Status |
|---|---|---|
| **K-Ai APPK** — AI analyzer of formal replies | Checks a state body's answer against the APPK RK: requirement matrix (answered / formal reply / ignored), deadlines, competence, hearing; drafts a complaint via **eOtinish**, a first application or an administrative claim to the **SMAS** court. | ✅ web version live; SMAS claims under revision (`smas_disabled`) |
| **Victories feed** | Anonymised «before → after» stories of citizens who got a real answer. | ✅ feed open; new submissions under revision (`victories_submit_disabled`) |
| **SOS: Tails** | Regional alerts about animals in trouble and an archive of rescue photo reports. The reporter's contact is visible only while the alert is active and is irreversibly deleted when it closes. | 🛠 under revision (`sos_disabled`): no new alerts or subscriptions; e-mail unsubscribe and Telegram `/stop` always work |
| **Arnur** | Manifestos, APPK guides and the author's monologues. | ✅ live |
| **Support the project** (`#support`) | Voluntary, gratuitous support of the initiative (RK Law No. 42-VI; not a payment for services, gives no advantage): a plain external link to **https://www.donationalerts.com/r/khalenk**. It funds the server and backup storage, Gemini quotas, the e-mail gateway and domain, and our own compute node for local AI. | ✅ live |

Maintenance mode is the `sleep_mode` flag (currently off).

## Zero-PII architecture

- **PDFs are read locally in the browser** (pdf.js, `FileReader`) — the file is never uploaded.
- **Double anonymisation:** IINs, names, phones, addresses and case numbers are replaced with labels first in the
  browser (`web/app.js`), then again on the server (`backend/pii.py`) — before any AI call. The server scrub runs
  on every AI route: the cloud Google Gemini API and the hybrid local GPU node (`/api/local-node/ask`: question,
  dialogue history, `case_state` fields).
- **No substitute answers:** one Gemini pass with a strict JSON schema. Model cascade `gemini-3.5-flash-lite` →
  `gemini-3.5-flash` → `gemini-3.6-flash`, up to 55 s per attempt, a 120 s budget in total. On `503` one retry
  after 1.5 s, on `429` the next model at once. If no model answers, the user gets an honest «temporarily
  unavailable» instead of template text. Legal references are validated against the Adilet database
  (`adilet.zan.kz`).
- **No IP logs:** nginx `access_log off`, uvicorn without an access log, the proxy does not forward client IPs.
- **No stored contacts:** an SOS reporter's contact is deleted on closing; public pages and `sitemap.xml` show
  closed reports only, never `contact_info`.
- Strict CSP (`script-src 'self'`, no inline scripts), nginx rate limiting, admin API for the administrator only.
- **Password recovery without storing contacts:** by the e-mail or Telegram confirmed at sign-up — the server compares
  only the `HMAC-SHA256` of the contact and sends a one-time link (15 minutes; a new one no sooner than 15 minutes
  after a sending, the site shows a countdown; if no account has the e-mail — an immediate message, no e-mail, no wait). The link opens the new-password form at once; its token sits after `#`, never
  reaches the server or a Referer, the DB keeps only its HMAC. Until the password change the account is not changed;
  after it every earlier session ends. The administrator and Google accounts cannot be recovered this way.
- **Blocking accounts without deleting data:** in the «Manage accounts» window (server-side pages, search, filter) the
  administrator blocks an account with a reason — cleared of IINs, phone numbers, e-mails and names; every session ends
  at once, sign-in and password recovery are closed (a recovery attempt gets a notice with the reason by e-mail or Telegram), an `admin_actions` log without IPs. The administrator account is
  protected.
- **Sign-in by username or the confirmed e-mail:** one «Username or E-mail» field; the address is normalised and matched only by HMAC-SHA256 against `verified_hash`, never stored or logged; a wrong password gets the usual answer revealing neither the account nor a block; the administrator signs in by username only.
- **AI anti-spam for «SOS: Paws» and the «Victory feed»:** before publication, local heuristics (gibberish, links and ads, the author's own repeated text) and a quick Gemini check of the anonymised text (the analyzer's key pool, WARP and queue). The feed: 12 s, else premoderation; SOS is saved at once (202), the check runs up to 5 minutes in the background, the page shows the status and the queue. Spam (confidence ≥ 0.85) is rejected with an alert in «ME» without IP or contacts; human review via t.me/khalen_kk.
- **Support without tracking:** the «Support» section has no DonationAlerts widgets, scripts, `iframe`s or trackers —
  only an external link with `target="_blank" rel="noopener noreferrer"`. Until a deliberate click the third-party
  service receives neither the visitor's IP address nor the page address.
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
- App page: **https://khalen-k.com/kai/appk/**. 🧪 Status: final testing before release, APK downloads from the
  site are temporarily closed («In development · Coming soon»). For now, use the web version at khalen-k.com.
  K-Chat (`/kchat/`) is in the same state.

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
