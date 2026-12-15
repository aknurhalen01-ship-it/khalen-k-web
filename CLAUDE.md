# CLAUDE.md — khalen-k.com / Khalen AI

Проект переходит на **V2.0 «От угля к электромотору»**: облачный Gemini API заменяется автономным локальным
движком на CPU. Этот файл — обязательные правила для любой правки. Сверено с сервером 15.12.2026.

## 1. Сервер и бюджет ресурсов (жёсткие ограничения)

| Ресурс | Значение | Правило |
|---|---|---|
| VPS | 1 vCPU, ~890 МиБ RAM, 14 ГБ NVMe, Ubuntu 26.04 | доступ: `ssh khalen` (root) |
| Процесс Python (`khalen-backend`) | **`MemoryMax=750M`** | drop-in `/etc/systemd/system/khalen-backend.service.d/10-memory.conf` + `deploy/systemd/khalen-backend.service` |
| Swap | `/swapfile` 2 ГБ (fstab) + zram ~445 МиБ | `vm.swappiness=10` в `/etc/sysctl.d/60-khalen-swappiness.conf`; swap — страховка от OOM, не рабочая память |
| Соседи по RAM | `warp-svc` ≈ 250 МБ RSS, nginx, docker (amnezia-xray) | бюджет 750 МБ — потолок, рабочая цель < 400 МБ RSS |
| Python | 3.14 (venv `/opt/khalen-k/backend/venv`) | проверять наличие wheel под 3.14 до добавления пакета |

### ЗАПРЕЩЕНО устанавливать

`torch`, `tensorflow`, `keras`, `jax`, `transformers`, `sentence-transformers`, `accelerate`, `spacy`,
`scikit-learn`/`scipy`/`pandas` (без согласования), `langchain*`, `llama-cpp*`, любые GPU/CUDA-пакеты и
вообще любую зависимость, которая выбивает процесс за 750 МБ RAM или тянет за собой перечисленное.
Перед `pip install` — проверить дерево зависимостей и замерить RSS (`ps -o rss`), результат записать в PR.

### Разрешённый стек V2.0

* Уже в проекте: FastAPI + uvicorn (1 worker), `httpx`, `asyncio`, SQLite (stdlib `sqlite3`, FTS5 + `bm25()`).
  Новый HTTP-клиент (`aiohttp`) не добавлять без причины — `httpx` уже есть; два клиента = лишняя память.
* Разрешено добавить: `onnxruntime` (CPU) + квантованный INT8 `rubert-tiny2` (+ `tokenizers`), `pymorphy3`
  (+ словари ru), квантованный `Slovnet`/`navec`, `selectolax` (Lexbor), `zstandard`.
* Паттерны: Single-Flight через `asyncio.Future` (один расчёт эмбеддинга/поиска на одинаковый ключ),
  `PRAGMA mmap_size` для read-only баз, ленивый импорт ONNX-сессии и её единственный экземпляр на процесс,
  `intra_op_num_threads=1`, тяжёлый CPU-код — через `run_in_threadpool`, чтобы не блокировать event loop.

## 2. Карта проекта

```
backend/                       FastAPI-приложение (на сервере: /opt/khalen-k/backend)
  app.py            (4.2k)     все API: аккаунты, consent, K-Ai APPK (/api/lawyer/*), «SOS: Хвостатые» (/api/sos*),
                               «Лента побед» (/api/victories*), Family SOS, админка, подключение роутеров
  gemini.py         (0.7k)     ЕДИНСТВЕННЫЙ клиент Gemini: пул ключей, очередь, модельная цепочка, WARP-прокси,
                               analyze() для АППК, moderate() для антиспама (реэкспортирует legal_output)
  legal_output.py              общий слой вывода для ЛЮБОГО движка: finalize(), adilet_url(), _criminal/_foreign,
                               mark_draft(), SERVICE_LINE / AI_NOTICE (ст. 21 № 230-VIII), render_text()
  engine/                      V2.0 локальный движок (без сети):
    wordpiece.py               WordPiece rubert-tiny2 на чистом Python (сверен с официальным tokenizers 383/383)
    text.py                    единый текстовый конвейер: legacy-стеммер (= колонка stems в codes_rk.db, НЕ менять
                               без переиндексации), STOP_CHAT / STOP_APPK, lemmas() (pymorphy3 RU + kz_stem), scrub
    embedder.py                ONNX Runtime INT8, 1 поток, ленивый синглтон, CLS-пулинг + L2, LRU, Single-Flight;
                               инференс по одному тексту (динамическая INT8 зависит от батча)
    search.py                  гибрид: FTS5 top-60 -> реранк (косинус + bm25-ранг + пересечение лемм)
    appk_local.py              локальный анализатор АППК (контракт gemini.analyze), AI_ENGINE=local в .env
    web_search.py              веб-каскад без API: DDG HTML -> Startpage (-> Google только opt-in, WEB_ENGINES); антибот/429/202 ->
                               следующий движок, капчи не обходим; Single-Flight; кэш data/search_cache.db (WAL + zstd, TTL 6 ч / 7 дн);
                               httpx.stream ≤ 200 КБ, SSRF-защита; selectolax-профили adilet/tengrinews/zakon/informburo; PRF
    synthesizer.py             экстрактивный синтез (BM25 + косинус + LexRank) и «Референт-соавтор»: howto/news/reference,
                               эссе «Введение -> Тезис -> Антитезис -> Синтез -> Вывод», манифест «Arnur»; маркировка ст. 21 первой
    memory_graph.py            Multi-Agent Split, модальности unrecorded/documented/aggravated (аксиома письменной фиксации),
                               граф эпизода st["g"] (≤ 60 узлов, без свободного текста), классификатор мета/эмоций
    agent.py                   роутер интентов legal | web | essay для /api/pilot/step (юр. сигналы всегда -> старый движок)
    build_model.py             сборка INT8 ONNX из официальных safetensors (только на ПК разработчика, не на сервере)
    measure_rss.py             замер RSS с прогретым движком
  models/rubert-tiny2-int8/    model.onnx + vocab.txt (в .gitignore, ~29 МБ), NOTICE (ревизия, лицензия MIT, SHA-256)
  moderation.py                локальные эвристики антиспама (hard/soft сигналы), без сети
  pii.py                       scrub_pii() — обезличивание текста (Zero-PII), вызывается до любого ИИ
  pilot_engine.py   (2.1k)     /pilot-agent «Законодательный SOS»: БЕЗ LLM, FTS5/bm25 по codes_rk.db, эмпатия,
                               слоты/факты (extract_facts), шаблоны
  pilot_appk.py                пошаговая проверка АППК без LLM: BM25 + TF-IDF, сроки (рабочие дни), детекторы
                               нарушений, черновик жалобы/иска
  pilot_router.py              /api/pilot/* (step, clear), статика pilot_static/
  crypto_state.py              шифрование состояния диалога pilot (хранится у клиента)
  local_node.py                прокси к домашнему GPU-узлу (/api/local-node/*, скрытая /local-ai)
  sync_codes.py                сборка data/codes_rk.db с adilet.zan.kz (таймер khalen-codes-sync, сб 23:00)
  build_lexicon.py             эмоц. лексикон → data/emotion_lexicon.json
  messages.py, mailer.py, telegram_bot.py, tg_setup.py, photos.py, regions.py, seo.py, ping_indexnow.py
  appk_articles.json           справочник статей АППК для pilot_appk
  tests/                       pytest (pytest_suite.py, test_*.py)
web/                           статика (SPA app.js/ui.js/i18n.js, kai/appk, kchat, local-ai, pilot-static, sw.js)
android-app/                   K-Ai APPK для Android (Kotlin) — свой GeminiClient.kt, вне серверного бюджета
desktop-sos/                   десктопный клиент Family SOS
deploy/                        nginx/, systemd/, scripts/ (update.ps1/update.sh, backup.sh, setup.sh, smoke.sh), vpn/
docs/TECHNICAL_PASSPORT.md     технический паспорт
```

Сервер `/opt/khalen-k/`: `backend/`, `data/models/rubert-tiny2-int8/` (модель вне backend/ — переживает деплой;
`update.sh` исключает `backend/models`), `data/` (khalen.db ~1 МБ, **codes_rk.db 127 МБ** — таблицы `codes`,
`articles`, `units`, FTS5 `articles_fts`; geoip.mmdb 125 МБ; emotion_lexicon.json; sos_photos/), `prompts/`
(приватные промпты, root:khalen 750), `.env` (root 600), `backups/`. Веб-сервер — nginx 1.28
(`sites-enabled/khalen-k`, `conf.d/khalen-cache.conf`, `khalen-ratelimit.conf`). Сервисы: `khalen-backend`,
`nginx`, `warp-svc` + `warp-bridge`, таймеры `khalen-codes-sync`, `khalen-indexnow`.

## 3. Где сейчас используется Gemini API (что снимаем)

| Функция | Точка вызова | Сейчас | V2.0 |
|---|---|---|---|
| Антиспам «Лента побед» | `app.py` POST `/api/victories` → `gemini.moderate("victories")`, бюджет 12 с | эвристика `moderation.check` → Gemini | **локально** |
| Антиспам «SOS: Хвостатые» | `app.py` `sos_moderate()` (фон) и повторная проверка зависших → `gemini.moderate("sos")`, бюджет 300 с | то же | **локально** |
| ИИ-анализатор отписок АППК | `/api/lawyer/analyze`, `/api/lawyer/analyze-stream` → `gemini.analyze()` → `finalize()` → `render_text()` | этап «extract» локальный (подготовка контекста), «qualify» — один вызов Gemini с JSON-схемой | этап 1 (факты) **локально**; этап 2 — пока Gemini, затем локальный шаблонизатор |
| Конфиг/статус | `/api/lawyer/config` (`gemini.enabled()`, `keys_count()`), `/api/sos/status` (`is_queue_busy()`) | — | заменить на статус локального движка |
| Чат по кодексам | `pilot_engine.py` / `pilot_appk.py` | **уже без LLM** (FTS5/bm25) | добавить семантический реранк ONNX |
| Android K-Ai APPK | `android-app/.../ai/GeminiClient.kt` | прямой вызов Gemini с устройства | вне этого этапа |

Конвейер Gemini: пул ключей `GEMINI_API_KEYS` (сейчас 3, round-robin, отдых ключа после 429), семафор
in-flight = число ключей, цепочка `gemini-3.5-flash-lite → 3.5-flash → 3.6-flash`, выход только через
`GEMINI_PROXY_URL` (WARP socks5 127.0.0.1:40000). Промпты — приватный файл в `/opt/khalen-k/prompts/`.

## 4. Архитектурный план снятия зависимости от Gemini

Новый пакет `backend/engine/` (ленивые синглтоны, всё в одном процессе, без сети):

* `engine/morph.py` — `pymorphy3`: лемматизация RU (+ простой стеммер KZ из pilot_engine) вместо самодельного
  `stem()`; кэш `functools.lru_cache` на слово.
* `engine/embed.py` — ONNX Runtime + `rubert-tiny2` INT8 (≈30–40 МБ на диске, 312-мерный вектор),
  `SessionOptions(intra_op_num_threads=1, inter_op_num_threads=1)`, один `InferenceSession` на процесс,
  Single-Flight по хэшу текста, обрезка до 256 токенов. Модель — в `/opt/khalen-k/data/models/`, не в git.
* `engine/store.py` — SQLite: FTS5/bm25 (уже есть в codes_rk.db) + таблица векторов (`BLOB` float16/int8,
  zstd по желанию), `mmap_size` для read-only.
* `engine/spam.py` — антиспам: `moderation.check()` (hard) → признаки (ссылки, доля капса, рекламные леммы,
  дубли) + косинус к эталонным центроидам «спам/реклама/мошенничество/оскорбления/офтоп/норма» (эталоны —
  JSON в `data/`, без ПДН) → тот же контракт, что `gemini.moderate()`:
  `{"verdict","category","confidence","reason","model":"local-v2"}`. Неуверенно → `unsure` → премодерация.
* `engine/appk_facts.py` — этап 1 АППК: даты (`pilot_appk.find_dates`), орган, требования заявителя
  (`extract_demands`), сигналы ответа (`answer_signals`), неотвеченные требования (`check_demands` + эмбеддинги
  вместо TF-IDF), сроки ст. 76 — структурированный JSON фактов, который сейчас Gemini выводит сам.

Порядок: (1) антиспам → (2) этап 1 АППК → (3) реранк чата по кодексам → (4) этап 2 АППК на шаблонах
pilot_appk.build_draft → (5) удаление gemini.py, ключей из `.env`, WARP-маршрута для Gemini.
Переключение — флагом `.env` (`AI_ENGINE=local|gemini`), чтобы откат был без деплоя.

## 5. Безопасность: Zero-PII / Zero-Knowledge (Законы РК № 94-V, № 230-VIII, № 42-VI)

* Любой пользовательский текст проходит `pii.scrub_pii()` **до** анализа (локального тоже) и до логов.
* В логах (`print`/journald), отчётах, тестовых фикстурах, коммитах, PR и чате — **никогда**: ПДН, тексты
  обращений, ключи API (даже части), пароли, токены, содержимое `.env`, `prompts/`, `node.json`. В логах —
  только коды событий, статусы, числа, длительности.
* Не читать и не выводить `/opt/khalen-k/.env`, `prompts/*`, `/etc/k-ai-local/node.json`; для проверки
  наличия переменной — только `grep -c` по имени.
* Эмбеддинги и признаки не сохраняются вместе с текстом и аккаунтом; эталоны антиспама — только синтетика.
* **Маркировка по ст. 21 Закона РК № 230-VIII обязательна** для каждого сгенерированного ответа/черновика —
  локальный движок тоже ИИ. Использовать `SERVICE_LINE` / `mark_draft()` / `mark()` (перенести из gemini.py
  в общий модуль при удалении gemini.py), строка маркировки — первой, добавляется сервером, не моделью.

## 6. Деплой и эксплуатация

* Тесты Этапа 2: `test_engine_stage2.py` (сеть — только httpx.MockTransport).
* Регрессии пилота: `backend/tests/test_pilot_golden.py` (эталоны в `tests/golden/pilot_golden.json`). Data-часть
  (поиск, тон, диалоги) сверяется только при совпадении отпечатка codes_rk.db + лексикона; после субботнего
  ресинка кодексов — SKIP до осознанной перезаписи `--update` на сервере. Тесты движка: `test_engine_local.py`.
* `AI_ENGINE=local|gemini` (по умолчанию gemini). Модель на сервере: `/opt/khalen-k/data/models/rubert-tiny2-int8`.

* Деплой: `deploy/scripts/update.ps1` (локально) / `update.sh` на сервере. `BUILD_COMMIT` на сервере может
  отставать от фактически выложенных файлов — сверять по содержимому.
* Продакшн не перезапускать без согласования. Лимиты systemd применять через drop-in + `daemon-reload`
  (cgroup меняется на лету без рестарта).
* Перед деплоем: `pytest backend/tests`, замер RSS после прогрева модели (`systemctl show khalen-backend
  -p MemoryCurrent`), цель — < 400 МБ.
