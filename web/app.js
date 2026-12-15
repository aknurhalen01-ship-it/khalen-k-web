'use strict';
/* Khalen K front-end (Zero-PII).
   - «K-Ai APPK (ИИ-анализатор отписок)»: the PDF and the raw text never leave the browser. Only the cleaned
     text (see PII.clean) is sent to the server; the analysis itself is done strictly by the AI (no local templates).
   - Auth and the victories feed talk to /api (same origin only — enforced by CSP). */

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];

/* Password recovery link https://khalen-k.com/#reset=<token>: taken BEFORE routing, removed from the address bar and
   the history at once (history.replaceState) and kept only in memory — the fragment never reaches the server, the
   nginx logs or a Referer. '' = a malformed link. */
let resetLinkToken = null;
function takeResetLink() {
  if (!location.hash.startsWith('#reset=')) return false;
  const m = /^#reset=([A-Za-z0-9_-]{32,64})$/.exec(location.hash);
  resetLinkToken = m ? m[1] : '';
  history.replaceState(null, '', '/#account');
  return true;
}
takeResetLink();
window.addEventListener('hashchange', () => { if (takeResetLink()) resetOpenLink(); });   // before the router's listener

function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (k === 'class') el.className = v;
    else if (k === 'text') el.textContent = v;
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (v === true) el.setAttribute(k, '');
    else if (v !== false && v != null) el.setAttribute(k, v);
  }
  for (const c of kids.flat()) {
    if (c == null || c === false) continue;
    el.append(c.nodeType ? c : document.createTextNode(String(c)));
  }
  return el;
}

let toastTimer;
function toast(text) {
  const t = $('#toast');
  t.textContent = text;
  t.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove('show'), 2600);
}

async function api(path, opts = {}) {
  // X-Lang: the server answers error messages in the interface language
  const headers = { 'X-Lang': LANG, ...(opts.headers || {}) };
  const res = await fetch('/api/' + path, { credentials: 'same-origin', cache: 'no-store', ...opts, headers });
  let data = null;
  try { data = await res.json(); } catch (_) { /* empty body */ }
  if (res.status === 503 && data && data.sleep && !sleepOn) { sleepOn = true; applySleep(); }  // switched on meanwhile
  // compliance gate: the server refuses everything functional until the current documents are accepted
  if (res.status === 403 && data && data.code === 'consent_required' && user) { user.consent_current = false; renderUser(); }
  if (res.status === 403 && data && data.code === 'smas_disabled') { smasOff = true; applySmas(); }   // switched off meanwhile
  moduleRefused(res.status, data);
  return { ok: res.ok, status: res.status, data };
}

/* ================================================================ sleep mode
   The server is the real gate (503 for everyone except khalen); the page only mirrors it:
   the maintenance stub for everyone else, a banner and the switch for khalen. */
let sleepOn = false;
let smasOff = true;          // SMAS claims «under revision» (server default); the administrator is never blocked
let sosOff = true;           // «SOS: Хвостатые» «under revision»: no new alerts / reports / subscriptions (server default)
let victOff = true;          // «Лента побед»: new stories closed (moderation); the feed stays readable
let statusKnown = false;
// «SOS: Хвостатые» works 24/7: during sleep mode these views stay open for everyone (the server keeps
// every SOS endpoint, sign-in, consent and contact verification open too); the rest shows the stub.
// While SOS is «under revision» the server closes it during sleep as well — only the account page stays open.
const sleepOpenViews = () => (sosOff ? ['account'] : ['sos', 'account']);
// a 403 from a module that was switched to «under revision» meanwhile: mirror it at once
function moduleRefused(status, data) {
  if (status !== 403 || !data) return;
  if (data.code === 'sos_disabled') { sosOff = true; applyModules(); }
  if (data.code === 'victories_submit_disabled') { victOff = true; applyModules(); }
}
/* «/» opens the hub (Главная) in the modern look and the analyser in the classic one (STARYI_DIZAINE). */
const PAGE_TITLE = document.title;   // the server's title of this address (SEO pages have their own)
const modernUi = () => document.documentElement.dataset.ui !== 'classic';
const defaultView = () => (modernUi() ? 'home' : 'lawyer');
const currentView = () => {
  const v = routeKey();
  return VIEWS.includes(v) ? v : (/^arnur-post-\d+$/.test(v) ? 'arnur' : (/^victory-\d+$/.test(v) ? 'feed'
    : (SOS_ROUTE_RE.test(v) ? 'sos' : defaultView())));
};
/* Clean public addresses for search engines and shared links (pre-rendered by the server, backend/seo.py):
   /arnur, /arnur/{id}, /victories, /victories/{id}, /sos/reports, /sos/report/{id}. Inside the app the hash routes
   stay the engine: a hash in the address always wins (old links #arnur, #sos/report/5 keep working), a clean path
   is read as the matching hash route, and after every navigation the address is rewritten to its clean form. */
const PATH_ROUTES = [
  [/^\/arnur\/?$/, () => 'arnur'], [/^\/arnur\/(\d{1,9})\/?$/, (m) => `arnur-post-${m[1]}`],
  [/^\/victories\/?$/, () => 'feed'], [/^\/victories\/(\d{1,9})\/?$/, (m) => `victory-${m[1]}`],
  [/^\/sos\/reports\/?$/, () => 'sos/reports'], [/^\/sos\/report\/(\d{1,10})\/?$/, (m) => `sos/report/${m[1]}`],
];
function pathRoute(path) {
  for (const [re, key] of PATH_ROUTES) { const m = re.exec(path); if (m) return key(m); }
  return '';
}
/* The server's pre-rendered text of /arnur/{id}, /victories…, /sos/report/{id} (<article id="seo-page">). It stays
   until the live section has its data: a crawler that may not call /api/ (robots.txt) then renders the text,
   not «could not load» (which Google reports as a soft 404). Load errors are not shown while it is there. */
const seoPage = () => document.getElementById('seo-page');
function seoDone() { seoPage()?.remove(); }
function routeKey() {
  const meta = document.querySelector('meta[name="khalen-route"]');
  return location.hash.slice(1) || pathRoute(location.pathname) || (meta ? meta.content : '');
}
function cleanPath(key) {
  let m;
  if (key === '' || key === 'home') return '/';
  if (key === 'lawyer') return modernUi() ? null : '/';   // modern: the analyser lives on /#lawyer
  if (key === 'arnur') return '/arnur';
  if ((m = /^arnur-post-(\d{1,9})$/.exec(key))) return `/arnur/${m[1]}`;
  if (key === 'feed') return '/victories';
  if ((m = /^victory-(\d{1,9})$/.exec(key))) return `/victories/${m[1]}`;
  if (key === 'sos/reports') return '/sos/reports';
  if ((m = /^sos\/report\/(\d{1,10})$/.exec(key))) return `/sos/report/${m[1]}`;
  return null;                                     // private / form pages keep their hash address on «/»
}
function syncUrl(key) {
  const clean = cleanPath(key);
  const target = clean !== null ? clean + location.search : '/' + location.search + '#' + key;
  if (target !== location.pathname + location.search + location.hash) history.replaceState(history.state, '', target);
}
/* «SOS: Хвостатые» pages with their own addresses:
   #sos | #sos/active — active alerts (+ the alert / subscription forms), #sos/reports — the rescue archive,
   #sos/signal/{id} — one alert as a full page, #sos/report/{id} — one rescue photo report as a full page */
const SOS_ROUTE_RE = /^sos\/(active|reports|signal\/\d{1,10}|report\/\d{1,10})$/;
function parseSosRoute(hash) {
  const m = /^sos\/(signal|report)\/(\d{1,10})$/.exec(hash);
  if (m) return { page: m[1], id: Number(m[2]) };
  return { page: hash === 'sos/reports' ? 'reports' : 'active' };
}
function applySleep() {
  const admin = !!(user && user.is_admin);
  const blocked = sleepOn && !admin && !sleepOpenViews().includes(currentView());
  document.body.classList.toggle('asleep', blocked);
  document.body.classList.toggle('asleep-open', sleepOn && !admin && !blocked);
  // «SOS works around the clock» only while SOS really is open (not «under revision»)
  $('#sleep-sos-banner').hidden = !(sleepOn && !admin && !blocked && !sosOff);
  $('#maint-sos').hidden = sosOff;
  $('#maintenance').hidden = !blocked;
  $('#sleep-banner').hidden = !(sleepOn && admin);
  $('#sleep-toggle').checked = sleepOn;
  $('#sleep-dot').className = 'dot ' + (sleepOn ? 'sleep' : 'ok');
  $('#sleep-status').textContent = t(sleepOn ? 'sleep.on' : 'sleep.off');
  applySmas();
  applyModules();
  if (statusKnown && authKnown) document.body.classList.remove('booting');
}
/* «What are we preparing»: while SMAS claims are under revision, ordinary users see the option disabled with a
   label (KZ / RU / EN) and a note; a selected SMAS falls back to the eOtinish complaint. The server refuses
   it anyway (403 «smas_disabled»); the administrator keeps the option. Called from applySleep(), i.e. on
   status load, sign-in / sign-out and language change. */
function applySmas() {
  const blocked = smasOff && !(user && user.is_admin);
  const opt = $('#d-target option[value="smas"]');
  opt.disabled = blocked;
  opt.textContent = t('opt.claim') + (blocked ? ` — ${t('smas.badge')}` : '');
  if (blocked && $('#d-target').value === 'smas') $('#d-target').value = 'complaint';
  $('#smas-note').hidden = !blocked;
  $('#smas-toggle').checked = smasOff;
  $('#smas-dot').className = 'dot ' + (smasOff ? 'sleep' : 'ok');
  $('#smas-status').textContent = t(smasOff ? 'smas.on' : 'smas.off');
}
/* «SOS: Хвостатые» and the «Лента побед» submissions «under revision» (ME switches): ordinary users see a
   «В доработке / Пысықталуда / Under revision» badge and note instead of the forms; the published alerts, the
   rescue archive and the victories stay readable. The server refuses anyway (403 «sos_disabled» /
   «victories_submit_disabled»); the administrator keeps everything for tests. */
const sosBlocked = () => sosOff && !(user && user.is_admin);
const victBlocked = () => victOff && !(user && user.is_admin);
function applyModules() {
  const sos = sosBlocked(), vict = victBlocked();
  $$('[data-wip="sos"]').forEach((el) => { el.hidden = !sosOff; });
  const eco = $('#eco-sos-text');
  eco.dataset.i18n = sosOff ? 'eco.sos.short' : 'eco.sos.text';     // no «24/7» while under revision
  eco.textContent = t(eco.dataset.i18n);
  $('#sos-paused').hidden = !sos;
  $('#sos-new').hidden = sos;
  $('#sos-sub').hidden = sos;
  $('#share-closed').hidden = !vict;
  if (vict) { $('#share-guest').hidden = true; $('#share-form').hidden = true; }
  else { $('#share-guest').hidden = !!user; $('#share-form').hidden = !user; }
  for (const [id, on] of [['sos-mode', sosOff], ['vict-mode', victOff]]) {
    $(`#${id}-toggle`).checked = on;
    $(`#${id}-dot`).className = 'dot ' + (on ? 'sleep' : 'ok');
    $(`#${id}-status`).textContent = t((id === 'sos-mode' ? 'sosMode.' : 'victMode.') + (on ? 'on' : 'off'));
  }
}
async function loadStatus() {
  try {
    const r = await api('status');
    sleepOn = !!(r.ok && r.data.sleep);
    if (r.ok) smasOff = r.data.smas_disabled !== false;
    if (r.ok) sosOff = r.data.sos_disabled !== false;
    if (r.ok) victOff = r.data.victories_submit_disabled !== false;
  } catch (_) { /* offline: keep the last known state */ }
  statusKnown = true;
  applySleep();
}
const postJson = (path, body, method = 'POST') =>
  api(path, { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
function apiError(r) {
  const d = r.data && r.data.detail;
  if (typeof d === 'string') return d;
  if (r.status === 429) return t('err.tooMany');
  if (Array.isArray(d)) return t('err.fields');
  return t('err.server', { status: r.status });
}

// Official documents in Kazakhstan use DD.MM.YYYY; browsers format kk-KZ as ISO, so it is fixed here.
const pad2 = (n) => String(n).padStart(2, '0');
const fmtDate = (d) => `${pad2(d.getDate())}.${pad2(d.getMonth() + 1)}.${d.getFullYear()}`;
const fmtDateTime = (iso) => { const d = new Date(iso); return `${fmtDate(d)} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`; };
const parseDate = (v) => { if (!v) return null; const [y, m, d] = v.split('-').map(Number); return new Date(y, m - 1, d); };
const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };

/* ================================================================ PII shredder
   Mirror of backend/pii.py (the server runs the same rules again as a second line).
   Both are checked against backend/pii_cases.json. Order: e-mail/numbers/IIN/phones ->
   ADDRESSES (whole chains first, so streets named after people never become [ФИО]) -> names
   (Title Case and ALL CAPS). */
const PII = (() => {
  const UP = 'А-ЯЁӘҒҚҢӨҰҮҺІ', LO = 'а-яёәғқңөұүһі';   // Cyrillic incl. Kazakh letters
  const NB = '(?<![\\p{L}\\d-])', NA = '(?![\\p{L}\\d-])', S = '[ \\t]';
  const NW = `[${UP}][${LO}]+(?:-[${UP}][${LO}]+)?`;   // Title Case word, incl. «Қасым-Жомарт»
  const CW = `[${UP}]{2,}(?:-[${UP}]{2,})?`;           // ALL CAPS word
  const INI = `[${UP}]\\.`;
  const WCH = '[\\p{L}\\d_\\-]';
  const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const rx = (src, flags = 'gu') => new RegExp(src, flags);

  // ---- stop-list: words that are NOT names (stem -> allowed ending letters); upper-cased for CAPS
  const STOP_STEMS = {
    'Республик': 4, 'Казахстан': 3, 'Қазақстан': 4, 'Министерств': 3, 'Министр': 4,
    'Департамент': 3, 'Управлени': 3, 'Акимат': 3, 'Әкімдік': 4, 'Әкімшілі': 4, 'Комитет': 3,
    'Прокуратур': 3, 'Прокурор': 3, 'Верховн': 3, 'Конституционн': 3, 'Специализированн': 3,
    'Межрайонн': 3, 'Административн': 3, 'Процессуальн': 3, 'Процедурн': 3, 'Кодекс': 3,
    'Закон': 3, 'Заң': 4, 'Постановлени': 3, 'Приказ': 3, 'Правительств': 3, 'Үкімет': 4,
    'Парламент': 3, 'Мажилис': 3, 'Мәжіліс': 4, 'Сенат': 3, 'Президент': 3, 'Агентств': 3,
    'Инспекци': 3, 'Отдел': 3, 'Бөлім': 4, 'Служб': 3, 'Центр': 3, 'Фонд': 3, 'Палат': 3,
    'Совет': 3, 'Канцеляри': 3, 'Полици': 3, 'Ведомств': 3, 'Национальн': 3, 'Государственн': 3,
    'Мемлекеттік': 0, 'Главн': 3, 'Областн': 3, 'Городск': 3, 'Районн': 3, 'Област': 3,
    'Облыс': 4, 'Район': 3, 'Аудан': 4, 'Город': 3, 'Қала': 4, 'Уважаем': 3, 'Құрметті': 0,
    'Заявител': 3, 'Гражданин': 3, 'Исполнител': 3, 'Ответ': 3, 'Обращени': 3, 'Жалоб': 3,
    'Ваш': 3, 'Сіз': 4, 'Сообща': 3, 'Разъясня': 3, 'Направля': 3, 'Уведомля': 3, 'Информиру': 3,
    'Рассмотр': 4, 'Согласно': 0, 'Настоящ': 3, 'Данн': 3, 'Приложени': 3, 'Также': 0,
    'Однако': 0, 'Кроме': 0, 'Учитывая': 0, 'Вместе': 0, 'Ранее': 0, 'После': 0, 'Подпись': 0,
    'Дата': 0,
    'Директор': 3, 'Заместител': 3, 'Руководител': 3, 'Начальник': 3, 'Председател': 3,
    'Специалист': 3, 'Басшы': 4, 'Орындаған': 0, 'Жауап': 4, 'Хат': 3, 'Өтініш': 4, 'Мекеме': 4,
    'Басқарма': 4, 'Орган': 3, 'Доход': 3, 'Вопрос': 3, 'Ресурс': 3, 'Документ': 3, 'Работник': 3,
    'Объект': 3, 'Акт': 2, 'Расход': 3, 'Налог': 3, 'Субъект': 3, 'Финанс': 3, 'Договор': 3,
    'Проект': 3, 'Письм': 3, 'Жилищн': 3, 'Коммунальн': 3, 'Хозяйств': 3, 'Социальн': 3,
    'Защит': 3, 'Қаржы': 3, 'Улиц': 3, 'Проспект': 3, 'Көше': 3, 'Даңғыл': 3,
  };
  const STOP_EXACT = [
    'Суд(?:а|у|ом|е|ы|ов|ам|ами|ах)?', 'Сот(?:ы|қа|та|тың)?', 'Аким(?:а|у|ом|е)?',
    'Әкім(?:і|нің|ге|де)?', 'Вам(?:и)?', 'Вас', 'Вы', 'Иск(?:а|у|ом|е)?', 'Ұлы',
    'По', 'На', 'Для', 'При', 'Как', 'Если', 'Что', 'До', 'От', 'Из', 'За', 'Об', 'Не', 'Но',
    'Это', 'Эти', 'Этот',
  ];
  const CAPS_ONLY = ['ГУ', 'КГУ', 'РГУ', 'ТОО', 'АО', 'ИП', 'РК', 'ҚР', 'СМАС', 'АППК', 'ЖКХ', 'КГД',
    'МВД', 'ЦОН', 'НАО', 'ГКП', 'КГП', 'РГП', 'ДГД', 'УГД', 'ЕНПФ', 'ЕАЭС'];
  const CITY_STEMS = {
    'Астан': 2, 'Алмат': 2, 'Шымкент': 2, 'Караганд': 2, 'Қарағанд': 3, 'Актоб': 2,
    'Ақтөбе': 3, 'Атырау': 3, 'Тараз': 2, 'Павлодар': 2, 'Костана': 2, 'Қостанай': 3,
    'Кызылорд': 2, 'Қызылорда': 3, 'Уральск': 2, 'Петропавловск': 2, 'Актау': 2, 'Ақтау': 3,
    'Туркестан': 2, 'Түркістан': 3, 'Талдыкорган': 2, 'Кокшетау': 2, 'Көкшетау': 3,
    'Экибастуз': 2, 'Жезказган': 2, 'Байконыр': 2, 'Нур-Султан': 2, 'Семе': 1, 'Орал': 3,
  };
  const upperKeys = (o) => Object.fromEntries(Object.entries(o).map(([k, v]) => [k.toUpperCase(), v]));
  const alt = (stems, exact = [], letters = LO) =>
    '(?:' + [...exact, ...Object.entries(stems).map(([s, n]) => `${esc(s)}[${letters}]{0,${n}}`)].join('|') + ')';
  const CITY = alt(CITY_STEMS);
  const CITY_UP = alt(upperKeys(CITY_STEMS), [], UP);
  const STOP = alt({ ...STOP_STEMS, ...CITY_STEMS }, STOP_EXACT);
  const STOP_UP = alt(upperKeys({ ...STOP_STEMS, ...CITY_STEMS }), [...STOP_EXACT.map((e) => e.toUpperCase()), ...CAPS_ONLY], UP);
  const CAPS_MORPH = `[${UP}]+(?:ЫХ|ИХ|ОГО|ЕГО|ОМУ|ЕМУ|СКИЙ|СКАЯ|СКОЕ|СКОЙ|СКИЕ|ЦКИЙ|НЫЙ|НАЯ|НОЕ|НОЙ|НЫЕ|НОГО|ЦИИ|ЦИЯ|НИЯ|НИЕ|СТВА|СТВО|ОСТИ|ОСТЬ|ДІГІ|ЛІГІ|ЛЫҒЫ|ДЫҒЫ|СЫНЫҢ|СІНІҢ)`;
  const NWX = `(?!${STOP}${NA})${NW}`;
  const CWX = `(?!${STOP_UP}${NA})${CW}`;
  const CWN = `(?!(?:${STOP_UP}|${CAPS_MORPH})${NA})${CW}`;
  const WX = `(?:${NWX}|${CWX})`;

  // ---- patronymics and surname shapes
  const RU_PATR_SUF = '(?:ович|евич|ич|овна|евна|ична|инична)';
  const KZ_SUF = '(?:ұлы|улы|уулу|қызы|кызы|тегі|теги|келіні|келини)';
  const KZ_CASE = '(?:на|не|нан|нен|ның|нің|ны|ні|да|де|дан|ден|ға|ге|қа|ке|мен|бен|пен|н|ы|і)?';
  const RU_PATR = `[${UP}][${LO}]+${RU_PATR_SUF}[${LO}]{0,3}`;
  const KZ_PATR = `(?:[${UP}][${LO}]+${KZ_SUF}${KZ_CASE}|${NW}${S}+${KZ_SUF}${KZ_CASE})`;
  const CW_RU_PATR = `[${UP}]+${RU_PATR_SUF.toUpperCase()}[${UP}]{0,3}`;
  const CW_KZ_PATR = `(?:[${UP}]+${KZ_SUF.toUpperCase()}${KZ_CASE.toUpperCase()}|${CW}${S}+${KZ_SUF.toUpperCase()}${KZ_CASE.toUpperCase()})`;
  const CW_SURNAME = `(?!${STOP_UP}${NA})[${UP}]+(?:ОВ|ЕВ|ЁВ|ИН|ЫН)(?:А|У|ЫМ|ОМ|Е|ОЙ|ОЮ|ЫХ)?`;

  // ---- common Kazakh first names (Kazakh + Russian spelling)
  const NAMES = `Ерлан Нұрлан Нурлан Айдос Арман Бауыржан Данияр Қайрат Кайрат Серік Серик Марат Болат Талғат
    Талгат Азамат Руслан Дархан Асқар Аскар Ерболат Ержан Ерік Ерик Бекзат Нұрсұлтан Нурсултан
    Әлихан Алихан Ақылбек Акылбек Бақытжан Бахытжан Ғалым Галым Жандос Мұрат Мурат Нұржан Нуржан
    Олжас Санжар Темірлан Тимур Мирас Әділет Адилет Ерасыл Ернар Жасұлан Жасулан Қанат Канат Мейрам
    Мұхтар Мухтар Нұрбол Нурбол Рустам Сабит Самат Сұлтан Султан Тоқтар Токтар Ұлан Улан Шыңғыс
    Чингиз Айбек Айдар Алмас Амир Арсен Асхат Бағдат Багдат Бекболат Берік Берик Дәулет Даулет
    Димаш Ербол Жанболат Жомарт Қуаныш Куаныш Мақсат Максат Нұрлыбек Нурлыбек Рахат Ринат Сәкен
    Сакен Әсет Асет Ілияс Ильяс Айбол Ғабит Габит Ерназар Нұрдәулет Әбдіхалық Сапар
    Айгүл Айгуль Динара Әсел Асель Гүлнар Гульнар Мәдина Мадина Жанар Салтанат Қарлығаш Карлыгаш
    Аружан Айжан Айгерім Айгерим Ақбота Акбота Әйгерім Гүлмира Гульмира Жанна Жұлдыз Жулдыз Зарина
    Әлия Алия Аида Айнұр Айнур Балжан Гаухар Гауһар Дильназ Жансая Камила Ләззат Ляззат Мейрамгүл
    Назерке Нұргүл Нургуль Перизат Сауле Сәуле Томирис Ұлжан Улжан Ақмарал Акмарал Айым Бибігүл
    Бибигуль Дариға Дарига Индира Кәмшат Камшат Меруерт Сабина Толқын Толкын Шынар Әлима Алима
    Гүлжан Гульжан Райхан Сандуғаш Сандугаш Асем Әсем Айсұлу Айсулу Мөлдір Молдир Нұрай Нурай`.split(/\s+/);
  const NAME_CASE = '(?:а|я|ы|и|е|у|ю|ой|ей|ою|ом|ем|ға|ге|қа|ке|ның|нің|дың|дің|тың|тің|ны|ні|ды|ді|ты|ті'
    + '|да|де|та|те|дан|ден|тан|тен|нан|нен|мен|бен|пен|ов|ова|ев|ева|ович|овна|евич|евна|ұлы|улы|қызы|кызы)?';
  const nameStems = [...new Set(NAMES.map((n) => (/[ая]$/.test(n) ? n.slice(0, -1) : n)))].sort((a, b) => b.length - a.length);
  const NAME = `(?:${nameStems.map(esc).join('|')})${NAME_CASE}`;
  const NAME_UP = `(?:${nameStems.map((s) => esc(s.toUpperCase())).join('|')})${NAME_CASE.toUpperCase()}`;

  const L = {
    iin: '[ИИН_СКРЫТО]', phone: '[ТЕЛЕФОН_СКРЫТО]', email: '[EMAIL_СКРЫТО]',
    case: '[НОМЕР_ОБРАЩЕНИЯ]', addr: '[АДРЕС_СКРЫТО]', fio: '[ФИО_СКРЫТО]',
    dob: '[ДАТА_РОЖДЕНИЯ_СКРЫТА]', doc: '[КОД_ДОКУМЕНТА_СКРЫТ]', hidden: '[СКРЫТО]',
  };

  // each alternative in lower case, Capitalised and UPPER CASE (no \d, \t, \s inside alternatives)
  const forms = (...alts) => {
    const out = [];
    for (const a of alts) for (const v of [a, a[0].toUpperCase() + a.slice(1), a.toUpperCase()]) if (!out.includes(v)) out.push(v);
    return '(?:' + out.join('|') + ')';
  };

  // ============================================================ addresses
  const STREET_KW = forms('ул\\.', 'улиц(?:а|е|ы|у|ей)', 'пр\\.', 'пр-т', 'просп\\.', 'проспект(?:а|е|у|ом)?',
    'мкр\\.?', 'мкр-н', 'микрорайон(?:а|е|у)?', 'б-р', 'бульвар(?:а|е|у)?', 'пер\\.',
    'переул(?:ок|ка|ке)', 'наб\\.', 'набережн(?:ая|ой)', 'шоссе', 'көш\\.', 'к-сі', 'даңғ\\.');
  const STREET_VALUE = `[ \\t]*[${UP}\\d]${WCH}*(?:[ \\t]+[${UP}\\d]${WCH}*){0,2}(?:[ \\t]+(?:хана|батыра|би|ата|ана|бабы|ақын|акына|абыз))?`;
  const PLACE_KW = `(?:г\\.|город|қ\\.|с\\.|село|пос\\.|пос[её]лок|аул|${forms('город', 'село', 'посёлок', 'поселок', 'аул').slice(3)}`;
  const KZ_STREET_POST = forms('көшесі', 'даңғылы', 'к-сі', 'даңғ\\.', 'шағын[ ]+ауданы', 'мөлтек[ ]+ауданы');
  const KZ_PLACE_POST = forms('ауданы', 'облысы', 'қаласы', 'ауылы');
  const BODY_AFTER = forms('әкім', 'бөлім', 'басқарма', 'сот', 'прокуратура', 'департамент', 'полиция', 'мекеме', 'мәслихат');
  // (land plots «участок № 5» are deliberately not here: on their own they are kept)
  const HOUSE_KW = forms('д\\.', 'дом', 'кв\\.', 'квартира', 'оф\\.', 'офис', 'корп\\.', 'корпус', 'стр\\.',
    'строение', 'үй', 'пәтер');
  const ANYWORD = `(?:${NW}|${CW})`;

  // --- whole address chains: comma-separated segments classified one by one (full match)
  const full = (src, flags) => new RegExp(`^(?:${src})$`, flags);
  const SEG_STRONG = [
    full('(?:ул|улиц[аеыу]|улицей|пр|пр-т|просп|проспект[аеу]?|мкр|мкр-н|микрорайон[аеу]?|б-р|бульвар[аеу]?|пер|переул(?:ок|ка|ке)|наб|набережн(?:ая|ой)|шоссе|трасса|көш|к-сі|көшесі|даңғ|даңғылы)(?!\\p{L})\\.?\\s*\\S.{0,50}', 'iu'),
    full('(?:д|дом|кв|квартира|үй|пәтер|корп|корпус|оф|офис|стр)(?!\\p{L})\\.?\\s*№?\\s*\\d.{0,15}', 'iu'),
    full('\\d{1,4}\\S{0,4}\\s*(?:үй|пәтер|кв|д|дом|офис)(?!\\p{L})\\.?', 'iu'),
    full('.{1,50}?\\s(?:көшесі|к-сі|даңғылы|даңғ\\.|шағын\\s+ауданы|мөлтек\\s+ауданы|улица|проспект|переулок|бульвар)(?:\\s+\\d{1,4}\\S{0,5})?', 'iu'),
    full('\\d{6}(?:\\s+.{1,50})?', 'u'),
    full('[A-Z]\\d{2}[A-Z]\\d[A-Z]\\d', 'u'),
  ];
  const SEG_WEAK = [
    full('(?:уч|участок)(?!\\p{L})\\.?\\s*№?\\s*\\d.{0,15}', 'iu'),   // land plot: part of a chain only
    full('(?:г|город|с|село|пос|п|посёлок|поселок|аул|а|қ|қала)(?!\\p{L})\\.?\\s*\\p{L}.{0,40}', 'iu'),
    full('.{1,50}?\\s(?:ауданы|облысы|қаласы|ауылы|кенті|район|р-н|обл\\.?|область|области|округ)', 'iu'),
    full('(?:республика\\s+)?казахстан|қазақстан(?:\\s+республикасы)?|рк|қр', 'iu'),
    full('№?\\s*\\d{1,4}\\s?\\p{L}?(?:\\s?[/\\-]\\s?\\d{1,4}\\p{L}?)?', 'u'),
    full(`[${UP}]\\p{L}*(?:-\\p{L}+)?(?:\\s+\\p{L}[\\p{L}\\-]*){0,2}`, 'u'),
  ];
  const TRAIL_PUNCT = /[.;)\]»"']+$/;
  const classify = (core) => (SEG_STRONG.some((r) => r.test(core)) ? 'strong' : SEG_WEAK.some((r) => r.test(core)) ? 'weak' : null);

  function addressChains(text, counts) {
    return text.split('\n').map((line) => {
      const segs = [];
      let start = 0;
      for (const m of line.matchAll(/[,;:]/g)) { segs.push([start, m.index]); start = m.index + 1; }
      segs.push([start, line.length]);
      const info = segs.map(([a, b]) => {
        const seg = line.slice(a, b), core = seg.trim();
        if (!core) return [null, a, a];
        const cs = a + (seg.length - seg.trimStart().length);
        let kind = classify(core), ce = cs + core.length;
        if (!kind) {
          const bare = core.replace(TRAIL_PUNCT, '');
          if (bare && bare !== core) { kind = classify(bare); ce = cs + bare.length; }
        }
        return [kind, cs, ce];
      });
      const spans = [];
      for (let i = 0; i < info.length;) {
        if (!info[i][0]) { i++; continue; }
        let j = i;
        while (j + 1 < info.length && info[j + 1][0]) j++;
        if (info.slice(i, j + 1).some(([k]) => k === 'strong')) spans.push([info[i][1], info[j][2]]);
        i = j + 1;
      }
      for (const [a, b] of spans.reverse()) { line = line.slice(0, a) + L.addr + line.slice(b); counts.addr++; }
      return line;
    }).join('\n');
  }

  /* --- full postal address that starts with «КАЗАХСТАН,» (or a postal index) — captured from that
     word to the house/flat number, across any line breaks pdf.js put inside it
     («… КАРАСАЙСКИЙ\nРАЙОН, …», «УЛИЦА Абылай\nхана, 158, 4»). */
  const ANCHOR = /(?<!\p{L})(?:(?:республик[аи]\s+)?(?:казахстан|қазақстан)|(?<!\d)\d{6}(?!\d))[ \t]*,/giu;
  const REGION_WORD = /област|облыс|обл\./iu, DISTRICT_WORD = /район|р-н|аудан/iu;
  const SHORT_LINE = /^(?:\p{L}[\p{L}\-]*(?:[ \t]+\p{L}[\p{L}\-]*)?|\d{1,4}\S{0,4})$/u;   // ≤ 2 words or a number

  function anchoredEnd(text, start) {
    const blank = text.indexOf('\n\n', start);
    const win = text.slice(start, Math.min(blank < 0 ? text.length : blank, start + 400));
    const pieces = [];
    let s = 0;
    for (const m of win.matchAll(/,/g)) { pieces.push([s, m.index]); s = m.index + 1; }
    pieces.push([s, win.length]);
    const accepted = [];
    let lastEnd = null;
    for (const [a, b] of pieces) {
      const raw = win.slice(a, b), body = raw.trimStart(), off = a + raw.length - body.length;
      const parts = body.split('\n'), starts = [0];
      for (const p of parts.slice(0, -1)) starts.push(starts[starts.length - 1] + p.length + 1);
      let cur = parts[0].trim(), curEnd = parts[0].trimEnd().length, k = 1, stopped = false;
      while (k < parts.length) {
        if (/\d\S{0,4}$/u.test(cur) && classify(cur)) { stopped = true; break; }   // «…, 4» — complete
        const nxt = parts[k].trim();
        if (!nxt || !SHORT_LINE.test(nxt) || !classify(`${cur} ${nxt}`)) { stopped = true; break; }
        cur = `${cur} ${nxt}`;
        curEnd = starts[k] + parts[k].trimEnd().length;
        k++;
      }
      let kind = classify(cur);
      if (!kind) {
        const bare = cur.replace(TRAIL_PUNCT, '');
        if (bare && bare !== cur && classify(bare)) { kind = classify(bare); curEnd -= cur.length - bare.length; }
      }
      if (!kind) break;
      accepted.push([kind, cur]);
      lastEnd = start + off + curEnd;
      if (stopped) break;
    }
    if (!accepted.length) return null;
    const joined = accepted.map(([, t]) => t).join(' ');
    return accepted.some(([kd]) => kd === 'strong') || (REGION_WORD.test(joined) && DISTRICT_WORD.test(joined)) ? lastEnd : null;
  }

  function anchoredAddresses(text, counts) {
    let out = '', pos = 0;
    for (const m of text.matchAll(ANCHOR)) {
      if (m.index < pos) continue;
      const end = anchoredEnd(text, m.index + m[0].length);
      if (end === null) continue;
      out += text.slice(pos, m.index) + L.addr;
      pos = end;
      counts.addr++;
    }
    return out + text.slice(pos);
  }

  /* --- addresses wrapped over several lines (pdf.js output of the eOtinish header):
     «КАЗАХСТАН, АЛМАТИНСКАЯ ОБЛАСТЬ,\nКАРАСАЙСКИЙ РАЙОН, Каскелен, УЛИЦА\nАбылай хана, 158, 4».
     A line with «Казахстан» or a 6-digit postal index that ends with «,» or an address word is
     glued to the next lines; the result is kept only if the chain detector really masked it. */
  const ADDR_ANCHOR = /(?:казахстан|қазақстан)|(?<!\d)\d{6}(?!\d)/iu;
  const LINE_CONTINUES = /(?:,|(?<!\p{L})(?:улица|ул\.|проспект|пр\.|пр-т|мкр\.?|мкр-н|микрорайон|область|обл\.|район|р-н|облысы|ауданы|көшесі|даңғылы|г\.|город|с\.|село|д\.|дом|кв\.|кв))\s*$/iu;
  const ADDR_HINT = /област|район|улиц|ул\.|проспект|пр\.|пр-т|ауданы|облысы|көшесі|даңғылы|мкр|микрорайон/iu;

  function joinWrappedAddresses(text, counts) {
    const lines = text.split('\n');
    const out = [];
    for (let i = 0; i < lines.length;) {
      const line = lines[i];
      if (ADDR_ANCHOR.test(line) && LINE_CONTINUES.test(line)) {
        let j = i, joined = line;
        while (j + 1 < lines.length && j - i < 6 && LINE_CONTINUES.test(lines[j]) && lines[j + 1].trim()) {
          j++;
          joined = joined.trimEnd() + ' ' + lines[j].trim();
        }
        if (j > i && ADDR_HINT.test(joined)) {
          const tmp = Object.fromEntries(Object.keys(counts).map((k) => [k, 0]));
          const masked = addressChains(joined, tmp);
          if (masked !== joined) {
            for (const k in tmp) counts[k] += tmp[k];
            out.push(masked);
            i = j + 1;
            continue;
          }
        }
      }
      out.push(line);
      i++;
    }
    return out.join('\n');
  }

  // --- other patterns
  const LAW_NUMBER = /^\d+-[IVXLC]+/i;   // «№ 350-VI» — номер закона, не обращения
  // «поликлиника № 12», «школы № 45», «участок № 5», «пункту № 3», «Приказ № 123» … are not case numbers
  const NUM_EXCEPT_BEFORE = /(?<!\p{L})(?:поликлиник|больниц|школ|лице[йяюе]|гимнази|участ(?:ок|ка|ку|ке|ком)|дом|квартир|кабинет|стать|пункт|приказ|постановлени|закон)\p{L}*\s*$/iu;
  const NUMBER_SIGN = rx(`(?:(?:вх|исх|рег)\\.?\\s*)?№\\s*([\\p{L}\\d][\\p{L}\\d_\\-/.]*)(?:\\s+от\\s+\\d{1,2}[./]\\d{1,2}[./]\\d{2,4}(?:\\s*(?:г\\.|года))?)?`);
  const REGION = rx(`${NB}[${UP}][${LO}]+(?:ская|ский|ской|ского|скую)[ \\t]+(?:обл\\.|(?:област[ьиюей]|р-н|район[аеуом]?)${NA})`);
  const BODY_BEFORE = /(?:аким|әкім|аппарат|управлени|департамент|отдел|суд|прокурат|полици|комитет|инспекц|служб|центр|ГУ|КГУ|РГУ|ГКП|КГП)[^\n.;]{0,25}$/i;
  const ROLE_TAIL = '(?:директора|руководителя|начальника|акима|председателя|министра)';
  const KEY = `(?:[Зз]аявител\\p{L}*|ЗАЯВИТЕЛ\\p{L}*|[Гг]ражданин\\p{L}*|ГРАЖДАНИН\\p{L}*|[Гг]р\\.|ГР\\.`
    + `|азамат(?:тың|қа|ты|та)?|[Өө]тініш${S}+беруші\\p{L}*|ӨТІНІШ${S}+БЕРУШІ\\p{L}*`
    + `|[Ии]сполнител\\p{L}*|ИСПОЛНИТЕЛ\\p{L}*|[Ии]сп\\.|ИСП\\.|Ф\\.?И\\.?О\\.?|[Тт]егі|ТЕГІ`
    + `|[Зз]аместитель(?:${S}+${ROLE_TAIL})?|ЗАМЕСТИТЕЛЬ(?:${S}+${ROLE_TAIL.toUpperCase()})?`
    + `|[Рр]уководител\\p{L}*|РУКОВОДИТЕЛ\\p{L}*|[Дд]иректор|ДИРЕКТОР|[Нн]ачальник|НАЧАЛЬНИК`
    + `|[Пп]редседател\\p{L}*|ПРЕДСЕДАТЕЛ\\p{L}*|[Оо]рындаған|ОРЫНДАҒАН|[Бб]асшы\\p{L}*|БАСШЫ\\p{L}*)`;
  const KEY_SEP = '[ \\t]*:?[ \\t]*(?:\\n[ \\t]*)?';   // the name may follow on the next line
  const KEY_VALUE = `(?:${WX}(?:${S}+${WX}){0,2}(?:${S}+${INI}${S}?(?:${INI})?)?|${INI}${S}?(?:${INI}${S}?)?${WX})`;

  // [key, regex, label]; special keys: number_sign, chains, region
  const DOB_DATE = '(?:\\d{1,2}[./]\\d{1,2}[./])?(?:19|20)\\d{2}';
  const RULES = [
    ['email', /[\w.+-]+@[\w-]+(?:\.[\w-]+)+/g, L.email],
    // e-document codes: 15+ Latin capitals/digits with at least one digit (WR1506709261103174959K57178D)
    ['doc', /(?<![A-Za-z0-9])(?=[A-Z0-9]*\d)[A-Z0-9]{15,}(?![A-Za-z0-9])/g, L.doc],
    // birth dates: «30.11.1974 года рождения», «1974 г.р.», «дата рождения: …», «1974 жылы туған»
    ['dob', rx(`(?<![\\d.])${DOB_DATE}(?=\\s*(?:год\\p{L}*\\s+рождения|г\\.\\s*р\\.|г\\.\\s*рождения|жылы\\s+туған|ж\\.\\s*т\\.))`, 'giu'), L.dob],
    ['dob', rx(`((?:дата|даты|датой)\\s+рождения\\s*:?\\s*|туған\\s+(?:күні|жылы)\\s*:?\\s*)${DOB_DATE}(?![\\d.])`, 'giu'), '$1' + L.dob],
    // notary licence / registry entry numbers
    ['doc', rx(`((?:лицензи\\p{L}*|реестр\\p{L}*(?:${S}+за)?|тізілім\\p{L}*)\\s*)№\\s*[\\p{L}\\d_\\-/]+`, 'giu'), '$1' + L.hidden],
    ['case', rx(`${NB}[${UP}A-Z]{2,3}-\\d{4,}(?:[-/.]\\d+)*${NA}`), L.case],
    ['number_sign'],
    ['iin', rx('(?<!\\d)\\d{12}(?!\\d)'), L.iin],
    ['phone', rx('(?<![\\d+])(?:\\+\\s?7|8)(?:[\\s\\-().]*\\d){10}(?!\\d)'), L.phone],
    ['phone', rx('((?:[Тт]ел(?:ефон|\\.)?|ТЕЛ(?:ЕФОН|\\.)?|[Мм]об(?:ильный|\\.)?|[Фф]акс|WhatsApp|[Вв]атсап)\\s*[:.]?\\s*)(?=[\\d+(])[\\d \\-()+]{5,}\\d'), '$1' + L.phone],
    // vehicle registration plates (KZ, 2012+): «123 ABC 02», «123ABC02» — Latin letters only (Cyrillic «100 ТОО 15» is not a plate)
    ['doc', /(?<![\p{L}\d_])\d{3}[ \-]?[A-Z]{2,3}[ \-]?\d{2}(?![\p{L}\d_])/gu, L.hidden],
    ['iin', rx('(?<!\\d)\\d(?:[ \\u00a0\\-]?\\d){11}(?!\\d)'), L.iin],
    // ---- addresses (before names!)
    ['anchored'],
    ['wrapped'],
    ['chains'],
    ['addr', rx(`${NB}${STREET_KW}${STREET_VALUE}`), L.addr],
    ['addr', rx(`${NB}${PLACE_KW}[ \\t]*(?!(?:${CITY}|${CITY_UP})${NA})[${UP}]${WCH}*(?:[ \\t]+[${UP}]${WCH}*)?`), L.addr],
    ['addr', rx(`${NB}(?:${ANYWORD}${S}+){0,2}${ANYWORD}${S}+${KZ_STREET_POST}(?:,?${S}*\\d+\\p{L}?)?`), L.addr],
    ['addr', rx(`${NB}(?!(?:${CITY}|${CITY_UP})${NA})${ANYWORD}${S}+${KZ_PLACE_POST}${NA}(?!${S}+${BODY_AFTER})`), L.addr],
    ['addr', rx(`${NB}${HOUSE_KW}[ \\t]*№?[ \\t]*\\d+\\p{L}?(?:[/\\-]\\d+\\p{L}?)?`), L.addr],
    ['region'],
    // ---- names: most specific first; Title Case and CAPS
    ['fio', rx(`(${NB}${KEY}${KEY_SEP})${KEY_VALUE}`), '$1' + L.fio],
    ['fio', rx(`${NB}(?:${WX}${S}+){0,2}${KZ_PATR}(?:${S}+${WX})?${NA}`), L.fio],
    ['fio', rx(`${NB}(?:${WX}${S}+){0,2}${CW_KZ_PATR}(?:${S}+${WX})?${NA}`), L.fio],
    ['fio', rx(`${NB}(?:${WX}${S}+){0,2}${RU_PATR}(?:${S}+${WX})?${NA}`), L.fio],
    ['fio', rx(`${NB}(?:${WX}${S}+){0,2}${CW_RU_PATR}(?:${S}+${WX})?${NA}`), L.fio],
    ['fio', rx(`${NB}${WX}${S}+${INI}(?:${S}?${INI})?`), L.fio],
    ['fio', rx(`${NB}${INI}${S}?(?:${INI}${S}?)?${WX}${NA}`), L.fio],
    ['fio', rx(`${NB}(?:${NAME}${S}+${NWX}|${NWX}${S}+${NAME})(?:${S}+${NWX})?${NA}`), L.fio],
    ['fio', rx(`${NB}(?:${NAME_UP}${S}+${CWX}|${CWX}${S}+${NAME_UP})(?:${S}+${CWX})?${NA}`), L.fio],
    ['fio', rx(`${NB}(?:(?:${CWN}${S}+)?${CW_SURNAME}(?:${S}+${CWN}){1,2}|${CWN}${S}+${CW_SURNAME}(?:${S}+${CWN})?)${NA}`), L.fio],
    ['fio', rx(`${NB}${NWX}(?:${S}+${NWX}){1,2}${NA}`), L.fio],
    ['fio', rx(`${NB}${NAME}${NA}`), L.fio],
    ['fio', rx(`${NB}${NAME_UP}${NA}`), L.fio],
  ];
  const COLLAPSE = [L.addr, L.fio].map((lbl) => [rx(`${esc(lbl)}(?:[ \\t,]+${esc(lbl)})+`), lbl]);
  const ADDR_NUMBERS = rx(`${esc(L.addr)}(?:[ \\t]*,[ \\t]*\\d{1,4}\\p{L}?(?:[/\\-]\\d{1,4})?(?=[ \\t]*(?:[,.;)\\n]|$)))+`);
  const LABEL_RX = /\[(?:ИИН_СКРЫТО|ТЕЛЕФОН_СКРЫТО|EMAIL_СКРЫТО|НОМЕР_ОБРАЩЕНИЯ|АДРЕС_СКРЫТО|ФИО_СКРЫТО|ДАТА_РОЖДЕНИЯ_СКРЫТА|КОД_ДОКУМЕНТА_СКРЫТ|СКРЫТО)\]/g;

  /* The user's own name («Ваше ФИО»): every word of 3+ letters with its case ending cut off
     (last 2–3 letters), matched case-insensitively in any form, plus all initials variants:
     Фамилия И.О. · Фамилия И. · И.О. Фамилия · И. Фамилия. Only matches that start with a
     capital letter count, so ordinary words sharing the stem («серия», «динамика») survive. */
  function ownNameRules(fullName) {
    const words = (fullName || '').trim().split(/\s+/).map((w) => w.replace(/[^\p{L}-]/gu, '')).filter((w) => w.length >= 3);
    if (!words.length) return [];
    const stem = (w) => w.slice(0, w.length - (w.length >= 8 ? 3 : w.length >= 5 ? 2 : w.length === 4 ? 1 : 0));
    const word = (w) => `${esc(stem(w))}\\p{L}{0,6}`;
    const ini = (w) => `${esc(w[0].toUpperCase())}\\.`;
    const [sur, name, patr] = words;
    const out = [];
    if (name) {
      const io = patr ? `${ini(name)}${S}?(?:${ini(patr)})?` : ini(name);
      out.push(`${word(sur)}${S}+${io}`, `${io}${S}?${word(sur)}`);
    }
    for (const w of words) out.push(word(w));
    return out.map((src) => rx(`${NB}(?:${src})${NA}`, 'giu'));
  }

  function clean(text, ownName) {
    const counts = { iin: 0, phone: 0, email: 0, case: 0, addr: 0, fio: 0, dob: 0, doc: 0 };
    let t = text || '';
    for (const r of ownNameRules(ownName)) {
      t = t.replace(r, (m) => {
        if (m[0] !== m[0].toUpperCase() || m[0] === m[0].toLowerCase()) return m; // must start with a capital
        counts.fio++;
        return L.fio;
      });
    }
    for (const [key, re, label] of RULES) {
      if (key === 'number_sign') {
        t = t.replace(NUMBER_SIGN, (m, num, offset, str) => {
          if (LAW_NUMBER.test(num) || NUM_EXCEPT_BEFORE.test(str.slice(Math.max(0, offset - 40), offset))) return m;
          counts.case++;
          return L.case;
        });
      } else if (key === 'anchored') {
        t = anchoredAddresses(t, counts);
      } else if (key === 'wrapped') {
        t = joinWrappedAddresses(t, counts);
      } else if (key === 'chains') {
        t = addressChains(t, counts);
      } else if (key === 'region') {
        t = t.replace(REGION, (m, offset, str) => {
          if (BODY_BEFORE.test(str.slice(Math.max(0, offset - 80), offset))) return m;
          counts.addr++;
          return L.addr;
        });
      } else {
        t = t.replace(re, (...args) => {
          counts[key]++;
          return label.startsWith('$1') ? args[1] + label.slice(2) : label;
        });
      }
    }
    for (let pass = 0; pass < 2; pass++) {
      t = t.replace(ADDR_NUMBERS, L.addr);
      for (const [re, lbl] of COLLAPSE) t = t.replace(re, lbl);
    }
    const total = Object.values(counts).reduce((a, b) => a + b, 0);
    return { text: t, counts, total };
  }

  function describe(c) {
    const names = t('pii.names');
    return Object.entries(c).filter(([, n]) => n).map(([k, n]) => `${names[k]} — ${n}`).join(', ');
  }

  // Cleaned text as DOM nodes, with the replaced fragments highlighted. The stored tokens stay
  // the same in every language; only their on-screen label is translated.
  function highlight(text) {
    const nodes = [];
    let last = 0;
    for (const m of text.matchAll(LABEL_RX)) {
      if (m.index > last) nodes.push(document.createTextNode(text.slice(last, m.index)));
      nodes.push(h('mark', { title: m[0] }, piiLabel(m[0])));
      last = m.index + m[0].length;
    }
    if (last < text.length) nodes.push(document.createTextNode(text.slice(last)));
    return nodes;
  }
  return { clean, describe, highlight };
})();

/* ================================================================ legal dialogs */
function openDoc(name) {
  const dlg = $('#doc-' + name);
  if (!dlg) return;
  $$('dialog[open]').forEach((d) => d !== dlg && d.close());
  if (!dlg.open) dlg.showModal();
  dlg.scrollTop = 0;
}
document.addEventListener('click', (e) => {
  const a = e.target.closest('[data-doc]');
  if (!a) return;
  e.preventDefault();      // links sit inside <label>: do not toggle the checkbox
  e.stopPropagation();
  openDoc(a.dataset.doc);
});
$$('dialog.doc').forEach((d) => d.addEventListener('click', (e) => { if (e.target === d) d.close(); }));
// footer «site sections»: real /arnur … links for crawlers; inside the app a plain click opens the section in place
document.addEventListener('click', (e) => {
  const a = e.target.closest('a[data-route]');
  if (!a || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
  e.preventDefault();
  location.hash = '#' + a.dataset.route;
});

/* ================================================================ router */
const VIEWS = ['home', 'lawyer', 'feed', 'sos', 'arnur', 'support', 'me', 'account'];
const ARNUR_POST_RE = /^arnur-post-(\d{1,9})$/;          // share links: #arnur-post-{id}
let authKnown = false;      // /api/me answered at least once
const VICTORY_RE = /^victory-(\d{1,9})$/;                // /victories/{id}: the feed, scrolled to that story
let routedKey = null;
function route() {
  const hash = routeKey();
  routedKey = hash;
  if (seoPage() && seoPage().dataset.route !== hash) seoDone();   // the user went to another section
  if (ARNUR_POST_RE.test(hash)) { syncUrl(hash); showView('arnur'); return; }
  if (VICTORY_RE.test(hash)) { syncUrl(hash); showView('feed'); return; }
  if (hash === 'sos' || SOS_ROUTE_RE.test(hash)) { syncUrl(hash); sosRoute = parseSosRoute(hash); showView('sos'); return; }
  if (hash === 'me') {
    if (!authKnown) return;                                   // decided after loadMe()
    if (!(user && user.is_admin)) { location.replace('#lawyer'); return; }
  }
  if (hash === 'privacy' || hash === 'terms') {
    openDoc(hash);
    history.replaceState(null, '', location.pathname + location.search);
    if (!$$('.view').some((v) => !v.hidden)) showView(defaultView() === 'home' ? 'home' : 'lawyer');
    return;
  }
  const key = VIEWS.includes(hash) ? hash : defaultView();
  syncUrl(key);
  showView(key === 'home' && !modernUi() ? 'lawyer' : key);
}
function showView(v) {
  for (const name of VIEWS) $('#view-' + name).hidden = name !== v;
  $$('.tabs a, .bottombar a').forEach((a) => {
    const on = a.dataset.view === v;
    a.classList.toggle('active', on);
    if (on) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
  });
  $('#nav-more').classList.toggle('active', !$$('.bottombar a').some((a) => a.dataset.view === v));
  setNavOpen(false);
  applySleep();                                    // during sleep mode only SOS / account stay open
  if (v === 'home') { renderCatalog(); loadHub(); }
  document.title = v === 'home' ? t('hub.docTitle') : PAGE_TITLE;
  if (v === 'feed') loadFeed();
  if (v === 'sos') { showSos(); return; }        // keeps / restores its own scroll position
  if (v === 'arnur') loadArnur();
  if (v === 'me') loadAdmin();
  if (v === 'account') loadCabinet();
  window.scrollTo({ top: 0 });
}
window.addEventListener('hashchange', route);

/* ---- the hub: short figures from the public lists (no extra server endpoint): the lists come in pages of 30 (SOS)
   and up to 100 (victories), so a full page reads «30+» / «100+»; refreshed at most once a minute */
let hubAt = 0;

/* ---- the project catalogue of the hub: ONE registry. A new project = one more object here (+ its i18n keys):
   type web | app | docs (the filters), href (+ route for the clean addresses), soon = not released yet,
   wip = a module switch of the server (the «under revision» badge follows /api/status). No markup, no CSS changes. */
const PROJECTS = [
  { id: 'appk', type: 'web', icon: '⚖️', tone: 'appk', title: 'hub.p.appk.t', text: 'hub.p.appk.d', href: '#lawyer' },
  { id: 'sos', type: 'web', icon: '🐾', tone: 'sos', title: 'nav.sos', text: 'hub.p.sos.d', href: '#sos', wip: 'sos' },
  { id: 'wins', type: 'web', icon: '🏆', tone: 'wins', title: 'nav.feed', text: 'hub.p.wins.d', href: '/victories', route: 'feed' },
  { id: 'arnur', type: 'docs', icon: '📜', tone: 'arnur', title: 'nav.arnur', text: 'hub.p.arnur.d', href: '/arnur', route: 'arnur' },
  { id: 'kai', type: 'app', icon: '📱', tone: 'apps', name: 'K-Ai APPK', text: 'hub.p.kai.d', href: '/kai/appk/', soon: true },
  { id: 'kchat', type: 'app', icon: '📡', tone: 'apps', name: 'K-Chat v6.0.1', text: 'hub.p.kchat.d', href: '/kchat/', soon: true },
];
let hubFilter = 'all';
function renderCatalog() {
  const query = $('#hub-search').value.trim().toLowerCase();
  const cards = PROJECTS
    .map((p) => ({ ...p, label: p.name || t(p.title), desc: t(p.text) }))
    .filter((p) => (hubFilter === 'all' || p.type === hubFilter)
      && (!query || (p.label + ' ' + p.desc).toLowerCase().includes(query)))
    .map((p) => h('a', { class: `proj-card tone-${p.tone}`, href: p.href, 'data-route': p.route || null, 'data-project': p.id },
      h('span', { class: 'proj-top' },
        h('span', { class: 'proj-ico', 'aria-hidden': 'true' }, p.icon),
        h('span', { class: 'proj-badges' },
          h('span', { class: 'proj-type' }, t('hub.t.' + p.type)),
          p.soon ? h('span', { class: 'proj-soon' }, t('hub.soon')) : null,
          p.wip ? h('span', { class: 'wip-badge', 'data-wip': p.wip, hidden: p.wip === 'sos' && !sosOff ? '' : null }, t('wip.badge')) : null)),
      h('b', { class: 'proj-title' }, p.label),
      h('span', { class: 'proj-desc' }, p.desc),
      h('span', { class: 'proj-go' }, t(p.soon ? 'hub.more' : 'hub.open'))));
  $('#hub-projects').replaceChildren(...cards);
  $('#hub-empty').hidden = cards.length > 0;
}
document.addEventListener('click', (e) => {
  const f = e.target.closest('[data-hub-filter]');
  if (!f) return;
  hubFilter = f.dataset.hubFilter;
  $$('[data-hub-filter]').forEach((b) => { const on = b === f; b.classList.toggle('active', on); b.setAttribute('aria-pressed', String(on)); });
  renderCatalog();
});
$('#hub-search').addEventListener('input', renderCatalog);
/* «All projects ↓» / «Our principles»: scroll inside the hub — the address (the router's hash) stays as it is */
document.addEventListener('click', (e) => {
  const a = e.target.closest('a[data-scroll]');
  if (!a || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
  e.preventDefault();
  const target = document.getElementById(a.dataset.scroll);
  const calm = matchMedia('(prefers-reduced-motion: reduce)').matches;
  target.scrollIntoView({ behavior: calm ? 'auto' : 'smooth', block: 'start' });
  const head = target.querySelector('h2[tabindex]');
  if (head) head.focus({ preventScroll: true });
});
const hubCount = (n, cap) => (n >= cap ? `${cap}+` : fmtNum(n));
async function loadHub() {
  if (Date.now() - hubAt < 60000) return;
  hubAt = Date.now();
  const safe = (p) => api(p).catch(() => ({ ok: false }));
  const [act, rep, vic, arn] = await Promise.all([safe('sos?view=active'), safe('sos?view=reports'),
    safe('victories?limit=100'), safe('arnur?lang=' + encodeURIComponent(LANG))]);
  const list = (r) => (r.ok && Array.isArray(r.data) ? r.data : null);
  $('#hub-n-sos').textContent = list(act) ? hubCount(list(act).length, SOS_PAGE) : '—';
  $('#hub-n-saved').textContent = list(rep) ? hubCount(list(rep).length, SOS_PAGE) : '—';
  $('#hub-n-wins').textContent = list(vic) ? hubCount(list(vic).length, 100) : '—';
  $('#hub-arnur').textContent = list(arn) ? fmtNum(list(arn).length) : '—';
}

/* ---- the menu (look «modern»): ☰ in the header — on a wide screen full menu <-> strip of icons (remembered),
   on a tablet it opens over the page; «More» in the bottom bar of a phone opens the whole menu as a sheet */
const wideNav = () => matchMedia('(min-width: 1100px)').matches;
function setNavOpen(open) {
  document.documentElement.classList.toggle('nav-open', open);
  $('#nav-scrim').hidden = !open;
  $('#nav-more').setAttribute('aria-expanded', String(open));
  $('#nav-burger').setAttribute('aria-expanded', String(open || (wideNav() && document.documentElement.dataset.nav !== 'rail')));
}
function renderNavRail() {
  const rail = document.documentElement.dataset.nav === 'rail';
  const b = $('#nav-collapse');
  b.dataset.i18nAria = rail ? 'nav.expand' : 'nav.collapse';
  b.setAttribute('aria-label', t(b.dataset.i18nAria));
  b.title = t(b.dataset.i18nAria);
  b.setAttribute('aria-pressed', String(rail));
  $('#nav-burger').setAttribute('aria-expanded', String(wideNav() && !rail));
}
$('#nav-burger').addEventListener('click', () => {
  if (wideNav() && window.KhalenUI) { window.KhalenUI.setNav(document.documentElement.dataset.nav !== 'rail'); renderNavRail(); }
  else setNavOpen(!document.documentElement.classList.contains('nav-open'));
});
$('#nav-collapse').addEventListener('click', () => {
  if (!window.KhalenUI) return;
  window.KhalenUI.setNav(document.documentElement.dataset.nav !== 'rail');
  renderNavRail();
});
$('#nav-more').addEventListener('click', () => setNavOpen(!document.documentElement.classList.contains('nav-open')));
$('#nav-scrim').addEventListener('click', () => setNavOpen(false));
$('.skip-link').addEventListener('click', (e) => {
  e.preventDefault();
  const main = document.querySelector('main');
  main.setAttribute('tabindex', '-1');
  main.focus();
});
$('#sidenav').addEventListener('click', (e) => { if (e.target.closest('a')) setNavOpen(false); });
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && document.documentElement.classList.contains('nav-open')) { setNavOpen(false); $('#nav-burger').focus(); }
});
// back / forward between clean addresses (no hash involved, so no hashchange)
window.addEventListener('popstate', () => setTimeout(() => { if ((routeKey() || 'lawyer') !== (routedKey || 'lawyer')) route(); }, 0));

/* Khalen K ecosystem showcase (home): «Открыть в браузере» scrolls to the K-Ai APPK form below (or to the
   sign-in plate while the analyzer is locked) without changing the address, so the router is not involved. */
$('#eco-open-web').addEventListener('click', () => {
  const lock = $('#law-lock');
  const target = lock && !lock.hidden ? lock : $('#law-wizard');
  if (target) target.scrollIntoView({ behavior: 'smooth', block: 'start' });
});

/* ================================================================ auth & profile */
let user = null;
let authMode = 'login';

function updateAuthButton() {
  $('#auth-submit').disabled = authMode === 'register' && !$('#reg-consent').checked;
}
function setAuthMode(m) {
  authMode = m;
  $$('#auth .seg button').forEach((b) => b.classList.toggle('active', b.dataset.mode === m));
  $('#auth-submit').textContent = t(m === 'login' ? 'auth.submitLogin' : 'auth.submitRegister');
  $('#password').autocomplete = m === 'login' ? 'current-password' : 'new-password';
  // sign-in: the username OR the confirmed e-mail; sign-up: a username (a pseudonym) only
  const user = $('#username'), label = $('#username-label');
  label.dataset.i18n = m === 'login' ? 'auth.loginOrEmail' : 'auth.login';
  label.textContent = t(label.dataset.i18n);
  user.dataset.i18nPh = m === 'login' ? 'auth.loginOrEmailPh' : 'auth.loginPh';
  user.placeholder = t(user.dataset.i18nPh);
  user.maxLength = m === 'login' ? 254 : 32;
  $('#register-extra').hidden = m === 'login';
  $('#forgot-open').hidden = m !== 'login';
  $('#auth-msg').textContent = '';
  updateAuthButton();
}

function renderUser() {
  applySleep();                                    // sign-in / sign-out may open or close the stub
  renderGate();
  renderLawyerLock();
  if (typeof renderSosFeed === 'function' && sosLoaded) renderSosFeed();   // «close» buttons / volunteer hint
  // an open alert page: sign-in / sign-out changes the contact and the «close» button — ask the server again
  if (authKnown && !$('#view-sos').hidden && !$('#sos-detail').hidden && sosDetail) loadSosDetail(sosRoute);
  $('#auth').hidden = !!user;
  $('#profile').hidden = !user;
  $('#nav-account').textContent = t(user ? 'nav.profile' : 'nav.signin');
  $('#nav-me').hidden = !(user && user.is_admin);
  if (!(user && user.is_admin) && !$('#view-me').hidden) location.replace('#lawyer');
  $('#share-guest').hidden = !!user;
  $('#share-form').hidden = !user;
  $('#sos-new-guest').hidden = !!user;
  $('#sos-form').hidden = !user;
  applyModules();
  $('#cabinet').hidden = !user;
  if (typeof renderSupportBadge === 'function') renderSupportBadge();
  syncAppBridge();                                 // personal Android app: sign-in / sign-out of khalen
  if (!user) { cabDocs = null; cabSos = null; cabinetDirty = true; }
  else if (!$('#view-account').hidden && cabinetDirty) loadCabinet();
  if (!user) { $('#nick-form').hidden = true; return; }
  $('#p-name').textContent = user.username;
  $('#p-id').textContent = user.id;
  $('#p-used').textContent = user.daily_requests_used;
  $('#p-created').textContent = fmtDateTime(user.created_at);
  $('#p-consent').textContent = user.consent_given_at
    ? `${user.consent_version}, ${fmtDateTime(user.consent_given_at)}`
    : t('p.consentNone');
  $('#p-method').textContent = t(user.auth_method === 'google' ? 'p.methodGoogle' : 'p.methodPassword');
  $('#reconsent').hidden = true;                   // replaced by the global compliance-gate banner on top
  renderVerify();
  $('#nick-hint').textContent = t('p.nickHint') + (user.auth_method === 'password' ? t('p.nickHintPw') : '');
  $('#nick-tip').hidden = !(user.auth_method === 'google' && user.username.startsWith('citizen_') && !nickTipDismissed());
  $('#nick-edit').hidden = !!user.is_admin;          // the administrator's nickname is fixed
  if (user.is_admin) $('#nick-form').hidden = true;
  // the administrator account can never be deleted (the server answers 403 «admin_delete_forbidden»):
  // no «Delete account» block for it — an information note instead
  const protectedAcc = isProtectedAccount(user);
  $('#danger-zone').hidden = protectedAcc;
  $('#admin-protected').hidden = !protectedAcc;
}

function isProtectedAccount(u) {
  return !!(u && (u.delete_protected || u.is_admin || String(u.username || '').trim().toLowerCase() === 'khalen'));
}

/* ---- nickname: PATCH /api/me/username. The session (JWT) holds only the user id, so the new
   nickname shows up at once and after any reload without re-login. */
const NICK_TIP_KEY = () => `khalen_nick_tip_dismissed_${user && user.id}`;
function nickTipDismissed() {
  try { return localStorage.getItem(NICK_TIP_KEY()) === '1'; } catch (_) { return false; }
}
async function saveNickname(value, msgEl) {
  msgEl.className = 'msg';
  msgEl.textContent = '';
  const nick = value.trim().replace(/\s+/g, ' ');
  if (nick.length < 3) { msgEl.textContent = t('p.nickShort'); return false; }
  try {
    const r = await postJson('me/username', { username: nick }, 'PATCH');
    if (!r.ok) { msgEl.textContent = r.status === 401 ? t('err.session') : apiError(r); return false; }
    user = r.data;
    renderUser();
    toast(t('p.nickSaved', { nick: user.username }));
    return true;
  } catch (_) {
    msgEl.textContent = t('err.network');
    return false;
  }
}
function toggleNickForm(open) {
  $('#nick-form').hidden = !open;
  $('#nick-edit').setAttribute('aria-expanded', String(open));
  $('#nick-msg').textContent = '';
  if (open) { $('#nick-input').value = user ? user.username : ''; $('#nick-input').focus(); }
  if (open) $('#nick-tip').hidden = true;          // one nickname field at a time
  else if (user) renderUser();                     // brings the Google tip back if it applies
}
$('#nick-edit').addEventListener('click', () => toggleNickForm($('#nick-form').hidden));
$('#nick-cancel').addEventListener('click', () => toggleNickForm(false));
$('#nick-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  if (await saveNickname($('#nick-input').value, $('#nick-msg'))) toggleNickForm(false);
});
$('#nick-tip-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  if (await saveNickname($('#nick-tip-input').value, $('#nick-tip-msg'))) $('#nick-tip-input').value = '';
});
$('#nick-tip-dismiss').addEventListener('click', () => {
  try { localStorage.setItem(NICK_TIP_KEY(), '1'); } catch (_) { /* private mode: just hide */ }
  $('#nick-tip').hidden = true;
});

/* ---- Google sign-in: the button is a plain link to /api/auth/google; the backend redirects
   back to /?auth=<result>#account. Only that short result code travels in the URL. */
const OAUTH_KIND = { google_ok: 'ok', google_new: 'ok', google_cancelled: 'err', google_state: 'err', google_error: 'err', google_unavailable: 'err', google_banned: 'err' };
let oauthError = null;          // kept so the message can be re-rendered in another language
function handleOAuthResult() {
  const params = new URLSearchParams(location.search);
  let code = params.get('auth');
  if (!code) return;
  params.delete('auth');
  const qs = params.toString();
  history.replaceState(null, '', location.pathname + (qs ? '?' + qs : '') + location.hash);
  if (!(code in OAUTH_KIND)) code = 'google_error';
  if (OAUTH_KIND[code] === 'ok') { toast(t('oauth.' + code)); return; }
  oauthError = code;
  renderOAuthError();
}
function renderOAuthError() {
  const msg = $('#oauth-msg');
  msg.hidden = !oauthError;
  msg.textContent = oauthError ? t('oauth.' + oauthError) : '';
}
async function loadProviders() {
  const r = await api('auth/providers');
  $('#google-block').hidden = !(r.ok && r.data.google);
}

async function loadMe() {
  const r = await api('me');
  user = r.ok ? r.data : null;
  renderUser();
  if (r.status === 403 && r.data && r.data.code === 'account_banned') $('#auth-msg').textContent = r.data.detail;
  if (!authKnown) { authKnown = true; applySleep(); if (location.hash === '#me') route(); }
}

/* ================================================================ anonymous statistics
   One beacon per page load and per AI-analysis run. Nothing about the text or the visitor is
   sent; the server derives a same-day visitor hash and never stores the IP. «Do not track» and
   Global Privacy Control are respected, and the administrator is never counted. */
function track(event) {
  if (navigator.globalPrivacyControl || navigator.doNotTrack === '1') return;
  fetch('/api/analytics/hit', {
    method: 'POST', credentials: 'same-origin', keepalive: true,
    headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ event }),
  }).catch(() => {});
}

/* ================================================================ ME (administrator) */
const STAT_KEYS = ['unique_visitors', 'page_views', 'ai_analyses', 'registrations', 'victories_posted'];
const fmtNum = (n) => Number(n || 0).toLocaleString(locale());
const fmtDay = (iso) => { const d = new Date(iso + 'T00:00:00'); return `${pad2(d.getDate())}.${pad2(d.getMonth() + 1)}, ${d.toLocaleDateString(locale(), { weekday: 'short' })}`; };
/* ME tables. Every cell gets data-label = its column header, so on a narrow screen (CSS, <= 900 px) each row becomes
   a small card «header: value» instead of a table with a horizontal scroll; a column without a header holds the buttons.
   Number cells get the class «num» (right-aligned, tabular figures on a wide screen). */
function table(el, head, rows) {
  const list = Array.isArray(rows) ? rows : [rows];
  for (const tr of list) {
    if (!(tr instanceof Element)) continue;
    [...tr.children].forEach((td, i) => {
      if (td.tagName !== 'TD' || td.hasAttribute('colspan')) return;
      const label = head[i];
      if (label) td.dataset.label = label;
      else td.classList.add('cell-actions');
      if (/^[\d\s\u00a0.,%+−-]+$/.test(td.textContent.trim()) && td.textContent.trim()) td.classList.add('num');
    });
  }
  el.classList.add('rtable');
  el.replaceChildren(
    h('thead', null, h('tr', null, head.map((c) => h('th', { scope: 'col' }, c)))),
    h('tbody', null, list.length ? list : h('tr', null, h('td', { colspan: String(head.length), class: 'muted' }, t('me.noData')))),
  );
}

/* ME screens: the overview and one full-width screen per heavy module (#view-me[data-me-screen], CSS shows the
   matching .me-part blocks). The section navigator and the bar mirror the unread badges of the modules. */
function meScreen(name) {
  $('#view-me').dataset.meScreen = name;
  $$('.me-tabs [data-me-go]').forEach((b) => {
    const on = b.dataset.meGo === name;
    b.classList.toggle('active', on);
    if (on) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current');
  });
  window.scrollTo({ top: 0 });
}
document.addEventListener('click', (e) => {
  const b = e.target.closest('[data-me-go]');
  if (b) meScreen(b.dataset.meGo);
});
function mirrorMeBadges() {
  for (const el of $$('[data-badge-of]')) {
    const n = el.dataset.badgeOf.split(' ').map((id) => document.getElementById(id))
      .filter((x) => x && !x.hidden).reduce((sum, x) => sum + (parseInt(x.textContent, 10) || 0), 0);
    el.hidden = n === 0;
    el.textContent = n ? String(n) : '';
  }
}
{
  const watch = new MutationObserver(mirrorMeBadges);
  for (const id of ['spam-badge', 'mod-badge', 'support-admin-badge']) {
    const el = document.getElementById(id);
    if (el) watch.observe(el, { attributes: true, attributeFilter: ['hidden'], childList: true, characterData: true, subtree: true });
  }
}

async function loadAdmin() {
  if (!(user && user.is_admin)) return;
  const msg = $('#admin-msg');
  msg.textContent = '';
  $('#admin-refresh').disabled = true;
  try {
    const [s, v] = await Promise.all([api('admin/stats'), api('admin/victories')]);
    if (!s.ok || !v.ok) { msg.textContent = apiError([s, v].find((x) => !x.ok)); return; }
    const st = s.data;
    const period = (title, data) => h('article', { class: 'stat-card' },
      h('h3', null, title),
      h('dl', null, STAT_KEYS.flatMap((k) => [h('dt', null, t('me.m.' + k)), h('dd', null, fmtNum(data[k]))])));
    $('#admin-cards').replaceChildren(
      period(t('me.today'), st.today),
      period(t('me.last7'), st.last7),
      period(t('me.all'), st.all_time),
      h('article', { class: 'stat-card accent' },
        h('h3', null, t('me.now')),
        h('dl', null,
          h('dt', null, t('me.usersTotal')), h('dd', null, fmtNum(st.users_total)),
          h('dt', null, t('me.storiesTotal')), h('dd', null, fmtNum(st.victories_total)))),
    );
    table($('#admin-days'), [t('me.col.date'), t('me.col.unique'), t('me.col.views'), t('me.col.ai'), t('me.col.reg'), t('me.col.wins')],
      st.days.map((d) => h('tr', null, h('td', null, fmtDay(d.date)), h('td', null, fmtNum(d.unique_visitors)),
        h('td', null, fmtNum(d.page_views)), h('td', null, fmtNum(d.ai_analyses)),
        h('td', null, fmtNum(d.registrations)), h('td', null, fmtNum(d.victories_posted)))));
    // the account list itself lives in the «Manage accounts» window (server-side pages) — here only the summary
    $('#acc-sum-all').textContent = fmtNum(st.users_total);
    $('#acc-sum-active').textContent = fmtNum(st.users_total - (st.users_banned || 0));
    $('#acc-sum-banned').textContent = fmtNum(st.users_banned || 0);
    badge($('#spam-badge'), st.spam_alerts_unread || 0);
    badge($('#mod-badge'), st.moderation_pending || 0);
    loadSpamAlerts();
    loadModQueue();
    table($('#admin-victories'), ['ID', t('me.col.title'), t('me.col.author'), t('me.col.date'), ''],
      v.data.map((x) => h('tr', null, h('td', null, x.id),
        h('td', null, x.title || '—', x.is_demo ? h('span', { class: 'tag demo' }, t('feed.demo')) : null),
        h('td', null, x.author || '—'), h('td', null, fmtDate(new Date(x.created_at))),
        h('td', null, h('button', { class: 'btn small danger-inline', type: 'button', onclick: () => deleteVictory(x) }, t('me.delete'))))));
    $('#admin-updated').textContent = t('me.updated', { t: fmtDateTime(st.generated_at) });
    loadSosAdmin();
    loadArnurAdmin();
    loadSupportAdmin();
  } catch (_) {
    msg.textContent = t('err.network');
  } finally {
    $('#admin-refresh').disabled = false;
  }
}
async function deleteVictory(x) {
  if (!confirm(t('me.deleteConfirm', { id: x.id, title: x.title || t('me.noTitle') }))) return;
  const r = await api(`admin/victories/${x.id}`, { method: 'DELETE' });
  if (!r.ok) { toast(apiError(r)); return; }
  toast(t('me.deleted'));
  loadAdmin();
}
$('#admin-refresh').addEventListener('click', loadAdmin);

/* ---- AI anti-spam in «ME»: the alert log (25 per page) and the premoderation queue */
function badge(el, n) {
  el.hidden = !n;
  el.textContent = n ? fmtNum(n) : '';
}
const spam = { page: 1, pages: 1, unread: 0 };
const SPAM_SOURCE = { ai: 'spam.srcAi', heuristic: 'spam.srcHeur', recheck: 'spam.srcRecheck' };
function spamRow(x) {
  const who = x.user_id
    ? h('button', { class: 'link-btn', type: 'button', onclick: () => accOpenSearch(x.user_id) },
      `#${x.user_id} · ${x.username || '—'}`)
    : h('span', { class: 'muted' }, t('spam.deleted'));
  return h('li', { class: 'spam-row' + (x.is_read ? '' : ' unread') },
    h('div', { class: 'acc-main' },
      h('span', { class: 'tag live' }, t(x.module === 'sos' ? 'spam.modSos' : 'spam.modVict')),
      who,
      x.is_banned ? h('span', { class: 'acc-status banned' }, t('me.accStatusBanned')) : null,
      h('span', { class: 'acc-status' }, t('mod.cat.' + x.category))),
    h('div', { class: 'acc-meta muted small' }, `${fmtDateTime(x.created_at)} · ${t(SPAM_SOURCE[x.source] || 'spam.srcAi')}`),
    x.reason ? h('p', { class: 'acc-reason' }, t('spam.reason', { r: x.reason })) : null,
    x.snippet ? h('blockquote', { class: 'spam-snippet', title: x.snippet.length > 180 ? x.snippet : null },
      x.snippet.length > 180 ? x.snippet.slice(0, 180).trimEnd() + '…' : x.snippet) : null,
    x.is_read ? null : h('div', { class: 'acc-actions' },
      h('button', { class: 'btn small ghost', type: 'button', onclick: () => spamRead([x.id]) }, t('spam.markRead'))));
}
async function loadSpamAlerts() {
  if (!(user && user.is_admin)) return;
  const r = await api(`admin/spam-alerts?page=${spam.page}&unread=${spam.unread}`).catch(() => null);
  if (!r || !r.ok) { $('#spam-msg').textContent = r ? apiError(r) : t('err.network'); return; }
  const d = r.data;
  spam.page = d.page;
  spam.pages = d.pages;
  $('#spam-msg').textContent = '';
  $('#spam-list').replaceChildren(...d.items.map(spamRow));
  $('#spam-empty').hidden = d.items.length > 0;
  badge($('#spam-badge'), d.unread);
  $('#spam-page').textContent = t('me.accPage', { p: d.page, n: d.pages });
  $('#spam-prev').disabled = d.page <= 1;
  $('#spam-next').disabled = d.page >= d.pages;
}
async function spamRead(ids) {
  const r = await postJson('admin/spam-alerts/read', { ids }).catch(() => null);
  if (!r || !r.ok) { $('#spam-msg').textContent = r ? apiError(r) : t('err.network'); return; }
  loadSpamAlerts();
}
$$('#spam-admin .spam-filter button').forEach((b) => b.addEventListener('click', () => {
  spam.unread = Number(b.dataset.unread);
  spam.page = 1;
  $$('#spam-admin .spam-filter button').forEach((x) => x.classList.toggle('active', x === b));
  loadSpamAlerts();
}));
$('#spam-read-all').addEventListener('click', () => spamRead(null));
$('#spam-prev').addEventListener('click', () => { if (spam.page > 1) { spam.page -= 1; loadSpamAlerts(); } });
$('#spam-next').addEventListener('click', () => { if (spam.page < spam.pages) { spam.page += 1; loadSpamAlerts(); } });

function modRow(module, x) {
  const text = module === 'sos'
    ? `${x.landmark} — ${x.description}`
    : `${x.title}\n${t('feed.before')}: ${x.before}\n${t('feed.after')}: ${x.after}`;
  const state = module === 'sos'
    ? t(x.moderation === 'hidden' ? 'modq.hidden' : (x.checking ? 'modq.checking' : 'modq.pending'))
    : t('modq.pending');
  return h('li', { class: 'spam-row' + (x.moderation === 'hidden' ? ' unread' : '') },
    h('div', { class: 'acc-main' },
      h('span', { class: 'tag live' }, t(module === 'sos' ? 'spam.modSos' : 'spam.modVict')),
      h('span', { class: 'acc-id' }, '#' + x.id),
      x.user_id ? h('button', { class: 'link-btn', type: 'button', onclick: () => accOpenSearch(x.user_id) },
        `#${x.user_id} · ${x.username || '—'}`) : null,
      h('span', { class: 'acc-status' }, state)),
    h('div', { class: 'acc-meta muted small' }, fmtDateTime(x.created_at)),
    h('blockquote', { class: 'spam-snippet' }, text),
    h('div', { class: 'acc-actions btn-row' },
      h('button', { class: 'btn small primary', type: 'button', onclick: () => modDecide(module, x.id, 'approve') }, t('modq.approve')),
      h('button', { class: 'btn small danger-inline', type: 'button', onclick: () => modDecide(module, x.id, 'reject') }, t('modq.reject'))));
}
async function loadModQueue() {
  if (!(user && user.is_admin)) return;
  const r = await api('admin/moderation').catch(() => null);
  if (!r || !r.ok) { $('#mod-msg').textContent = r ? apiError(r) : t('err.network'); return; }
  const rows = [...r.data.sos.map((x) => modRow('sos', x)), ...r.data.victories.map((x) => modRow('victories', x))];
  $('#mod-msg').textContent = '';
  $('#mod-list').replaceChildren(...rows);
  $('#mod-empty').hidden = rows.length > 0;
  badge($('#mod-badge'), rows.length);
}
async function modDecide(module, id, decision) {
  if (decision === 'reject' && !confirm(t(module === 'sos' ? 'modq.rejectSos' : 'modq.rejectVict', { id }))) return;
  const r = await postJson(`admin/moderation/${module}/${id}/${decision}`, {}).catch(() => null);
  if (!r || !r.ok) { $('#mod-msg').textContent = r ? apiError(r) : t('err.network'); return; }
  toast(t(decision === 'approve' ? 'modq.approved' : 'modq.rejected', { id }));
  loadModQueue();
}

/* ---- «Manage accounts» window: ONE server page at a time (≤ 25 rows), search by nickname / ID, a status filter,
   blocking with a reason (anonymised on the server) and unblocking. Nothing is rendered on the «ME» page itself. */
const acc = { page: 1, pages: 1, q: '', status: 'all', busy: false, target: null };
let accSearchTimer = null;
const ACC_CHANNEL = { email: 'Email', telegram: 'Telegram', google: 'Google' };
function accRow(x) {
  const status = x.is_banned
    ? h('span', { class: 'acc-status banned' }, t('me.accStatusBanned'))
    : h('span', { class: 'acc-status active' }, t('me.accStatusActive'));
  const action = x.protected ? null : x.is_banned
    ? h('button', { class: 'btn small ghost', type: 'button', onclick: () => accUnban(x) }, t('me.accUnban'))
    : h('button', { class: 'btn small danger-inline', type: 'button', onclick: () => accBanOpen(x) }, t('me.accBan'));
  const history = (x.actions || []).length
    ? h('details', { class: 'acc-history' }, h('summary', null, t('me.accHistory')),
      h('ul', null, x.actions.map((a) => h('li', null,
        `${fmtDateTime(a.created_at)} · ${t(a.action === 'ban' ? 'me.accActBan' : 'me.accActUnban')}${a.reason ? ' — ' + a.reason : ''}`))))
    : null;
  return h('li', { class: 'acc-row' + (x.is_banned ? ' is-banned' : '') },
    h('div', { class: 'acc-main' },
      h('span', { class: 'acc-id' }, '#' + x.id),
      h('b', { class: 'acc-name' }, x.username),
      x.is_admin ? h('span', { class: 'tag live' }, t('me.admin')) : null,
      status),
    h('div', { class: 'acc-meta muted small' },
      `${fmtDate(new Date(x.created_at))} · ${ACC_CHANNEL[x.channel] || '—'} · ${t('me.col.requests')}: ${fmtNum(x.requests_today)}`),
    x.is_banned ? h('p', { class: 'acc-reason' },
      t('me.accReasonShown', { reason: x.ban_reason || '—', date: x.banned_at ? fmtDateTime(x.banned_at) : '—' })) : null,
    history,
    action ? h('div', { class: 'acc-actions' }, action) : null);
}
async function accLoad() {
  if (acc.busy) return;
  acc.busy = true;
  const list = $('#acc-list');
  list.setAttribute('aria-busy', 'true');
  $('#acc-msg').textContent = '';
  try {
    const qs = new URLSearchParams({ page: acc.page, limit: 25, q: acc.q, status: acc.status });
    const r = await api('admin/accounts?' + qs);
    if (!r.ok) { $('#acc-msg').textContent = apiError(r); return; }
    const d = r.data;
    acc.page = d.page;
    acc.pages = d.pages;
    list.replaceChildren(...d.items.map(accRow));
    $('#acc-empty').hidden = d.items.length > 0;
    for (const k of ['all', 'active', 'banned']) $('#acc-n-' + k).textContent = fmtNum(d.counts[k]);
    $('#acc-page').textContent = t('me.accPage', { p: d.page, n: d.pages });
    $('#acc-prev').disabled = d.page <= 1;
    $('#acc-next').disabled = d.page >= d.pages;
  } catch (_) {
    $('#acc-msg').textContent = t('err.network');
  } finally {
    acc.busy = false;
    list.removeAttribute('aria-busy');
  }
}
function accShowBrowse() {
  acc.target = null;
  $('#ban-panel').hidden = true;
  $('#acc-browse').hidden = false;
}
$('#acc-open').addEventListener('click', () => {
  accShowBrowse();
  $('#acc-msg').textContent = '';
  const dlg = $('#accounts-dlg');
  if (!dlg.open) dlg.showModal();
  accLoad();
});
function accOpenSearch(id) {          // from an anti-spam alert: the account in the «Manage accounts» window
  acc.q = String(id);
  acc.page = 1;
  acc.status = 'all';
  $('#acc-q').value = acc.q;
  $$('#accounts-dlg .acc-filter button').forEach((x) => x.classList.toggle('active', x.dataset.status === 'all'));
  accShowBrowse();
  $('#acc-msg').textContent = '';
  const dlg = $('#accounts-dlg');
  if (!dlg.open) dlg.showModal();
  accLoad();
}
$('#acc-q').addEventListener('input', (e) => {
  clearTimeout(accSearchTimer);
  accSearchTimer = setTimeout(() => { acc.q = e.target.value.trim(); acc.page = 1; accLoad(); }, 300);
});
$$('#accounts-dlg .acc-filter button').forEach((b) => b.addEventListener('click', () => {
  acc.status = b.dataset.status;
  acc.page = 1;
  $$('#accounts-dlg .acc-filter button').forEach((x) => x.classList.toggle('active', x === b));
  accLoad();
}));
$('#acc-prev').addEventListener('click', () => { if (acc.page > 1) { acc.page -= 1; accLoad(); } });
$('#acc-next').addEventListener('click', () => { if (acc.page < acc.pages) { acc.page += 1; accLoad(); } });
function accBanOpen(x) {
  acc.target = x;
  $('#acc-browse').hidden = true;
  $('#ban-panel').hidden = false;
  $('#ban-title').textContent = t('me.accBanTitle', { id: x.id, name: x.username });
  $('#ban-reason').value = '';
  $('#ban-count').textContent = '0';
  $('#acc-msg').textContent = '';
  $('#ban-reason').focus();
}
$('#ban-reason').addEventListener('input', (e) => { $('#ban-count').textContent = String(e.target.value.length); });
$('#ban-cancel').addEventListener('click', accShowBrowse);
$('#ban-panel').addEventListener('submit', async (e) => {
  e.preventDefault();
  const x = acc.target;
  const reason = $('#ban-reason').value.trim();
  if (!x) return;
  if (reason.length < 3 || reason.length > 300) { $('#acc-msg').textContent = t('me.accBanShort'); return; }
  $('#ban-submit').disabled = true;
  try {
    const r = await postJson(`admin/accounts/${x.id}/ban`, { reason });
    if (!r.ok) { $('#acc-msg').textContent = apiError(r); return; }
    accShowBrowse();
    toast(t('me.accBannedToast', { id: x.id }));
    await accLoad();
    loadAdmin();
  } catch (_) {
    $('#acc-msg').textContent = t('err.network');
  } finally {
    $('#ban-submit').disabled = false;
  }
});
async function accUnban(x) {
  if (!confirm(t('me.accUnbanConfirm', { id: x.id, name: x.username }))) return;
  const r = await postJson(`admin/accounts/${x.id}/unban`, {}).catch(() => null);
  if (!r) { $('#acc-msg').textContent = t('err.network'); return; }
  if (!r.ok) { $('#acc-msg').textContent = apiError(r); return; }
  toast(t('me.accUnbannedToast', { id: x.id }));
  await accLoad();
  loadAdmin();
}

// sleep-mode switch in «ME»
$('#sleep-toggle').addEventListener('change', async (e) => {
  const want = e.target.checked;
  if (want && !confirm(t('sleep.confirmOn'))) { e.target.checked = false; return; }
  e.target.disabled = true;
  try {
    const r = await postJson('admin/sleep-mode', { enabled: want });
    if (!r.ok) { toast(apiError(r)); return; }
    sleepOn = !!r.data.sleep;
    toast(t(sleepOn ? 'sleep.toastOn' : 'sleep.toastOff'));
  } catch (_) {
    toast(t('err.network'));
  } finally {
    e.target.disabled = false;
    applySleep();
  }
});

// «Temporarily disable SMAS claim generation» switch in «ME»
$('#smas-toggle').addEventListener('change', async (e) => {
  const want = e.target.checked;
  e.target.disabled = true;
  try {
    const r = await postJson('admin/smas-mode', { disabled: want });
    if (!r.ok) { toast(apiError(r)); return; }
    smasOff = !!r.data.smas_disabled;
    toast(t(smasOff ? 'smas.toastOn' : 'smas.toastOff'));
  } catch (_) {
    toast(t('err.network'));
  } finally {
    e.target.disabled = false;
    applySmas();
  }
});

// «Temporarily disable „SOS: Хвостатые“» and «Close new stories to the Victory feed» switches in «ME»
for (const [id, path, key, prefix] of [['sos-mode', 'admin/sos-mode', 'sos_disabled', 'sosMode.'],
  ['vict-mode', 'admin/victories-mode', 'victories_submit_disabled', 'victMode.']]) {
  $(`#${id}-toggle`).addEventListener('change', async (e) => {
    const want = e.target.checked;
    e.target.disabled = true;
    try {
      const r = await postJson(path, { disabled: want });
      if (!r.ok) { toast(apiError(r)); return; }
      const on = !!r.data[key];
      if (id === 'sos-mode') sosOff = on; else victOff = on;
      toast(t(prefix + (on ? 'toastOn' : 'toastOff')));
    } catch (_) {
      toast(t('err.network'));
    } finally {
      e.target.disabled = false;
      applySleep();
    }
  });
}

// administrator sign-in on the maintenance stub
$('#maint-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const msg = $('#maint-msg');
  const username = $('#maint-user').value.trim(), password = $('#maint-pass').value;
  if (!username || !password) { msg.textContent = t('auth.needCreds'); return; }
  $('#maint-submit').disabled = true;
  try {
    const r = await postJson('login', { username, password });
    if (!r.ok) { msg.textContent = apiError(r); return; }
    $('#maint-pass').value = '';
    msg.textContent = '';
    await loadMe();
    await loadStatus();
    if (user && user.is_admin) { toast(t('toast.signedIn')); loadTags(); route(); }
  } catch (_) {
    msg.textContent = t('err.network');
  } finally {
    $('#maint-submit').disabled = false;
  }
});

$$('#auth .seg button').forEach((b) => b.addEventListener('click', () => setAuthMode(b.dataset.mode)));   // only the sign-in tabs
$('#reg-consent').addEventListener('change', updateAuthButton);
/* Registration = 2 steps: the form creates a pending sign-up, the account appears only after the e-mail
   code or the Telegram bot confirms the contact (the server keeps only its HMAC hash). */
const regChannel = () => ($('input[name="reg-ch"]:checked') || {}).value || 'email';
$$('input[name="reg-ch"]').forEach((r) => r.addEventListener('change', () => { $('#reg-email-box').hidden = regChannel() !== 'email'; }));
let regToken = null;
let regPoll = null;
function regShowStep(on) {
  $('#auth-form').hidden = on;
  $('#auth .seg').hidden = on;
  $('#reg-step').hidden = !on;
  if (!on) { clearInterval(regPoll); regToken = null; $('#reg-msg').textContent = ''; }
}
async function regDone() {
  clearInterval(regPoll);
  $('#password').value = '';
  $('#reg-code').value = '';
  $('#reg-consent').checked = false;
  regShowStep(false);
  await loadMe();
  toast(t('toast.registered'));
}
$('#reg-back').addEventListener('click', () => { regShowStep(false); updateAuthButton(); });
$('#reg-code-btn').addEventListener('click', async () => {
  const code = $('#reg-code').value.replace(/\D/g, '');
  const msg = $('#reg-msg');
  if (code.length !== 6) { msg.textContent = t('reg.needCode'); return; }
  $('#reg-code-btn').disabled = true;
  try {
    const r = await postJson('register/confirm', { reg_token: regToken, code });
    if (!r.ok) { msg.textContent = apiError(r); return; }
    await regDone();
  } catch (_) {
    msg.textContent = t('err.network');
  } finally {
    $('#reg-code-btn').disabled = false;
  }
});
$('#auth-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const username = $('#username').value.trim(), password = $('#password').value;
  const msg = $('#auth-msg');
  if (!username || !password) { msg.textContent = t('auth.needCreds'); return; }
  const body = { username, password };
  let win = null;
  if (authMode === 'register') {
    if (!$('#reg-consent').checked) { msg.textContent = t('auth.needConsent'); return; }
    if (password.length < 6) { msg.textContent = t('auth.pwShort'); return; }
    body.consent = true;
    body.channel = regChannel();
    if (body.channel === 'email') {
      body.email = $('#reg-email').value.trim();
      if (!/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(body.email)) { msg.textContent = t('reg.needEmail'); return; }
    } else {
      win = window.open('about:blank', '_blank');   // opened synchronously: no popup blocker
    }
  }
  $('#auth-submit').disabled = true;
  try {
    const r = await postJson(authMode === 'register' ? 'register' : 'login', body);
    if (!r.ok) { if (win) win.close(); msg.textContent = apiError(r); return; }
    msg.textContent = '';
    if (authMode === 'login') {
      $('#password').value = '';
      await loadMe();
      toast(t('toast.signedIn'));
      return;
    }
    // step 2: confirm the contact
    regToken = r.data.reg_token;
    regShowStep(true);
    $('#reg-msg').textContent = '';
    if (r.data.channel === 'email') {
      $('#reg-step-text').textContent = t('reg.codeSent');
      $('#reg-code-box').hidden = false;
      $('#reg-tg-link').hidden = true;
      $('#reg-code').focus();
    } else {
      $('#reg-step-text').textContent = t('reg.tgWait');
      $('#reg-code-box').hidden = true;
      const link = $('#reg-tg-link');
      link.href = r.data.url;
      link.textContent = t('reg.tgOpen', { bot: '@' + (r.data.url.split('t.me/')[1] || '').split('?')[0] });
      link.hidden = false;
      if (win) win.location.href = r.data.url;
      const until = Date.now() + 15 * 60 * 1000;
      clearInterval(regPoll);
      regPoll = setInterval(async () => {          // the bot confirms; the page notices it here
        if (Date.now() > until || !regToken) { clearInterval(regPoll); return; }
        const s = await postJson('register/status', { reg_token: regToken }).catch(() => null);
        if (!s || s.status === 202) return;
        clearInterval(regPoll);
        if (s.ok) await regDone();
        else $('#reg-msg').textContent = apiError(s);
      }, 3000);
    }
  } catch (_) {
    if (win) win.close();
    msg.textContent = t('err.network');
  } finally {
    updateAuthButton();
  }
});
/* ---- password recovery v2: step 1 sends a one-time 15-minute LINK (e-mail: always the same neutral answer;
   Telegram: the bot sends it to the confirmed chat); a new one can be sent 15 minutes later (the server answers
   429 reset_cooldown + retry_after, shown as a countdown). Step 3: the link opens the new-password form at once. */
const RESET_WAIT_KEY = 'khalen.resetWaitUntil';      // only the END TIME of the cooldown — never the address
let resetTimer = null;
let resetBot = null;
const resetChannel = () => ($('input[name="reset-ch"]:checked') || {}).value || 'email';
const resetFmt = (sec) => `${String(Math.floor(sec / 60)).padStart(2, '0')}:${String(sec % 60).padStart(2, '0')}`;
function resetWaitUntil() {
  let v = 0;
  try { v = Number(sessionStorage.getItem(RESET_WAIT_KEY) || 0); } catch (_) { /* storage blocked */ }
  return v > Date.now() ? v : 0;
}
function resetTick() {
  const until = resetWaitUntil();
  const el = $('#reset-wait');
  if (!until) {
    clearInterval(resetTimer);
    resetTimer = null;
    el.hidden = true;
    $('#reset-send').disabled = false;
    return;
  }
  el.textContent = t('reset.wait', { t: resetFmt(Math.ceil((until - Date.now()) / 1000)) });
  el.hidden = false;
  $('#reset-send').disabled = true;
}
function resetStartWait(sec) {
  try { sessionStorage.setItem(RESET_WAIT_KEY, String(Date.now() + Math.max(1, sec) * 1000)); } catch (_) { /* no storage */ }
  clearInterval(resetTimer);
  resetTimer = setInterval(resetTick, 1000);
  resetTick();
}
function resetClearWait() {
  try { sessionStorage.removeItem(RESET_WAIT_KEY); } catch (_) { /* no storage */ }
  resetTick();
}
async function resetLoadBot() {
  if (resetBot === null) {
    const r = await api('sos/config').catch(() => null);
    resetBot = (r && r.ok && r.data && r.data.telegram_bot) || '';
  }
  const a = $('#reset-tg-link');
  a.hidden = !resetBot;
  if (resetBot) a.href = `https://t.me/${encodeURIComponent(resetBot)}?start=reset`;
  else $('#reset-msg').textContent = t('reset.tgOff');
}
function resetChannelUi() {
  const tg = resetChannel() === 'telegram';
  $('#reset-email-box').hidden = tg;
  $('#reset-tg-box').hidden = !tg;
  $('#reset-sent').hidden = true;
  $('#reset-msg').textContent = '';
  if (tg) resetLoadBot();
  else resetTick();
}
function resetShow(on) {
  $('#reset-box').hidden = !on;
  $('#auth-form').hidden = on;
  $('#auth .seg').hidden = on;
  $('#reset-sent').hidden = true;
  $('#reset-msg').textContent = '';
  if (on) {
    resetChannelUi();
    if (resetChannel() === 'email') $('#reset-email').focus();
  }
}
$('#forgot-open').addEventListener('click', () => resetShow(true));
$('#reset-back').addEventListener('click', () => resetShow(false));
$$('input[name="reset-ch"]').forEach((r) => r.addEventListener('change', resetChannelUi));
$('#reset-email').addEventListener('input', () => { $('#reset-sent').hidden = true; resetClearWait(); });  // another address
$('#reset-send').addEventListener('click', async () => {
  const msg = $('#reset-msg');
  msg.textContent = '';
  const email = $('#reset-email').value.trim();
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(email)) { msg.textContent = t('reg.needEmail'); return; }
  $('#reset-send').disabled = true;
  try {
    const r = await postJson('password/reset/email', { email });
    if (r.ok) {
      $('#reset-sent').textContent = t('reset.sentLink');
      $('#reset-sent').hidden = false;
      resetStartWait(Number(r.data.retry_after) || 900);
    } else if (r.status === 429 && r.data && r.data.code === 'reset_cooldown') {
      resetStartWait(Number(r.data.retry_after) || 900);       // the timer says the rest
    } else {
      msg.textContent = apiError(r);
    }
  } catch (_) {
    msg.textContent = t('err.network');
  } finally {
    resetTick();
  }
});

/* step 3: the page was opened by the link — the form is shown at once, the link is checked meanwhile */
function resetLinkBad(text) {
  $('#reset-link-form').hidden = true;
  $('#reset-link-user').textContent = '';
  $('#reset-link-msg').textContent = text || t('reset.linkBad');
  $('#reset-again').hidden = false;
  resetLinkToken = null;
}
async function resetOpenLink() {
  if (resetLinkToken === null) return;
  const card = $('#reset-link-card');
  card.hidden = false;
  $('#reset-link-form').hidden = false;
  $('#reset-again').hidden = true;
  $('#reset-link-msg').textContent = '';
  $('#reset-link-user').textContent = '';
  $('#reset-pass').value = '';
  $('#reset-pass2').value = '';
  $('#reset-pass').focus();
  if (!resetLinkToken) { resetLinkBad(); return; }
  const r = await postJson('password/reset/check', { token: resetLinkToken }).catch(() => null);
  if (!r) { $('#reset-link-msg').textContent = t('err.network'); return; }
  if (!r.ok) { resetLinkBad(r.data && r.data.code === 'reset_link_bad' ? apiError(r) : ''); return; }
  $('#reset-link-user').textContent = t('reset.forUser', { name: r.data.username });
  $('#reset-user').value = r.data.username;
}
$('#reset-again').addEventListener('click', () => {
  $('#reset-link-card').hidden = true;
  if (!user) { setAuthMode('login'); resetShow(true); }
});
$('#reset-link-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const msg = $('#reset-link-msg');
  const password = $('#reset-pass').value;
  if (password.length < 6) { msg.textContent = t('auth.pwShort'); return; }
  if (password !== $('#reset-pass2').value) { msg.textContent = t('reset.mismatch'); return; }
  if (!resetLinkToken) { resetLinkBad(); return; }
  $('#reset-confirm').disabled = true;
  try {
    const r = await postJson('password/reset/confirm', { token: resetLinkToken, password });
    if (!r.ok) {
      if (r.data && r.data.code === 'reset_link_bad') resetLinkBad(apiError(r));
      else msg.textContent = apiError(r);
      return;
    }
    resetLinkToken = null;
    $('#reset-pass').value = '';
    $('#reset-pass2').value = '';
    $('#reset-link-card').hidden = true;
    resetShow(false);
    resetClearWait();
    await loadMe();
    toast(t('toast.pwReset'));
  } catch (_) {
    msg.textContent = t('err.network');
  } finally {
    $('#reset-confirm').disabled = false;
  }
});
resetTick();                                         // a cooldown started before a page reload keeps counting
if (resetWaitUntil()) resetTimer = setInterval(resetTick, 1000);
resetOpenLink();
$('#logout').addEventListener('click', async () => {
  await api('logout', { method: 'POST' });
  user = null;
  setAuthMode('login');
  renderUser();
  toast(t('toast.signedOut'));
});
/* ---- compliance gate: signed in but the current Terms / Privacy Policy not accepted -> a banner on
   every page; the server answers 403 consent_required to every functional request meanwhile */
function renderGate() {
  const need = !!(user && !user.consent_current);
  $('#consent-gate').hidden = !need;
  document.body.classList.toggle('gated', need);
  for (const id of ['#share-submit', '#sos-submit', '#report-submit']) {
    const el = $(id);
    if (el) el.toggleAttribute('data-gated', need);
  }
}
async function acceptConsent() {
  const r = await postJson('consent', { consent: true });
  if (!r.ok) { toast(apiError(r)); return; }
  user = r.data;
  $('#gate-box').checked = false;
  $('#gate-btn').disabled = true;
  renderUser();
  toast(t('toast.consentSaved'));
}
$('#gate-box').addEventListener('change', (e) => { $('#gate-btn').disabled = !e.target.checked; });
$('#gate-btn').addEventListener('click', acceptConsent);

/* ---- AI Response Analyzer lock: signed in + current consent + confirmed e-mail / Telegram (the server checks the
   same in POST /api/lawyer/run before every analysis) */
let lockDismissed = false;
function lawyerLockReason() {
  if (!user) return 'auth';
  if (!user.consent_current) return 'consent';
  if (!user.contact_verified) return 'verify';
  return null;
}
function renderLawyerLock() {
  const reason = lawyerLockReason();
  $('#law-lock').hidden = !reason || lockDismissed;
  $('#law-wizard').classList.toggle('locked', !!reason);
  if (reason) {
    $('#law-lock-reason').textContent = t('lock.' + reason);
    $('#law-lock-go').textContent = t(reason === 'auth' ? 'lock.signin' : 'lock.go');
  }
  if (typeof updateAnalyzeButton === 'function') updateAnalyzeButton();
}
$('#law-lock-close').addEventListener('click', () => { lockDismissed = true; renderLawyerLock(); });

/* ---- contact verification: e-mail code (Resend) or the Telegram bot; only an HMAC stays on the server */
let vCodeSent = false;
let vChanging = false;
function renderVerify() {
  if (!user) return;
  const ok = !!user.contact_verified;
  const ch = user.verified_channel;
  $('#v-status').textContent = ok
    ? t(ch === 'telegram' ? 'v.okTelegram' : ch === 'email' ? 'v.okEmail' : 'v.okAdmin')
    : t('v.none');
  $('#v-status').className = 'verify-status ' + (ok ? 'ok' : 'none');
  const showForms = !ok || vChanging;
  $('#v-forms').hidden = !showForms || !!user.is_admin;
  $('#v-change').hidden = !ok || vChanging || !!user.is_admin;
  $('#v-code-form').hidden = !vCodeSent;
  $('#v-tg').hidden = !(sosCfg && sosCfg.telegram_bot);
  const closer = $('#v-closer');
  closer.hidden = !ok;
  closer.className = 'note small ' + (user.can_close_reports ? 'ok-note' : 'pii');
  closer.textContent = t(user.can_close_reports ? 'v.canClose' : 'sos.closeOnly');
}
$('#v-change').addEventListener('click', () => { vChanging = true; renderVerify(); });
$('#v-email-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const msg = $('#v-msg');
  msg.className = 'msg';
  const email = $('#v-email').value.trim();
  if (!/^[^@\s]+@[^@\s]+\.[^@\s]{2,}$/.test(email)) { msg.textContent = t('v.badEmail'); return; }
  $('#v-send').disabled = true;
  try {
    const r = await postJson('me/verify/email', { email });
    if (!r.ok) { msg.textContent = apiError(r); return; }
    vCodeSent = true;
    $('#v-email').value = '';                       // the page forgets the address too
    renderVerify();
    msg.className = 'msg ok';
    msg.textContent = t('v.sent');
    $('#v-code').focus();
  } catch (_) {
    msg.textContent = t('err.network');
  } finally {
    $('#v-send').disabled = false;
  }
});
$('#v-code-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const msg = $('#v-msg');
  msg.className = 'msg';
  const code = $('#v-code').value.replace(/\D/g, '');
  if (code.length !== 6) { msg.textContent = t('v.badCode'); return; }
  const r = await postJson('me/verify/email/confirm', { code });
  if (!r.ok) { msg.textContent = apiError(r); return; }
  user = r.data;
  vCodeSent = false;
  vChanging = false;
  $('#v-code').value = '';
  msg.className = 'msg ok';
  msg.textContent = t('v.done');
  lockDismissed = false;
  renderUser();
});
let vPoll = null;
$('#v-tg').addEventListener('click', async () => {
  const msg = $('#v-msg');
  msg.className = 'msg';
  const win = window.open('about:blank', '_blank');   // opened synchronously: no popup blocker
  const r = await api('me/verify/telegram', { method: 'POST' });
  if (!r.ok) { if (win) win.close(); msg.textContent = apiError(r); return; }
  if (win) win.location.href = r.data.url; else location.href = r.data.url;
  msg.className = 'msg ok';
  msg.textContent = t('v.tgWaiting');
  clearInterval(vPoll);
  const until = Date.now() + 15 * 60 * 1000;
  vPoll = setInterval(async () => {                  // the bot confirms; the page notices it here
    if (Date.now() > until || !user) { clearInterval(vPoll); return; }
    const me = await api('me/verify/telegram/status');
    if (me.status === 409) {                          // this chat is already linked to another account
      clearInterval(vPoll);
      msg.className = 'msg';
      msg.textContent = apiError(me);
      return;
    }
    if (me.ok && me.data.status === 'verified') {
      clearInterval(vPoll);
      user = me.data.profile;
      vChanging = false;
      lockDismissed = false;
      msg.textContent = t('v.done');
      renderUser();
    }
  }, 3000);
});

$('#reconsent-box').addEventListener('change', (e) => { $('#reconsent-btn').disabled = !e.target.checked; });
$('#reconsent-btn').addEventListener('click', async () => {
  const r = await postJson('consent', { consent: true });
  if (!r.ok) return toast(apiError(r));
  user = r.data;
  renderUser();
  toast(t('toast.consentSaved'));
});
$('#delete-account').addEventListener('click', async () => {
  if (isProtectedAccount(user)) { toast(t('p.protectedTitle')); return; }   // never even ask: the server refuses too
  if (!confirm(t('p.deleteConfirm'))) return;
  const btn = $('#delete-account');
  btn.disabled = true;
  try {
    const r = await api('me', { method: 'DELETE' });
    if (!r.ok) { toast(apiError(r)); return; }
    user = null;
    setAuthMode('login');
    renderUser();
    toast(t('p.deleted') + (r.data.victories_deleted ? t('p.deletedPosts', { n: r.data.victories_deleted }) : ''));
    if (!$('#view-feed').hidden) loadFeed();
  } finally {
    btn.disabled = false;
  }
});

/* ================================================================ K-Ai APPK (ИИ-анализатор отписок) */
/* Two documents, one local Zero-PII shredder: 1) the citizen's own application (optional),
   2) the authority's response (required). Only the cleaned versions are used from here on. */
let cleaned = { text: '', counts: {}, total: 0 };       // 2. response
let cleanedApp = { text: '', counts: {}, total: 0 };    // 1. application
let lastAnalysis = null;        // { d, srv } or { d, payload, unavailable } — re-rendered when the language changes

/* The preview is the editor: raw input → automatic shredder (auto) → the final text the user can
   still edit by hand, by tapping words («👆 Скрывать касанием»), by hiding a selection or a phrase
   everywhere. ONLY this final text is sent. Manual edits survive re-renders (e.g. a language
   switch); a change of the raw text or of «Ваше ФИО» rebuilds it (phrases hidden «everywhere» are
   applied again). Any change unticks the responsibility checkbox: it must be ticked for the final text. */
const MASK = '[СКРЫТО]';
const docs = {
  app: { input: '#app-text', key: null, auto: null, autoText: '', text: '', tap: null },
  resp: { input: '#law-text', key: null, auto: null, autoText: '', text: '', tap: null },
};
const hiddenPhrases = [];
let tapMode = false;
let lastEditor = null;

const escRx = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
function hidePhrase(text, phrase) {
  let n = 0;
  const out = text.replace(new RegExp(escRx(phrase), 'giu'), () => { n++; return MASK; });
  return { text: out, n };
}
// placeholder · word (with inner . - / @ etc.: e-mails, numbers, «12/3») · whitespace · any other char
const TOKEN_RX = /\[[^\]\n]{1,40}\]|[\p{L}\p{N}]+(?:[@._\-\/№+'’][\p{L}\p{N}]+)*|\s+|[^\s]/gu;
const isWord = (tok) => /^[\p{L}\p{N}]/u.test(tok);
const tapState = (text) => ({ tokens: Array.from(text.matchAll(TOKEN_RX), (m) => m[0]), masked: new Set() });
function tapText(tap) {                 // neighbouring hidden words become one [СКРЫТО]
  let out = '', ws = '', prevMasked = false;
  tap.tokens.forEach((tok, i) => {
    if (tap.masked.has(i)) {
      if (!prevMasked) out += ws + MASK;
      ws = ''; prevMasked = true;
    } else if (/^\s+$/.test(tok)) ws += tok;
    else { out += ws + tok; ws = ''; prevMasked = false; }
  });
  return out + ws;
}
const currentText = (w) => (docs[w].tap ? tapText(docs[w].tap) : docs[w].text);
function commitTap(w) { if (docs[w].tap) { docs[w].text = tapText(docs[w].tap); docs[w].tap = null; } }
function setText(w, text) {
  docs[w].text = text;
  docs[w].tap = tapMode && text.trim() ? tapState(text) : null;
}

function syncDoc(w) {                   // → { changed, lost }
  const d = docs[w];
  const raw = $(d.input).value;
  const own = $('#own-name').value;
  const key = raw + '\u0000' + own;
  if (key === d.key) return { changed: false, lost: false };
  const lost = d.key !== null && currentText(w) !== d.autoText;
  d.key = key;
  d.auto = PII.clean(raw, own);
  let text = d.auto.text;
  for (const p of hiddenPhrases) text = hidePhrase(text, p).text;
  d.autoText = text;
  setText(w, text);
  return { changed: true, lost };
}

const maskNote = (s) => { $('#mask-note').textContent = s || ''; };
function untickConsent() {
  $('#law-consent').checked = false;
  updateAnalyzeButton();
}

function renderPreview() {
  const part = (w, title, empty) => {
    const d = docs[w];
    let body;
    if (!$(d.input).value.trim()) body = h('p', { class: 'muted' }, empty);
    else if (d.tap) {
      body = h('div', { class: 'preview-text tap', 'data-doc': w }, d.tap.tokens.map((tok, i) => {
        if (/^\[[^\]\n]{1,40}\]$/.test(tok)) return h('mark', { title: tok }, piiLabel(tok));
        if (!isWord(tok)) return tok;
        const m = d.tap.masked.has(i);
        return h('span', { class: 'tok' + (m ? ' masked' : ''), 'data-i': i }, m ? piiLabel(MASK) : tok);
      }));
    } else {
      body = h('textarea', { class: 'preview-edit', 'data-doc': w, spellcheck: 'false', 'aria-label': title });
      body.value = d.text;
    }
    return h('section', { class: 'preview-part' }, h('h4', null, title), body);
  };
  $('#preview-body').replaceChildren(
    part('app', t('preview.app'), t('preview.appEmpty')),
    part('resp', t('preview.resp'), t('preview.empty')),
  );
  $('#preview-body').classList.toggle('tapping', tapMode);
  $('#mask-tap').setAttribute('aria-pressed', String(tapMode));
  $('#mask-tap').classList.toggle('on', tapMode);
  updateCounts();
}

function updateCounts() {
  const counts = {};
  let total = 0, manual = 0;
  for (const w of Object.keys(docs)) {
    const d = docs[w];
    if (!d.auto) continue;
    for (const [k, n] of Object.entries(d.auto.counts)) counts[k] = (counts[k] || 0) + n;
    total += d.auto.total;
    const masks = (s) => s.split(MASK).length - 1;
    manual += Math.max(0, masks(currentText(w)) - masks(d.auto.text));
  }
  const parts = [];
  if (total) parts.push(PII.describe(counts));
  if (manual) parts.push(t('mask.manual', { n: manual }));
  $('#pii-banner').hidden = !parts.length;
  $('#pii-details').textContent = parts.length ? t('pii.replaced', { list: parts.join(', ') }) : '';
}

function refreshPreview() {
  const a = syncDoc('app');
  const r = syncDoc('resp');
  cleanedApp = docs.app.auto;
  cleaned = docs.resp.auto;
  renderPreview();
  if (a.lost || r.lost) maskNote(t('mask.rawChanged'));
  if (a.changed || r.changed) untickConsent();
  else updateAnalyzeButton();
}
function previewEdited() { updateCounts(); untickConsent(); }

const refreshPreviewSoon = debounce(refreshPreview, 200);
$('#app-text').addEventListener('input', refreshPreviewSoon);
function updateAnalyzeButton() {
  const locked = !!lawyerLockReason();
  $('#analyze').disabled = locked || !$('#law-consent').checked;
  $('#analyze').classList.toggle('is-locked', locked);
}
$('#law-text').addEventListener('input', refreshPreviewSoon);
$('#own-name').addEventListener('input', refreshPreviewSoon);
$('#law-consent').addEventListener('change', updateAnalyzeButton);
// never restored by the browser (back/forward cache, form autofill): the box starts empty every time
window.addEventListener('pageshow', () => { $('#law-consent').checked = false; updateAnalyzeButton(); });

// manual edits in the preview textareas
$('#preview-body').addEventListener('input', (e) => {
  const ta = e.target.closest('textarea.preview-edit');
  if (!ta) return;
  docs[ta.dataset.doc].text = ta.value;
  previewEdited();
});
$('#preview-body').addEventListener('focusin', (e) => {
  if (e.target.matches('textarea.preview-edit')) lastEditor = e.target;
});
// 👆 tap a word: hide it / bring it back
$('#preview-body').addEventListener('click', (e) => {
  const tok = e.target.closest('.tok');
  const box = tok && tok.closest('[data-doc]');
  if (!box || !docs[box.dataset.doc].tap) return;
  const sel = window.getSelection();
  if (sel && !sel.isCollapsed) return;               // the user is selecting text, not tapping
  const tap = docs[box.dataset.doc].tap;
  const i = Number(tok.dataset.i);
  if (tap.masked.has(i)) tap.masked.delete(i); else tap.masked.add(i);
  const m = tap.masked.has(i);
  tok.classList.toggle('masked', m);
  tok.textContent = m ? piiLabel(MASK) : tap.tokens[i];
  previewEdited();
});
$('#mask-tap').addEventListener('click', () => {
  tapMode = !tapMode;
  for (const w of Object.keys(docs)) { commitTap(w); setText(w, docs[w].text); }
  renderPreview();
  maskNote(tapMode ? t('mask.tapOn') : '');
});
// ✂️ hide the selection (textarea selection on a PC, or words selected in tap mode)
$('#mask-sel').addEventListener('pointerdown', (e) => e.preventDefault());   // keep the selection
$('#mask-sel').addEventListener('click', () => {
  let n = 0;
  if (!tapMode) {
    const ta = lastEditor && lastEditor.isConnected ? lastEditor : null;
    if (ta && ta.selectionEnd > ta.selectionStart && ta.value.slice(ta.selectionStart, ta.selectionEnd).trim()) {
      ta.setRangeText(MASK, ta.selectionStart, ta.selectionEnd, 'end');
      docs[ta.dataset.doc].text = ta.value;
      ta.focus();
      n = 1;
    }
  } else {
    const sel = window.getSelection();
    if (sel && !sel.isCollapsed) {
      for (const tok of $$('#preview-body .tok')) {
        const tap = docs[tok.closest('[data-doc]').dataset.doc].tap;
        const i = Number(tok.dataset.i);
        if (sel.containsNode(tok, true) && !tap.masked.has(i)) { tap.masked.add(i); n++; }
      }
      sel.removeAllRanges();
      if (n) renderPreview();
    }
  }
  if (!n) { maskNote(t('mask.noSel')); return; }
  maskNote(t('mask.done', { n }));
  previewEdited();
});
// hide a phrase everywhere — in BOTH previews at once
$('#mask-phrase-form').addEventListener('submit', (e) => {
  e.preventDefault();
  const q = $('#mask-phrase').value.trim();
  if (q.length < 2) { maskNote(t('mask.short')); return; }
  let n = 0;
  for (const w of Object.keys(docs)) {
    commitTap(w);
    const r = hidePhrase(docs[w].text, q);
    n += r.n;
    setText(w, r.text);
  }
  renderPreview();
  if (!n) { maskNote(t('mask.none', { q })); return; }
  if (!hiddenPhrases.includes(q)) hiddenPhrases.push(q);
  $('#mask-phrase').value = '';
  maskNote(t('mask.done', { n }));
  previewEdited();
});
$('#mask-reset').addEventListener('click', () => {
  hiddenPhrases.length = 0;
  for (const d of Object.values(docs)) d.key = null;
  syncDoc('app'); syncDoc('resp');
  renderPreview();
  maskNote(t('mask.resetDone'));
  untickConsent();
});

// --- PDF via pdf.js (self-hosted, loaded on demand; the file is read with FileReader only)
let pdfLibPromise;
function loadPdfJs() {
  if (window.pdfjsLib) return Promise.resolve(window.pdfjsLib);
  pdfLibPromise ??= new Promise((resolve, reject) => {
    const s = h('script', { src: '/vendor/pdf.min.js' });
    s.onload = () => {
      window.pdfjsLib.GlobalWorkerOptions.workerSrc = '/vendor/pdf.worker.min.js';
      resolve(window.pdfjsLib);
    };
    s.onerror = () => { pdfLibPromise = null; reject(new Error(t('pdf.libFailed'))); };
    document.head.append(s);
  });
  return pdfLibPromise;
}

async function readPdf(file, which = 'resp') {
  const status = $(which === 'app' ? '#pdf-app-status' : '#pdf-status');
  const target = $(which === 'app' ? '#app-text' : '#law-text');
  status.hidden = false;
  if (file.size > 20 * 1024 * 1024) { status.textContent = t('pdf.tooBig'); return; }
  status.textContent = t('pdf.reading', { name: file.name });
  try {
    const lib = await loadPdfJs();
    const data = new Uint8Array(await file.arrayBuffer());
    const pdf = await lib.getDocument({ data, isEvalSupported: false, disableFontFace: true }).promise;
    const totalPages = pdf.numPages;
    const pages = Math.min(totalPages, 50);
    let out = '';
    for (let i = 1; i <= pages; i++) {
      const content = await (await pdf.getPage(i)).getTextContent();
      out += content.items.map((it) => it.str + (it.hasEOL ? '\n' : ' ')).join('') + '\n\n';
    }
    await pdf.destroy();
    out = out.replace(/[ \t]+\n/g, '\n').replace(/\n{3,}/g, '\n\n').trim();
    if (out.length < 20) { status.textContent = t('pdf.noText'); return; }
    target.value = out;
    refreshPreview();
    const found = which === 'app' ? cleanedApp.total : cleaned.total;
    status.textContent = t('pdf.done', { pages, of: totalPages > pages ? t('pdf.of', { total: totalPages }) : '' })
      + t(found ? 'pdf.checkPreview' : 'pdf.noPii');
  } catch (err) {
    status.textContent = t('pdf.failed', { err: err.message });
  }
}
for (const [input, zone, which] of [['#pdf', '#drop', 'resp'], ['#pdf-app', '#drop-app', 'app']]) {
  $(input).addEventListener('change', (e) => { if (e.target.files[0]) readPdf(e.target.files[0], which); e.target.value = ''; });
  const drop = $(zone);
  ['dragenter', 'dragover'].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add('over'); }));
  ['dragleave', 'drop'].forEach((ev) => drop.addEventListener(ev, () => drop.classList.remove('over')));
  drop.addEventListener('drop', (e) => {
    e.preventDefault();
    const f = e.dataTransfer.files[0];
    if (f && /pdf$/i.test(f.type || f.name)) readPdf(f, which); else toast(t('pdf.needPdf'));
  });
}

function copyText(text) {
  if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(text);
  const ta = h('textarea', { class: 'offscreen' });
  ta.value = text;
  document.body.append(ta);
  ta.select();
  const ok = document.execCommand('copy');
  ta.remove();
  return ok ? Promise.resolve() : Promise.reject(new Error('copy failed'));
}
/* Art. 21 of Law No. 230-VIII: a copied / downloaded analysis always opens with the static AI notice
   (the UI string, never model output) — also for old archive entries saved before the server added it. */
const withAiMark = (text) => (String(text || '').includes('230-VIII') && String(text || '').startsWith('🤖') ? text : `${t('ai.mark')}\n\n${text || ''}`);
function downloadText(text, name) {
  const url = URL.createObjectURL(new Blob(['﻿' + text], { type: 'text/plain;charset=utf-8' }));
  const a = h('a', { href: url, download: name });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/* «Режим ИИ»: everything below comes from the model's JSON (finalised on the server: Zero-PII, validated
   adilet.zan.kz links, AI marking as the draft's first line) — no local checks, no static article list,
   no template draft. Copy / .txt take the server's texts (srv.output = the whole report, ai.draft_document). */
function copyBtnPrimary(text, label) {
  return h('button', { class: 'btn primary', type: 'button', onclick: () => copyText(text).then(() => toast(t('toast.copied')), () => toast(t('toast.copyFail'))) }, label || t('btn.copy'));
}
function adiletLink(url, label) {
  return h('a', { class: 'adilet-link', href: safeAdilet(url), target: '_blank', rel: 'noopener noreferrer' }, label);
}
/* disclaimer right above «Скопировать текст» / «Скачать .txt» of every «Проект документа» card (AI and fallback):
   the user files the document personally, under their own EDS; reference material, not a legal consultation */
function draftDisclaimer() {
  const text = t('draft.disclaimer'), i = text.indexOf(':');
  return h('p', { class: 'note draft-disclaimer', role: 'note' },
    '⚖️ ', h('b', null, text.slice(0, i + 1)), text.slice(i + 1));
}
const draftTitleKey = (target) => ({ smas: 'res.draftClaim', application: 'res.draftApplication' })[target] || 'res.draftComplaint';
const draftFileKey = (target) => ({ smas: 'file.claim', application: 'file.application' })[target] || 'file.complaint';
/* «Khalen AI · Когнитивный ИИ без выдумок»: the result is laid out by its real outcome — no empty static blocks.
   clean        -> «Правовая оценка: вопрос рассмотрен по существу» + the reasoning + the norms, no draft;
   violations   -> the interactive demand matrix (Решено / Скрытая отписка / Проигнорировано), the violations on the
                   merits, the norms, the ready draft with copy buttons;
   insufficient -> «Недостаточно данных для сверки»: what to add, each item jumps to its field.
   Every norm is a link to the very paragraph in Adilet (adilet.zan.kz, #anchor:~:text= highlight). */
const ADILET_RX = /^https:\/\/adilet\.zan\.kz\//;
const safeAdilet = (url) => (ADILET_RX.test(url || '') ? url : 'https://adilet.zan.kz/rus/docs/K2000000350');
/* [label](url) markers inside the analysis -> links (adilet.zan.kz only; anything else stays plain words) */
function richText(text) {
  const s = String(text || ''), out = [];
  let last = 0;
  for (const m of s.matchAll(/\[([^\[\]\n]{1,120})\]\((https?:\/\/[^\s()]{1,1500})\)/g)) {
    if (m.index > last) out.push(s.slice(last, m.index));
    out.push(ADILET_RX.test(m[2])
      ? h('a', { class: 'norm-link', href: m[2], target: '_blank', rel: 'noopener noreferrer', title: t('ai.openAdiletHl') }, m[1])
      : m[1]);
    last = m.index + m[0].length;
  }
  if (last < s.length) out.push(s.slice(last));
  return out;
}
const VERDICTS_UI = ['formal', 'ignored', 'substituted', 'answered', 'not_applicable'];
/* the demand ↔ answer matrix: colour badges, a filter by verdict, each row opens the matched part of the answer */
function demandMatrix(matrix) {
  const counts = {};
  matrix.forEach((m) => { counts[m.verdict] = (counts[m.verdict] || 0) + 1; });
  const list = h('ol', { class: 'matrix mx-list' }, matrix.map((m) => h('li', { class: 'mx-row mx-' + m.verdict, 'data-v': m.verdict },
    h('details', null,
      h('summary', null, h('span', { class: 'pill v-' + m.verdict }, t('ai.badge.' + m.verdict)), ' ', h('span', { class: 'mx-demand' }, m.demand)),
      h('p', { class: 'muted small' }, m.response ? [t('ai.answer'), ': «', m.response, '»'] : t('ai.mx.none.' + m.verdict))))));
  const kinds = VERDICTS_UI.filter((v) => counts[v]);
  if (kinds.length < 2) return list;
  const bar = h('div', { class: 'mx-filter', role: 'group', 'aria-label': t('ai.mx.filter') });
  for (const [v, n] of [['all', matrix.length], ...kinds.map((k) => [k, counts[k]])]) {
    bar.append(h('button', { class: 'mx-chip' + (v === 'all' ? ' on' : ''), type: 'button', 'aria-pressed': String(v === 'all'),
      onclick: (e) => {
        bar.querySelectorAll('button').forEach((b) => { b.classList.toggle('on', b === e.currentTarget); b.setAttribute('aria-pressed', String(b === e.currentTarget)); });
        list.querySelectorAll('li').forEach((li) => { li.hidden = v !== 'all' && li.dataset.v !== v; });
      } }, `${v === 'all' ? t('ai.mx.all') : t('ai.badge.' + v)} · ${n}`));
  }
  return h('div', { class: 'mx' }, bar, list);
}
/* norms as whole-card links straight to the highlighted paragraph */
function normCards(arts) {
  return h('ul', { class: 'art-list' }, arts.map((a) => h('li', null,
    h('a', { class: 'art-card norm-card k-' + (a.kind || 'procedure'), href: safeAdilet(a.adilet_url), target: '_blank', rel: 'noopener noreferrer' },
      h('span', { class: 'norm-head' }, h('b', null, a.article), ' ', h('span', { class: 'muted small' }, a.act_name)),
      h('span', { class: 'norm-why' }, a.violation_reason),
      h('span', { class: 'norm-go' }, t(String(a.adilet_url || '').includes(':~:text=') ? 'ai.openAdiletHl' : 'ai.openAdilet'))))));
}
/* «Недостаточно данных для сверки»: each missing fact jumps to the field where it goes */
function missingField(text) {
  const s = String(text || '').toLowerCase();
  if (/дат|күн|date/.test(s)) return /ответ|жауап|response/.test(s) ? '#d-response' : '#d-appeal';
  if (/ответ органа|органның жауабы|response/.test(s)) return '#law-text';
  return '#app-text';
}
function needBlock(missing) {
  return h('ul', { class: 'need-list need-actions' }, missing.map((m) => {
    const sel = missingField(m);
    return h('li', null, h('span', null, m), ' ',
      h('button', { class: 'btn ghost small', type: 'button', onclick: () => {
        const el = $(sel);
        if (!el) return;
        el.scrollIntoView({ behavior: 'smooth', block: 'center' });
        setTimeout(() => el.focus({ preventScroll: true }), 300);
      } }, t('ai.need.add')));
  }));
}
/* the procedural checks: only the meaningful ones, folded — the substance leads */
function checksBlock(ai) {
  const rel = (ai.checks || []).filter((x) => !['not_applicable', 'not_checked'].includes(x.status));
  if (!rel.length) return null;
  return h('details', { class: 'ai-checks' },
    h('summary', null, t('ai.checksTitle'), ` (${rel.length})`),
    h('ul', { class: 'check-list' }, rel.map((x) => h('li', { class: 'check-item st-' + x.status },
      h('div', { class: 'check-head' }, h('b', null, t('ai.check.' + x.check)), h('span', { class: 'pill st-' + x.status }, t('ai.status.' + x.status))),
      x.finding && h('p', null, richText(x.finding))))));
}
const engineLine = (srv) => {
  const model = (srv.models && srv.models.length ? srv.models.join(' → ') : srv.model) || '';
  return /gemini/i.test(model) ? t('ai.model', { model }) : t('ai.engineLocal', { model: model || 'rubert-tiny2' });
};
function renderAiResult(srv, d) {
  const ai = srv.ai, c = ai.classification || {};
  const draftFile = t(draftFileKey(d.target));
  const matrix = ai.demand_matrix || [];
  const outcome = ['violations', 'clean', 'insufficient'].includes(ai.outcome) ? ai.outcome : 'insufficient';
  const missing = Array.isArray(ai.missing) ? ai.missing : [];
  const arts = ai.articles || [];
  const proc = arts.filter((a) => a.kind !== 'profile'), prof = arts.filter((a) => a.kind === 'profile');
  const brushoff = matrix.some((m) => ['formal', 'ignored', 'substituted'].includes(m.verdict));
  const title = outcome === 'violations' ? (brushoff ? 'ai.title.brushoff' : 'ai.analysisTitle.violations') : 'ai.analysisTitle.' + outcome;
  const icon = { clean: '✅ ', violations: '⚠️ ', insufficient: '🧩 ' }[outcome];
  const verdict = h('article', { class: 'card ai-card ai-verdict oc-' + outcome },
    h('h2', null, icon, t(title)),
    h('p', { class: 'ai-mark' }, t('ai.mark')),
    ai.subject && h('p', { class: 'muted small ai-subject' }, h('b', null, t('ai.subject'), ': '), ai.subject),
    outcome === 'insufficient' && missing.length > 0 && [h('h3', null, t('ai.needTitle')), needBlock(missing)],
    matrix.length > 0 && outcome !== 'clean' && [h('h3', null, t('ai.matrixTitle')), demandMatrix(matrix)],
    h('h3', null, t(outcome === 'violations' ? 'ai.essenceTitle' : outcome === 'clean' ? 'ai.groundsTitle' : 'ai.analysisTitle')),
    h('div', { class: 'ai-text' }, richText(ai.analysis)),
    outcome !== 'insufficient' && missing.length > 0 && [h('h3', null, t('ai.needTitle')), needBlock(missing)],
    matrix.length > 0 && outcome === 'clean' && h('details', { class: 'ai-checks' }, h('summary', null, t('ai.matrixTitle'), ` (${matrix.length})`), demandMatrix(matrix)),
    proc.length > 0 && [h('h3', null, t(outcome === 'violations' ? 'ai.articlesTitle' : 'ai.normsTitle')), normCards(proc)],
    prof.length > 0 && [h('h3', null, t('ai.profileTitle')), normCards(prof)]);
  const meta = h('article', { class: 'card ai-card ai-run' },
    h('h2', null, '🧪 ', t('ai.runTitle')),
    h('p', { class: 'muted small' }, t('ai.scenario.' + (srv.scenario || 'both'))),
    checksBlock(ai),
    (c.category || c.branch || c.adilet_section) && h('dl', { class: 'ai-class' },
      h('dt', null, t('ai.category')), h('dd', null, c.category || '—'),
      h('dt', null, t('ai.branch')), h('dd', null, c.branch || '—'),
      h('dt', null, t('ai.section')), h('dd', null, c.adilet_section || '—')),
    h('div', { class: 'btn-row' },
      copyBtnPrimary(withAiMark(srv.output), t('ai.copyAll')),
      h('button', { class: 'btn', type: 'button', onclick: () => downloadText(withAiMark(srv.output), t('file.ai')) }, t('ai.downloadAll'))),
    h('p', { class: 'muted small' }, engineLine(srv)));
  const tail = ai.draft_document ? h('article', { class: 'card' },
    h('h2', null, t(draftTitleKey(d.target))),
    h('p', { class: 'muted small' }, t('res.fillNote')),
    h('pre', { class: 'draft', id: 'draft' }, ai.draft_document),
    draftDisclaimer(),
    h('div', { class: 'btn-row' },
      copyBtnPrimary(ai.draft_document),
      h('button', { class: 'btn', type: 'button', onclick: () => downloadText(ai.draft_document, draftFile) }, t('btn.download')),
      h('button', { class: 'btn ghost', type: 'button', onclick: resetLawyer }, t('btn.newAnalysis'))))
    : h('article', { class: 'card advice-card' },
      h('h2', null, t('ai.adviceTitle')),
      h('p', null, t(outcome === 'clean' ? 'ai.noDraft.clean' : 'ai.noDraft.insufficient')),
      h('div', { class: 'btn-row' }, h('button', { class: 'btn ghost', type: 'button', onclick: resetLawyer }, t('btn.newAnalysis'))));
  return [verdict, tail, meta];
}

/* «Support» after a result: a small plaque with the glowing button, leading to #support. */
function donatePlaque(key) {
  return h('aside', { class: 'donate-plaque' }, h('p', null, t(key)),
    h('a', { class: 'btn-donate-glow', href: '#support' }, h('span', { 'aria-hidden': 'true' }, '❤'), ' ', t('foot.supportPlain')));
}

function renderResult(d, srv) {
  lastAnalysis = { d, srv };
  const box = $('#law-result');
  const savedNote = srv.doc_id && h('p', { class: 'note ok-note small saved-note' },
    '💾 ', t('res.saved'), ' ', h('a', { href: '#account' }, t('res.savedLink')));
  const notice = srv.notice && h('p', { class: 'note pii small' }, srv.notice);
  box.replaceChildren(...[notice, savedNote].filter(Boolean), ...renderAiResult(srv, d), donatePlaque('donate.plaque'));
  box.hidden = false;
}

/* HTTP 503 «ai_unavailable»: the language model gave no answer. An honest notice in the user's language instead of
   any substitute; «Повторить запрос» sends the same (already anonymised) request again. */
function renderAiUnavailable(payload, d, focus = true) {
  lastAnalysis = { d, payload, unavailable: true };
  const retry = h('button', { class: 'btn primary', type: 'button', onclick: () => runAnalysis(payload, d) },
    '↻ ', t('ai.unavailable.retry'));
  $('#law-result').replaceChildren(
    h('article', { class: 'card ai-unavailable', role: 'alert' },
      h('h2', null, '⏳ ', t('ai.unavailable.title')),
      h('p', null, t('ai.unavailable.text')),
      h('div', { class: 'btn-row' }, retry,
        h('button', { class: 'btn ghost', type: 'button', onclick: backToWizard }, t('ai.unavailable.edit')))));
  $('#law-result').hidden = false;
  if (focus) retry.focus({ preventScroll: true });
}
function backToWizard() {
  lastAnalysis = null;
  $('#law-result').hidden = true;
  $('#law-wizard').hidden = false;
  updateAnalyzeButton();
}

function resetLawyer() {
  lastAnalysis = null;
  $('#law-result').hidden = true;
  $('#law-progress').hidden = true;
  $('#law-wizard').hidden = false;
  $('#law-consent').checked = false;
  updateAnalyzeButton();
  window.scrollTo({ top: 0, behavior: 'smooth' });
}

/* REAL progress of the AI run (POST /api/lawyer/analyze-stream, Server-Sent Events). A stage lights up ONLY when the
   server reports it: sanitize (the server's Zero-PII pass) -> extract (context + scenario of the dispute) -> qualify
   (the single deterministic Gemini pass) -> verify (adilet.zan.kz links, Criminal Code guard, Zero-PII, AI marking). There is no animation of its own: the one timer
   below is a clock that shows how many seconds the running stage has been waiting — it never changes a stage. */
const PROGRESS_STEPS = ['sanitize', 'extract', 'qualify', 'verify'];
let waitClock = null;
const stepSecs = (since) => Math.max(0, Math.round((Date.now() - Number(since)) / 1000));
function renderProgress() {
  $('#progress-list').replaceChildren(...PROGRESS_STEPS.map((s) => h('li', { 'data-step': s },
    h('span', { class: 'prog-label', 'data-i18n': 'prog.' + s }, t('prog.' + s)),
    h('span', { class: 'prog-time', 'aria-live': 'off' }))));
  $('#law-progress').hidden = false;
}
function tickClock() {
  for (const li of $$('#progress-list li.run')) $('.prog-time', li).textContent = t('prog.wait', { n: stepSecs(li.dataset.since) });
  tickQueue();
}
function setStep(step, status) {                     // called ONLY for a real `step` event (or the local start)
  const li = $(`#progress-list li[data-step="${step}"]`);
  if (!li) return;
  if (queuedSince && step !== 'sanitize') queuedSince = 0;   // a real stage moved on: the queue is over
  li.className = ({ running: 'run', done: 'done', skipped: 'skip' })[status] || '';
  if (status === 'running') li.dataset.since = String(Date.now());
  const time = $('.prog-time', li);
  if (status === 'skipped') time.textContent = t('prog.skipped');
  else if (status === 'done') time.textContent = li.dataset.since ? t('prog.took', { n: stepSecs(li.dataset.since) }) : '';
  tickClock();
}
/* Peak load (SSE `queued`, a packet every 5 s): every AI key rests after a 429 (or Google is overloaded) and the
   server waits patiently for a free channel, up to 10 min — an honest «in the queue» line with a live mm:ss clock of
   the whole run (ticks every second, also between the packets); no stage is faked, the line goes away with the next
   real stage event. */
let queuedSince = 0;
let queueLen = 0;
let runStartedAt = 0;
const mmss = (ms) => {
  const s = Math.max(0, Math.floor(ms / 1000));
  return `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;
};
function tickQueue() {
  const p = $('#prog-queue');
  if (!queuedSince) { p.hidden = true; p.textContent = ''; return; }
  p.textContent = t('prog.queued', { t: mmss(Date.now() - (runStartedAt || queuedSince)) })
    + (queueLen > 0 ? t('prog.queueLen', { n: queueLen }) : '');
  p.hidden = false;
}
function setQueued(data) {
  if (!data || data.stage !== 'queued') return;
  if (!queuedSince) queuedSince = Date.now();
  queueLen = Math.max(0, Math.floor(Number(data.queue_len) || 0));
  tickQueue();
}
function stopProgress() {
  clearInterval(waitClock);
  waitClock = null;
  queuedSince = 0;
  queueLen = 0;
  tickQueue();
  $('#law-progress').hidden = true;
}

/* Reads the SSE stream of a POST (EventSource can only GET). Returns {ok: true, event: 'result'|'error', data},
   {ok: false, status, data} for a plain JSON answer before the stream (401 / 403 / 400 / 429 / sleep 503), or null
   when the connection broke. `onStep(step, status)` is called for every `step` event as it arrives. */
async function streamAnalysis(payload, onStep, onQueued = () => {}) {
  let res;
  try {
    res = await fetch('/api/lawyer/analyze-stream', {
      method: 'POST', credentials: 'same-origin', cache: 'no-store', body: JSON.stringify(payload),
      headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream', 'X-Lang': LANG } });
  } catch (_) { return null; }
  if (!res.ok || !(res.headers.get('content-type') || '').startsWith('text/event-stream')) {
    let data = null;
    try { data = await res.json(); } catch (_) { /* empty body */ }
    if (res.status === 503 && data && data.sleep && !sleepOn) { sleepOn = true; applySleep(); }
    if (res.status === 403 && data && data.code === 'consent_required' && user) { user.consent_current = false; renderUser(); }
    if (res.status === 403 && data && data.code === 'smas_disabled') { smasOff = true; applySmas(); }
    return { ok: false, status: res.status, data };
  }
  const reader = res.body.getReader();
  const dec = new TextDecoder();
  let buf = '';
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true }).replace(/\r\n/g, '\n');
      let cut;
      while ((cut = buf.indexOf('\n\n')) >= 0) {
        const block = buf.slice(0, cut);
        buf = buf.slice(cut + 2);
        let event = 'message';
        const lines = [];
        for (const line of block.split('\n')) {
          if (line.startsWith('event:')) event = line.slice(6).trim();
          else if (line.startsWith('data:')) lines.push(line.slice(5).replace(/^ /, ''));
        }
        if (!lines.length) continue;                 // «: ping» keep-alive comments
        let data;
        try { data = JSON.parse(lines.join('\n')); } catch (_) { continue; }
        if (event === 'step') onStep(data.step, data.status);
        else if (event === 'queued') onQueued(data);
        else if (event === 'result' || event === 'error') {
          reader.cancel().catch(() => {});
          return { ok: true, event, data };
        }
      }
    }
  } catch (_) { /* the connection broke */ }
  return null;
}

/* One run of the AI Response Analyzer — STRICTLY the AI: there is no local / template substitute. When the model
   gives no answer (overloaded, quota, timeout, invalid JSON — after the server's flash / hydrogen retries) the
   stream ends with `error` «ai_unavailable»: nothing was saved, the daily limit was not charged, and the progress
   gives way at once to the honest card with «Повторить запрос» (the SAME request again). */
async function runAnalysis(payload, d) {
  const msg = $('#law-msg');
  $('#analyze').disabled = true;
  $('#law-wizard').hidden = true;
  $('#law-result').hidden = true;
  renderProgress();
  runStartedAt = Date.now();                         // the mm:ss clock of the queue line counts from here
  setStep('sanitize', 'running');                    // the local pass is done; the server reports its own one
  waitClock = setInterval(tickClock, 1000);          // the visible seconds counter only
  window.scrollTo({ top: 0, behavior: 'smooth' });
  const out = await streamAnalysis(payload, setStep, setQueued);
  stopProgress();
  updateAnalyzeButton();
  if (out && out.ok && out.event === 'error') {
    if (out.data.code === 'ai_unavailable') { renderAiUnavailable(payload, d); return; }   // no substitute text
    if (out.data.code === 'smas_disabled') { smasOff = true; applySmas(); }   // switched on while the run waited
    $('#law-wizard').hidden = false;
    msg.textContent = out.data.message || t('err.network');
    return;
  }
  if (!out) {                                        // the stream broke: the run may still finish into the cabinet
    $('#law-wizard').hidden = false;
    msg.textContent = t('prog.cut');
    cabinetDirty = true;
    return;
  }
  const gate = out.ok ? { ok: true, status: 200, data: out.data } : out;
  if (!gate.ok) {
    $('#law-wizard').hidden = false;
    if (gate.status === 429) { msg.textContent = apiError(gate); return; }   // daily AI limit: nothing charged
    if (gate.status === 409) { msg.textContent = apiError(gate); return; }   // the previous run is still going
    if (gate.status === 401) user = null;
    else if (gate.data && gate.data.code === 'verification_required' && user) user.contact_verified = false;
    lockDismissed = false;
    renderUser();
    msg.textContent = apiError(gate);
    $('#law-lock').scrollIntoView({ behavior: 'smooth', block: 'center' });
    return;
  }
  if (user) { user.daily_requests_used = gate.data.daily_requests_used; $('#p-used').textContent = user.daily_requests_used; }
  if (gate.data.status === 'out_of_scope') { renderOutOfScope(gate.data); return; }   // nothing was saved
  renderResult(d, gate.data);
  cabinetDirty = true;                             // the archive has a new record
}

$('#analyze').addEventListener('click', async () => {
  const msg = $('#law-msg');
  if (!$('#law-consent').checked) { msg.textContent = t('law.needConsent'); return; }
  refreshPreview();
  // ONLY the final text of the preview (auto-cleaned + the user's manual clean-up) goes further.
  // One last pass of the shredder over it: if it still finds something (e.g. a phone typed back in
  // by hand), the preview is updated and the user must look again — what is sent == what was seen.
  const own = $('#own-name').value;
  let changed = false;
  const final = {};
  for (const w of Object.keys(docs)) {
    const cur = currentText(w);
    const again = PII.clean(cur, own).text;
    if (again !== cur) { commitTap(w); setText(w, again); changed = true; }
    final[w] = again.trim();
  }
  if (changed) {
    renderPreview();
    untickConsent();
    msg.textContent = t('law.recheck');
    $('#preview').open = true;
    $('#preview').scrollIntoView({ behavior: 'smooth', block: 'start' });
    return;
  }
  if (!$('#law-consent').checked) { msg.textContent = t('law.needConsent'); return; }
  // the response OR (from scratch) the described situation: at least one of them is needed
  const text = final.resp.length >= 30 ? final.resp : '';
  if (!text && final.app.length < 30) { msg.textContent = t('law.needEither'); return; }
  msg.textContent = '';
  // SMAS «under revision»: whatever the select says (even an option re-valued through DevTools) — never sent
  if ($('#d-target').value === 'smas' && smasOff && !(user && user.is_admin)) {
    $('#d-target').value = 'complaint';
    applySmas();
    msg.textContent = t('smas.unavailable');
    toast(t('smas.unavailable'));
    return;
  }
  const d = {
    organ: PII.clean($('#d-organ').value.trim(), own).text,
    appeal: $('#d-appeal').value,
    response: $('#d-response').value,
    target: $('#d-target').value,
    app: final.app,                              // 1. the application — cleaned + checked on this device
  };
  // Only the CLEANED texts are sent — never the PDF files or the original texts. The analysis is the AI's alone.
  runAnalysis({ application: d.app, response: text, authority: d.organ, target_type: d.target,
    appeal_date: d.appeal, response_date: d.response }, d);
});

/* The request is outside the platform's specialisation (criminal, offences, labour, tax, land, financial
   calculations / civil disputes): no analysis, no draft — a polite notice in the user's language. */
function renderOutOfScope(srv) {
  lastAnalysis = null;
  $('#law-result').replaceChildren(
    h('article', { class: 'card scope-card', role: 'alert' },
      h('h2', null, '⚖️ ', t('scope.title')),
      h('p', null, srv.notice || t('scope.text')),             // names the area in plain words (server, user's language)
      h('p', { class: 'muted small' }, t('scope.inScope')),
      h('div', { class: 'btn-row' }, h('button', { class: 'btn', type: 'button', onclick: resetLawyer }, t('btn.newAnalysis')))));
  $('#law-result').hidden = false;
}

/* ================================================================ personal cabinet (Zero-PII archive) */
var cabTab = 'apps';                                 // var: renderUser() may touch these early
var cabDocs = null, cabSos = null, cabinetDirty = true;
async function loadCabinet(force = false) {
  $('#cabinet').hidden = !user;
  if (!user) return;
  if (!force && !cabinetDirty && cabDocs) { renderCabinet(); return; }
  const [docs, sos] = await Promise.all([api('me/docs'), api('me/sos')]);
  cabDocs = docs.ok ? docs.data : [];
  cabSos = sos.ok ? sos.data : { created: [], closed: [] };
  cabinetDirty = false;
  renderCabinet();
}
function docTarget(x) { return t(({ smas: 'opt.claim', application: 'opt.application' })[x.target_type] || 'opt.complaint'); }
function copyBtn(text, label) {
  return h('button', { class: 'btn small', type: 'button', onclick: () => copyText(text).then(() => toast(t('toast.copied')), () => toast(t('toast.copyFail'))) }, label || t('btn.copy'));
}
async function deleteDoc(id) {
  if (!confirm(t('cab.deleteConfirm'))) return;
  const r = await api(`me/docs/${id}`, { method: 'DELETE' });
  if (!r.ok) { toast(apiError(r)); return; }
  toast(t('cab.deleted'));
  loadCabinet(true);
}
function docCard(x, parts) {
  return h('details', { class: 'cab-item' },
    h('summary', null, h('b', null, x.title), h('span', { class: 'muted small' }, ' · ', fmtDateTime(x.created_at), x.authority ? ' · ' + x.authority : '')),
    ...parts,
    h('div', { class: 'btn-row' },
      h('button', { class: 'btn small danger-inline', type: 'button', onclick: () => deleteDoc(x.id) }, t('me.delete'))));
}
function textBlock(title, text) {
  return h('section', { class: 'cab-text' }, h('h4', null, title), h('pre', { class: 'draft' }, text), h('div', { class: 'btn-row' }, copyBtn(text)));
}
function sosRow(a) {
  const st = a.status === 'resolved' ? 'cab.statusResolved' : 'cab.statusActive';
  return h('li', { class: 'cab-sos' },
    h('div', null, h('b', null, t('sos.cat.' + a.category)), ' · ', regionName(a.region),
      h('span', { class: 'tag ' + (a.status === 'resolved' ? 'ok-tag' : '') }, t(st))),
    h('div', { class: 'muted small' }, '📍 ', a.landmark, ' · ', fmtDateTime(a.created_at)),
    h('a', { href: `#sos/${a.status === 'resolved' ? 'report' : 'signal'}/${a.id}` }, t('cab.open')));
}
function renderCabinet() {
  if (!user || !cabDocs) return;
  $$('#cabinet .cab-tabs button').forEach((b) => b.classList.toggle('active', b.dataset.cab === cabTab));
  const body = $('#cab-body');
  const empty = (key) => h('p', { class: 'muted' }, t(key));
  if (cabTab === 'apps') {
    const items = cabDocs.filter((x) => x.application);
    body.replaceChildren(...(items.length ? items.map((x) => docCard(x, [textBlock(t('cab.application'), x.application)])) : [empty('cab.noApps')]));
  } else if (cabTab === 'answers') {
    body.replaceChildren(...(cabDocs.length ? cabDocs.map((x) => docCard(x, [
      h('p', { class: 'muted small' }, docTarget(x)),
      textBlock(t('cab.response'), x.response),
      x.output && textBlock(t('cab.output'), withAiMark(x.output)),
    ].filter(Boolean))) : [empty('cab.noDocs')]));
  } else {
    const s = cabSos || { created: [], closed: [] };
    body.replaceChildren(
      h('h4', null, t('cab.myAlerts'), ` (${s.created.length})`),
      s.created.length ? h('ul', { class: 'cab-list' }, s.created.map(sosRow)) : empty('cab.noAlerts'),
      h('h4', null, t('cab.myReports'), ` (${s.closed.length})`),
      s.closed.length ? h('ul', { class: 'cab-list' }, s.closed.map(sosRow)) : empty(user.can_close_reports ? 'cab.noReports' : 'cab.noReportsHint'),
    );
  }
}
$$('#cabinet .cab-tabs button').forEach((b) => b.addEventListener('click', () => { cabTab = b.dataset.cab; renderCabinet(); }));

/* ================================================================ feed */
let feedItems = [];
let feedLoaded = false;
let feedFilter = null;
let tagList = [];

function renderTags() {
  const selected = new Set($$('#s-tags .chip.on').map((b) => b.dataset.tag));
  // the stored tag stays canonical (Russian) in data-tag; only the label is translated
  $('#s-tags').replaceChildren(...tagList.map((tag) => h('button', {
    type: 'button', class: 'chip' + (selected.has(tag) ? ' on' : ''), 'data-tag': tag, 'aria-pressed': String(selected.has(tag)),
    onclick: (e) => {
      const b = e.currentTarget;
      const on = !b.classList.contains('on');
      if (on && $$('#s-tags .chip.on').length >= 4) return toast(t('share.maxTags'));
      b.classList.toggle('on', on);
      b.setAttribute('aria-pressed', String(on));
    },
  }, tagLabel(tag))));
}
async function loadTags() {
  const r = await api('victories/tags');
  tagList = r.ok ? r.data : [];
  renderTags();
}

function renderFeed() {
  if (!feedLoaded) return;
  const used = [...new Set(feedItems.flatMap((v) => v.tags))];
  $('#feed-filter').replaceChildren(
    h('button', { type: 'button', class: 'chip' + (feedFilter ? '' : ' on'), onclick: () => { feedFilter = null; renderFeed(); } }, t('feed.all')),
    ...used.map((tag) => h('button', { type: 'button', class: 'chip' + (feedFilter === tag ? ' on' : ''), onclick: () => { feedFilter = tag; renderFeed(); } }, tagLabel(tag))),
  );
  const items = feedFilter ? feedItems.filter((v) => v.tags.includes(feedFilter)) : feedItems;
  const list = $('#feed-list');
  if (!items.length) { list.replaceChildren(h('p', { class: 'muted' }, t('feed.empty'))); return; }
  list.replaceChildren(...items.map((v) => {
    const tr = demoCase(v);              // translated text of the illustrative starter cases
    return h('article', { class: 'vcard', id: `victory-${v.id}` },
      h('div', { class: 'vhead' },
        h('div', null,
          h('h3', null, (tr && tr.title) || v.title || t('feed.defaultTitle')),
          h('div', { class: 'vtags' },
            v.is_demo && h('span', { class: 'tag demo', title: t('feed.demoHint') }, t('feed.demo')),
            v.tags.map((tag) => h('span', { class: 'tag' + (tag === 'В процессе' ? ' live' : '') }, tagLabel(tag)))),
        ),
        h('span', { class: 'vdate' }, fmtDate(new Date(v.created_at))),
      ),
      h('div', { class: 'compare' },
        h('div', { class: 'side before' }, h('small', null, t('feed.before')), PII.highlight((tr && tr.before) || v.before)),
        h('div', { class: 'arrow', 'aria-hidden': 'true' }, '→'),
        h('div', { class: 'side after' }, h('small', null, t('feed.after')), PII.highlight((tr && tr.after) || v.after)),
      ),
    );
  }));
  const vm = routeKey().match(VICTORY_RE);         // /victories/{id}: scroll to that story
  const vt = vm && document.getElementById(`victory-${vm[1]}`);
  if (vt) { vt.classList.add('focus'); vt.scrollIntoView({ block: 'start' }); }
}

async function loadFeed() {
  const r = await api('victories?limit=100');
  if (!r.ok) { if (!seoPage()) $('#feed-list').replaceChildren(h('p', { class: 'msg' }, t('feed.loadFail'))); return; }
  seoDone();
  feedItems = r.data;
  feedLoaded = true;
  renderFeed();
}

$('#share-consent').addEventListener('change', (e) => { $('#share-submit').disabled = !e.target.checked; });
$('#share-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  if (victBlocked()) { toast(t('share.closed')); applyModules(); return; }
  const msg = $('#share-msg');
  msg.className = 'msg';
  if (!$('#share-consent').checked) { msg.textContent = t('share.needConsent'); return; }
  const totals = { iin: 0, phone: 0, email: 0, case: 0, addr: 0, fio: 0, dob: 0, doc: 0 };
  for (const sel of ['#s-title', '#s-before', '#s-after']) {
    const r = PII.clean($(sel).value);
    $(sel).value = r.text;
    for (const k in totals) totals[k] += r.counts[k];
  }
  const removed = Object.values(totals).reduce((a, b) => a + b, 0);
  const banner = $('#share-pii');
  banner.hidden = !removed;
  if (removed) banner.textContent = t('share.cleaned', { list: PII.describe(totals) });

  const title = $('#s-title').value.trim(), before = $('#s-before').value.trim(), after = $('#s-after').value.trim();
  if (title.length < 3) { msg.textContent = t('share.needTitle'); return; }
  if (before.length < 10 || after.length < 10) { msg.textContent = t('share.needBody'); return; }
  if (removed) return;

  const tags = $$('#s-tags .chip.on').map((b) => b.dataset.tag);
  $('#share-submit').disabled = true;
  try {
    const r = await postJson('victories', { title, before, after, tags, consent: true });
    // 422 content_rejected: the text stays in the form — the author can fix it or appeal
    if (!r.ok) { msg.textContent = r.status === 401 ? t('err.session') : apiError(r); return; }
    e.target.reset();
    $$('#s-tags .chip.on').forEach((b) => { b.classList.remove('on'); b.setAttribute('aria-pressed', 'false'); });
    banner.hidden = true;
    msg.className = 'msg ok';
    msg.textContent = r.status === 202 ? t('share.pending') : t('share.done');
    feedFilter = null;
    await loadFeed();
  } catch (_) {
    msg.textContent = t('err.network');
  } finally {
    $('#share-submit').disabled = !$('#share-consent').checked;
  }
});

/* ================================================================ SOS: Paws («SOS: Хвостатые»)
   Region: suggested by /api/geo/detect (the server looks the IP up in RAM and drops it), or chosen
   by hand and remembered only in this browser. Contacts are shown to signed-in users only. */
let sosCfg = null;
let sosRegion = null;
let sosGeo = 'none';             // auto | saved | none
let sosScope = 'region';         // region | all
let sosView = 'active';          // active | reports («Before → After» rescue photo reports)
let sosItems = [];
let sosLoaded = false;
let sosResult = null;            // verified | invalid | unsubscribed (from the e-mail links)
let sosSubTab = 'email';

const regionName = (code) => {
  const r = sosCfg && sosCfg.regions.find((x) => x.code === code);
  return r ? r[LANG] : code;
};
async function loadSosConfig() {
  if (sosCfg) return sosCfg;
  const r = await api('sos/config');
  if (r.ok) sosCfg = r.data;
  return sosCfg;
}
async function detectRegion() {
  try {
    const saved = localStorage.getItem('khalen_sos_region');
    if (saved) { sosRegion = saved; sosGeo = 'saved'; return; }
  } catch (_) { /* storage blocked */ }
  const r = await api('geo/detect');
  if (r.ok && r.data.region) { sosRegion = r.data.region; sosGeo = 'auto'; }
}
function fillRegionSelect(sel, value, withPlaceholder) {
  if (!sosCfg) return;
  sel.replaceChildren(
    ...(withPlaceholder ? [h('option', { value: '' }, t('sos.chooseRegion'))] : []),
    ...sosCfg.regions.map((r) => h('option', { value: r.code }, r[LANG])),
  );
  sel.value = value || '';
}
function renderSosStatic() {
  if (!sosCfg) return;
  fillRegionSelect($('#sos-region'), sosRegion, true);
  $('#sos-geo-note').textContent = t(sosGeo === 'auto' ? 'sos.geoAuto' : sosGeo === 'saved' ? 'sos.geoSaved' : 'sos.geoNone');
  const cat = $('#sos-category').value;
  $('#sos-category').replaceChildren(...sosCfg.categories.map((c) => h('option', { value: c }, t('sos.cat.' + c))));
  if (cat) $('#sos-category').value = cat;
  $('#sos-new-guest').hidden = !!user;
  $('#sos-form').hidden = !user;
  applyModules();
  $$('#sos-sub .seg button').forEach((b) => b.classList.toggle('active', b.dataset.sub === sosSubTab));
  $('#sos-sub-form').hidden = sosSubTab !== 'email';
  renderTelegramTab();
  if (sosSubTab === 'email' && !sosCfg.email) { $('#sos-sub-msg').textContent = t('sos.mailOff'); }
  const res = $('#sos-result');
  res.hidden = !sosResult;
  res.textContent = sosResult ? t('sos.' + sosResult) : '';
  res.classList.toggle('pii', sosResult === 'invalid');
}
/* Telegram tab: a deep link t.me/<bot>?start=<lang>_<region> — the bot subscribes the chat to the region
   chosen on the site at once (other regions / languages can be picked in the bot with /start). */
function renderTelegramTab() {
  const tg = $('#sos-tg');
  tg.hidden = sosSubTab !== 'telegram';
  const bot = sosCfg && sosCfg.telegram_bot;
  tg.className = bot ? 'tg-box' : 'note pii';
  if (!bot) { tg.textContent = t('sos.tgSoon'); return; }
  const href = `https://t.me/${encodeURIComponent(bot)}` + (sosRegion ? `?start=${LANG}_${sosRegion}` : '');
  tg.replaceChildren(
    h('ol', { class: 'tg-steps' },
      h('li', null, t('sos.tgStep1', { bot: '@' + bot })),
      h('li', null, sosRegion ? t('sos.tgStep2Region', { region: regionName(sosRegion) }) : t('sos.tgStep2')),
      h('li', null, t('sos.tgStep3'))),
    h('a', { class: 'btn primary tg-btn', href, target: '_blank', rel: 'noopener' },
      h('span', { class: 'tg-plane', 'aria-hidden': 'true' }, '➤'), t('sos.tgOpen', { bot: '@' + bot })),
    h('p', { class: 'muted small' }, t('sos.tgPrivacy')),
  );
}
/* ---- routes: #sos/active (= #sos), #sos/reports, #sos/signal/{id}, #sos/report/{id} */
let sosRoute = { page: 'active' };   // set by route() from the address
let sosDetail = null;                 // the record shown as a full page
const sosListScroll = {};             // list page -> scrollY, restored on «← Back to the list»
const SOS_SCOPE_KEY = 'khalen_sos_scope';
try { if (localStorage.getItem(SOS_SCOPE_KEY) === 'all') sosScope = 'all'; } catch (_) { /* storage blocked */ }
function setSosScope(s) {
  sosScope = s;
  try { localStorage.setItem(SOS_SCOPE_KEY, s); } catch (_) { /* private mode */ }
  loadSosFeed();
}
const sosPageUrl = (a) => (a.report ? `${location.origin}/sos/report/${a.id}` : `${location.origin}/#sos/signal/${a.id}`);
function openSosRecord(a) {
  sosListScroll[sosView] = window.scrollY;
  location.hash = `#sos/${a.report ? 'report' : 'signal'}/${a.id}`;
}
function renderSosFeed() {
  if (!sosLoaded) return;
  $('#sos-scope').replaceChildren(
    h('button', { type: 'button', class: 'chip' + (sosScope === 'region' ? ' on' : ''), 'aria-pressed': String(sosScope === 'region'), onclick: () => setSosScope('region') },
      sosRegion ? `${t('sos.scopeRegion')}: ${regionName(sosRegion)}` : t('sos.scopeRegion')),
    h('button', { type: 'button', class: 'chip' + (sosScope === 'all' ? ' on' : ''), 'aria-pressed': String(sosScope === 'all'), onclick: () => setSosScope('all') }, t('sos.scopeAll')),
  );
  $$('#sos-tabs a').forEach((b) => {
    b.classList.toggle('active', b.dataset.view === sosView);
    if (b.dataset.view === sosView) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current');
  });
  $('#sos-archive-head').hidden = sosView !== 'reports';
  $('#sos-forms').hidden = sosView !== 'active';        // the forms live on the main (active) page
  $('#sos-tab-note').textContent = t(sosView === 'active' ? 'sos.tabActiveNote' : 'sos.tabReportsNote');
  // signed-in but not a registry volunteer / shelter: explain how to get the right to close alerts
  const hint = $('#sos-close-hint');
  hint.hidden = !(user && sosView === 'active' && !user.can_close_reports);
  hint.textContent = t('sos.closeOnly');
  const list = $('#sos-list');
  if (!sosItems.length) {
    list.replaceChildren(h('p', { class: 'muted' }, t(sosView === 'active' ? 'sos.empty' : 'sos.reportsEmpty')));
    return;
  }
  list.replaceChildren(...sosItems.map((a) => clickableCard(a.report ? reportCard(a) : activeCard(a), a)),
    ...(sosHasMore ? [h('div', { class: 'more-row' },     // replaceChildren would print a bare «false»
      h('button', { class: 'btn ghost', type: 'button', onclick: (e) => { e.target.disabled = true; loadSosFeed(true); } }, t('sos.more')))] : []));
}
const sosThumbs = (list) => list && list.length > 0 && h('div', { class: 'sos-photos' }, list.map((src) => h('button', {
  type: 'button', class: 'sos-thumb', 'aria-label': t('sos.photoAlt'), onclick: () => openLightbox(src),
}, h('img', { src, alt: t('sos.photoAlt'), loading: 'lazy', decoding: 'async' }))));
function activeCard(a) {
  return h('article', { class: `vcard sos-card cat-${a.category}` },
    h('div', { class: 'vhead' },
      h('div', null,
        h('h3', { class: 'sos-cat' }, t('sos.cat.' + a.category)),
        h('div', { class: 'vtags' },
          h('span', { class: 'tag' }, regionName(a.region)),
          a.mine && h('span', { class: 'tag demo' }, t('sos.mine')))),
      h('span', { class: 'vdate' }, fmtDateTime(a.created_at)),
    ),
    h('p', { class: 'sos-landmark' }, '📍 ', a.landmark),
    h('p', null, PII.highlight(a.description)),
    sosThumbs(a.photos),
    a.contact_info
      ? h('p', { class: 'sos-contact' }, '📞 ', a.contact_info)
      : h('p', { class: 'muted small' }, h('a', { class: 'sos-login-link', href: '#account' }, t('sos.contactHidden'))),
    h('div', { class: 'btn-row' },
      openFullBtn(a),
      a.can_report && h('button', { class: 'btn small primary', type: 'button', onclick: () => openReport(a) }, t('sos.btnReport')),
      a.can_delete && h('button', { class: 'btn small danger-inline', type: 'button', onclick: () => adminDeleteSos(a.id) }, t('sos.adminDelete'))),
  );
}
const openFullBtn = (a) => h('a', { class: 'btn small', href: `#sos/${a.report ? 'report' : 'signal'}/${a.id}`,
  onclick: (e) => { e.preventDefault(); openSosRecord(a); } }, t('sos.openFull'));
/* the whole card opens the full page; buttons, links and photos inside keep their own action */
function clickableCard(card, a) {
  card.classList.add('sos-clickable');
  card.addEventListener('click', (e) => {
    if (e.target.closest('button, a, input, select, textarea') || String(window.getSelection() || '')) return;
    openSosRecord(a);
  });
  return card;
}
/* «Before → After»: the original alert (photos + situation) next to the rescue photo report. No contacts. */
function reportCard(a) {
  const r = a.report;
  return h('article', { class: 'vcard sos-card report-card' },
    h('div', { class: 'vhead' },
      h('div', null,
        h('h3', null, t('sos.cat.' + a.category)),
        h('div', { class: 'vtags' },
          h('span', { class: 'tag' }, regionName(a.region)),
          h('span', { class: 'tag ok-tag' }, '💚 ', t('sos.resolved')))),
      h('span', { class: 'vdate' }, fmtDateTime(r.resolved_at)),
    ),
    h('div', { class: 'ba' },
      h('section', { class: 'ba-col ba-before' },
        h('div', { class: 'ba-label' }, t('sos.before')),
        sosThumbs(a.photos),
        h('p', { class: 'sos-landmark' }, '📍 ', a.landmark),
        h('p', null, PII.highlight(a.description)),
        h('p', { class: 'muted small' }, fmtDateTime(a.created_at))),
      h('div', { class: 'ba-arrow', 'aria-hidden': 'true' }, '→'),
      h('section', { class: 'ba-col ba-after' },
        h('div', { class: 'ba-label' }, t('sos.after')),
        sosThumbs(r.photos),
        h('p', null, PII.highlight(r.text)),
        h('p', { class: 'muted small' }, t(r.by_author ? 'sos.byAuthor' : 'sos.byVolunteer'), ' · ', fmtDateTime(r.resolved_at)))),
    h('div', { class: 'btn-row' },
      openFullBtn(a),
      a.can_delete && h('button', { class: 'btn small danger-inline', type: 'button', onclick: () => adminDeleteReport(a.id) }, t('sos.adminDeleteReport')),
      a.can_delete && h('button', { class: 'btn small danger-inline', type: 'button', onclick: () => adminDeleteSos(a.id) }, t('sos.adminDelete'))),
  );
}

/* ---- one alert / one rescue photo report as a FULL page (~900 px): large uncropped photos, all the meta,
   the author's contact only for an ACTIVE alert and only for signed-in users (the server sends it only then;
   a closed record has no contact in the DB or in the API), «close with a photo report», share, back. */
const sosBigPhotos = (list) => list && list.length > 0 && h('div', { class: 'sos-big-photos' }, list.map((src) => h('button', {
  type: 'button', class: 'sos-big', 'aria-label': t('sos.photoAlt'), onclick: () => openLightbox(src),
}, h('img', { src, alt: t('sos.photoAlt'), decoding: 'async' }))));
function sosMeta(a) {
  const rows = [
    ['sos.metaStatus', a.report ? '💚 ' + t('sos.statusRescued') : '🚨 ' + t('sos.statusActive')],
    ['sos.metaRegion', regionName(a.region)],
    ['sos.metaCategory', t('sos.cat.' + a.category)],
    ['sos.metaLandmark', a.landmark],
    ['sos.metaPublished', fmtDateTime(a.created_at)],
  ];
  if (a.report) rows.push(['sos.metaClosed', fmtDateTime(a.report.resolved_at)]);
  return h('dl', { class: 'sos-meta' }, rows.flatMap(([k, v]) => [h('dt', null, t(k)), h('dd', null, v)]));
}
function sosContactBlock(a) {
  if (a.report) return h('p', { class: 'note small sos-contact-gone' }, '🔒 ', t('sos.contactGone'));
  if (a.contact_info) {
    return h('section', { class: 'sos-contact-box' },
      h('h3', null, t('sos.contactTitle')),
      h('p', { class: 'sos-contact' }, '📞 ', a.contact_info),
      h('p', { class: 'muted small' }, t('sos.contactActiveNote')));
  }
  return h('section', { class: 'sos-contact-box locked' },
    h('h3', null, t('sos.contactTitle')),
    h('p', null, '🔒 ', t('sos.contactHidden')),
    h('a', { class: 'btn small', href: '#account' }, t('share.signin')));
}
function renderSosDetail() {
  const a = sosDetail;
  const box = $('#sos-detail');
  if (!a) return;
  const back = h('button', { class: 'btn ghost small', type: 'button', onclick: sosBackToList }, t('sos.backToList'));
  const share = h('button', { class: 'btn small', type: 'button',
    onclick: () => copyText(sosPageUrl(a)).then(() => toast(t('sos.linkCopied')), () => toast(t('toast.copyFail'))) }, t('sos.shareLink'));
  const head = h('header', { class: 'sos-detail-head' },
    h('div', { class: 'sos-detail-nav' }, back, share),
    h('h1', null, a.report ? '💚 ' : '🚨 ', t('sos.cat.' + a.category)),
    h('p', { class: 'sos-status ' + (a.report ? 'rescued' : 'active') },
      a.report ? t('sos.statusRescued') : t('sos.statusActive')),
    a.mine && h('span', { class: 'tag demo' }, t('sos.mine')));
  let body;
  if (a.report) {
    const r = a.report;
    body = h('div', { class: 'sos-detail-ba' },
      h('section', { class: 'ba-col ba-before' },
        h('div', { class: 'ba-label' }, t('sos.beforeSignal')),
        sosBigPhotos(a.photos),
        h('p', { class: 'sos-landmark' }, '📍 ', a.landmark),
        h('p', { class: 'sos-desc' }, PII.highlight(a.description)),
        h('p', { class: 'muted small' }, t('sos.metaPublished'), ': ', fmtDateTime(a.created_at))),
      h('section', { class: 'ba-col ba-after' },
        h('div', { class: 'ba-label' }, t('sos.afterReport')),
        sosBigPhotos(r.photos),
        h('h3', null, t('sos.volunteerComment')),
        h('p', { class: 'sos-desc' }, PII.highlight(r.text)),
        h('p', { class: 'muted small' }, t(r.by_author ? 'sos.byAuthor' : 'sos.byVolunteer'), ' · ', fmtDateTime(r.resolved_at))));
  } else {
    body = h('div', null,
      sosBigPhotos(a.photos),
      h('h3', null, t('sos.description')),
      h('p', { class: 'sos-desc' }, PII.highlight(a.description)));
  }
  const actions = h('div', { class: 'btn-row sos-detail-actions' },
    a.can_report && h('button', { class: 'btn primary', type: 'button', onclick: () => openReport(a) }, t('sos.btnReport')),
    a.can_delete && a.report && h('button', { class: 'btn small danger-inline', type: 'button', onclick: () => adminDeleteReport(a.id) }, t('sos.adminDeleteReport')),
    a.can_delete && h('button', { class: 'btn small danger-inline', type: 'button', onclick: () => adminDeleteSos(a.id) }, t('sos.adminDelete')));
  const hint = !a.report && user && !a.can_report && h('p', { class: 'note small sos-close-hint' }, t('sos.closeOnly'));
  box.replaceChildren(h('article', { class: 'card sos-detail-card' + (a.report ? ' report-card' : '') },
    head, sosMeta(a), body, a.report ? null : sosContactBlock(a), a.report ? sosContactBlock(a) : null, actions, hint));
}
async function loadSosDetail(route) {
  const box = $('#sos-detail');
  if (!seoPage()) box.replaceChildren(h('p', { class: 'muted' }, t('sos.loading')));
  const r = await api(`sos/${route.id}`);
  if (sosRoute !== route) return;                 // the user went elsewhere meanwhile
  if (!r.ok && seoPage()) { box.replaceChildren(); return; }   // keep the server's text, no error
  if (r.ok) seoDone();
  if (!r.ok) {
    sosDetail = null;
    box.replaceChildren(h('article', { class: 'card sos-detail-card' },
      h('p', { class: 'msg' }, r.status === 404 ? t('sos.focusGone') : apiError(r)),
      h('button', { class: 'btn ghost small', type: 'button', onclick: sosBackToList }, t('sos.backToList'))));
    return;
  }
  sosDetail = r.data;
  const want = sosDetail.report ? 'report' : 'signal';
  if (route.page !== want) {                      // a closed alert opened by its old «signal» link and vice versa
    syncUrl(`sos/${want}/${sosDetail.id}`);        // clean /sos/report/{id} or /#sos/signal/{id}
    routedKey = `sos/${want}/${sosDetail.id}`;
    route.page = want;
  }
  renderSosDetail();
}
function sosBackToList() {
  const page = sosDetail && sosDetail.report ? 'reports' : (sosRoute.page === 'report' ? 'reports' : 'active');
  location.hash = '#sos/' + page;
}
const SOS_PAGE = 30;             // nothing expires any more — both feeds are loaded page by page
let sosHasMore = false;
function archiveQuery(p, items) {   // keyset cursor = the last card's (created_at | resolved_at, id)
  const last = items[items.length - 1];
  if (last) { p.set('before', last.report ? last.report.resolved_at : last.created_at); p.set('before_id', last.id); }
  return p;
}
async function loadSosFeed(more = false) {
  const p = new URLSearchParams({ view: sosView });
  if (sosScope === 'region' && sosRegion) p.set('region', sosRegion);
  if (more === true) archiveQuery(p, sosItems);
  const r = await api('sos?' + p);
  if (!r.ok) { if (!seoPage()) $('#sos-list').replaceChildren(h('p', { class: 'msg' }, apiError(r) || t('sos.loadFail'))); return; }
  seoDone();
  sosItems = more === true ? sosItems.concat(r.data) : r.data;
  sosHasMore = r.data.length === SOS_PAGE;
  sosLoaded = true;
  renderSosFeed();
}
async function showSos() {
  const route = sosRoute;
  const detail = route.page === 'signal' || route.page === 'report';
  $('#sos-detail').hidden = !detail;
  $('#sos-main').hidden = detail;
  if (detail) window.scrollTo({ top: 0 });
  await loadSosConfig();
  if (!sosRegion) await detectRegion();
  renderSosStatic();
  if (detail) { loadSosDetail(route); return; }
  sosDetail = null;
  const view = route.page === 'reports' ? 'reports' : 'active';
  const back = sosListScroll[view];
  delete sosListScroll[view];
  if (back !== undefined && sosLoaded && sosView === view) {    // «← Back to the list»: same cards, same place
    renderSosFeed();
    window.scrollTo({ top: back });
    return;
  }
  window.scrollTo({ top: 0 });
  sosView = view;
  loadSosFeed();
}
async function adminDeleteSos(id) {
  if (!confirm(t('sos.adminDeleteConfirm'))) return;
  const r = await api(`admin/sos/${id}`, { method: 'DELETE' });
  if (!r.ok) { toast(apiError(r)); return; }
  toast(t('sos.deleted'));
  sosAfterDelete();
  if (location.hash === '#me') loadSosAdmin();
}
async function adminDeleteReport(id) {
  if (!confirm(t('sos.adminDeleteReportConfirm'))) return;
  const r = await api(`admin/sos/${id}/report`, { method: 'DELETE' });
  if (!r.ok) { toast(apiError(r)); return; }
  toast(t('sos.reportDeleted'));
  sosAfterDelete();
  if (location.hash === '#me') loadSosAdmin();
}
function sosAfterDelete() {
  sosLoaded = false;
  if (!$('#view-sos').hidden && !$('#sos-detail').hidden) { sosBackToList(); return; }
  if (!$('#view-sos').hidden) loadSosFeed();
}
function openLightbox(src) {
  $('#lightbox-img').src = src;
  $('#lightbox-img').alt = t('sos.photoAlt');
  $('#lightbox').showModal();
}
$('#lightbox').addEventListener('click', (e) => { if (e.target.id === 'lightbox' || e.target.id === 'lightbox-img') $('#lightbox').close(); });

/* ---- photos: every file is redrawn through <canvas> on the device. A canvas holds only pixels,
   so the exported JPEG carries no EXIF at all (GPS, phone model, serial, capture date are gone);
   the long side is limited to 1280 px and quality 0.82 keeps it around 150–250 KB.
   The server re-encodes it once more with Pillow as a second line of defence. */
const blobToDataUrl = (blob) => new Promise((resolve, reject) => {
  const fr = new FileReader();
  fr.onload = () => resolve(fr.result);
  fr.onerror = () => reject(fr.error);
  fr.readAsDataURL(blob);
});
async function prepPhoto(file) {
  if (!/^image\/(jpeg|png|webp)$/.test(file.type)) throw new Error(t('sos.photoType'));
  if (file.size > 25 * 1024 * 1024) throw new Error(t('sos.photoTooBig'));
  const bmp = await createImageBitmap(file, { imageOrientation: 'from-image' });   // keeps the photo upright
  const scale = Math.min(1, 1280 / Math.max(bmp.width, bmp.height));
  const w = Math.max(1, Math.round(bmp.width * scale)), hgt = Math.max(1, Math.round(bmp.height * scale));
  const canvas = document.createElement('canvas');
  canvas.width = w;
  canvas.height = hgt;
  const ctx = canvas.getContext('2d');
  ctx.fillStyle = '#fff';                       // transparent PNG -> white background
  ctx.fillRect(0, 0, w, hgt);
  ctx.drawImage(bmp, 0, 0, w, hgt);
  bmp.close();
  const blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/jpeg', 0.82));
  if (!blob) throw new Error(t('sos.photoFail'));
  return { dataUrl: await blobToDataUrl(blob), kb: Math.round(blob.size / 1024) };
}
/* one picker per form (alert photos, rescue-report photos): up to 2 canvas-cleaned JPEGs */
function photoPicker(inputSel, previewSel, msgSel) {
  const pick = { list: [] };                    // [{ dataUrl, kb }]
  pick.render = () => $(previewSel).replaceChildren(...pick.list.map((p, i) => h('figure', { class: 'photo-preview' },
    h('img', { src: p.dataUrl, alt: t('sos.photoAlt') }),
    h('figcaption', null, t('sos.photoReady', { kb: p.kb })),
    h('button', { type: 'button', class: 'photo-remove', 'aria-label': t('sos.photoRemove'), title: t('sos.photoRemove'),
      onclick: () => { pick.list.splice(i, 1); pick.render(); } }, '✕'),
  )));
  pick.reset = () => { pick.list = []; pick.render(); };
  pick.urls = () => pick.list.map((p) => p.dataUrl);   // canvas-made JPEGs only — never the original files
  $(inputSel).addEventListener('change', async (e) => {
    const files = [...e.target.files];
    e.target.value = '';                        // the original file is never kept or sent
    const msg = $(msgSel);
    msg.className = 'msg';
    msg.textContent = '';
    for (const f of files) {
      if (pick.list.length >= 2) { msg.textContent = t('sos.photoMax'); break; }
      try {
        pick.list.push(await prepPhoto(f));
      } catch (err) {
        msg.textContent = err && err.message && err.message !== '[object Event]' ? err.message : t('sos.photoFail');
      }
    }
    pick.render();
  });
  return pick;
}
const sosPick = photoPicker('#sos-photos', '#sos-photo-previews', '#sos-msg');
const reportPick = photoPicker('#report-photos', '#report-previews', '#report-msg');

/* ---- closing an alert: ONLY with a «rescue photo report» (1–2 photos + what was done) */
let reportAlertId = null;
function openReport(a) {
  reportAlertId = a.id;
  reportPick.reset();
  $('#report-text').value = '';
  $('#report-count').textContent = '0';
  $('#report-msg').className = 'msg';
  $('#report-msg').textContent = '';
  $('#report-alert').replaceChildren(
    h('b', null, t('sos.cat.' + a.category)), ' · ', regionName(a.region), h('br'), '📍 ', a.landmark);
  $('#report-dlg').showModal();
}
$('#report-cancel').addEventListener('click', () => $('#report-dlg').close());
$('#report-text').addEventListener('input', (e) => { $('#report-count').textContent = e.target.value.length; });
$('#report-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const msg = $('#report-msg');
  msg.className = 'msg';
  const text = $('#report-text').value.trim();
  if (!reportPick.list.length) { msg.textContent = t('sos.reportNeedPhoto'); return; }
  if (text.replace(/\s+/g, ' ').length < 10) { msg.textContent = t('sos.reportNeedText'); return; }
  $('#report-submit').disabled = true;
  try {
    const r = await postJson(`sos/${reportAlertId}/report`, { text, photos: reportPick.urls() });
    if (!r.ok) {
      msg.textContent = r.status === 401 ? t('err.session') : apiError(r);
      if (r.status === 409 || r.status === 404) { if (sosDetail) loadSosDetail(sosRoute); else loadSosFeed(); }
      return;
    }
    $('#report-dlg').close();
    reportPick.reset();
    toast(t('sos.reportDone'));
    sosLoaded = false;                          // both feeds changed
    location.hash = `#sos/report/${reportAlertId}`;   // the fresh «Before → After» page
  } catch (_) {
    msg.textContent = t('err.network');
  } finally {
    $('#report-submit').disabled = false;
  }
});
$('#sos-region').addEventListener('change', (e) => {
  sosRegion = e.target.value || null;
  sosGeo = 'saved';
  try { if (sosRegion) localStorage.setItem('khalen_sos_region', sosRegion); } catch (_) { /* private mode */ }
  sosScope = 'region';
  renderSosStatic();
  loadSosFeed();
});
$('#sos-consent').addEventListener('change', (e) => { $('#sos-submit').disabled = !e.target.checked; });
$('#sos-sub-consent').addEventListener('change', (e) => { $('#sos-sub-submit').disabled = !e.target.checked; });
$$('#sos-sub .seg button').forEach((b) => b.addEventListener('click', () => { sosSubTab = b.dataset.sub; renderSosStatic(); }));
$('#sos-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  if (sosBlocked()) { toast(t('sos.paused')); applyModules(); return; }
  const msg = $('#sos-msg');
  msg.className = 'msg';
  if (!sosRegion) { msg.textContent = t('sos.needRegion'); return; }
  // a confirmed e-mail / Telegram is required (the server checks it too: 403 «contact_required»)
  const needContact = () => msg.replaceChildren(t('sos.needContact'), ' ', h('a', { href: '#account' }, t('nav.profile') + ' →'));
  if (user && !user.contact_verified) { needContact(); return; }
  const body = {
    region: sosRegion, category: $('#sos-category').value, landmark: $('#sos-landmark').value.trim(),
    description: $('#sos-description').value.trim(), contact_info: $('#sos-contact').value.trim(),
    consent: $('#sos-consent').checked,
    photos: sosPick.urls(),
  };
  $('#sos-submit').disabled = true;
  try {
    const r = await postJson('sos', body);
    // 422 content_rejected: the text stays in the form — the author can fix it or appeal
    if (r.data && r.data.code === 'contact_required') { if (user) user.contact_verified = false; needContact(); return; }
    if (!r.ok) { msg.textContent = r.status === 401 ? t('err.session') : apiError(r); return; }
    e.target.reset();
    sosPick.reset();
    sosScope = 'region';
    sosView = 'active';
    if (r.status === 202 && r.data && r.data.id) { sosModStart(r.data); return; }
    msg.className = 'msg ok';
    msg.textContent = t('sos.posted');
    loadSosFeed();
  } catch (_) {
    msg.textContent = t('err.network');
  } finally {
    $('#sos-submit').disabled = !$('#sos-consent').checked;
  }
});
/* The AI check of a new alert runs on the server (up to 5 minutes, the shared Gemini queue included). The page shows
   where it is: «checking» / «in the queue» -> published or rejected; it asks every 4.5 s while the tab is visible. */
const SOS_MOD_POLL = 4500, SOS_MOD_MAX = 330000;
const sosMod = { id: 0, started: 0, timer: null };
function sosModShow(state, data) {
  const box = $('#sos-mod-status');
  box.hidden = false;
  box.className = 'mod-status ' + state;
  $('#sos-mod-appeal').hidden = state !== 'rejected';
  $('#sos-donate').hidden = state !== 'done';
  const text = {
    checking: t('mod.sosChecking'), queued: t('mod.sosQueued'), done: t('mod.sosDone'),
    review: t('mod.sosReview'), rejected: (data && data.detail) || t('mod.sosRejected'), late: t('mod.sosLate'),
  }[state];
  $('#sos-mod-text').textContent = text;
}
function sosModStop() {
  clearTimeout(sosMod.timer);
  sosMod.timer = null;
}
async function sosModPoll() {
  sosMod.timer = null;
  if (!sosMod.id) return;
  if (Date.now() - sosMod.started > SOS_MOD_MAX) { sosModShow('late'); return; }
  if (document.hidden) { sosMod.timer = setTimeout(sosModPoll, SOS_MOD_POLL); return; }
  const r = await api('sos/status/' + sosMod.id).catch(() => null);
  if (r && r.ok) {
    const d = r.data;
    if (d.status === 'ok' || d.status === 'unchecked') { sosModShow('done'); sosMod.id = 0; loadSosFeed(); return; }
    if (d.status === 'hidden') { sosModShow('rejected', d); sosMod.id = 0; return; }
    if (d.review) { sosModShow('review'); sosMod.id = 0; return; }
    sosModShow(d.queued ? 'queued' : 'checking');
  }
  sosMod.timer = setTimeout(sosModPoll, SOS_MOD_POLL);
}
function sosModStart(d) {
  sosModStop();
  sosMod.id = d.id;
  sosMod.started = Date.now();
  $('#sos-msg').textContent = '';
  sosModShow(d.queued ? 'queued' : 'checking');
  sosMod.timer = setTimeout(sosModPoll, 1500);
}
document.addEventListener('visibilitychange', () => {
  if (!document.hidden && sosMod.id && sosMod.timer) { sosModStop(); sosModPoll(); }
});
$('#sos-form').addEventListener('input', () => { if (!sosMod.id) $('#sos-mod-status').hidden = true; });

$('#sos-sub-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  if (sosBlocked()) { toast(t('sos.paused')); applyModules(); return; }
  const msg = $('#sos-sub-msg');
  msg.className = 'msg';
  if (!sosRegion) { msg.textContent = t('sos.needRegion'); return; }
  $('#sos-sub-submit').disabled = true;
  try {
    const r = await postJson('sos/subscribe', { region: sosRegion, email: $('#sos-sub-email').value.trim(), consent: $('#sos-sub-consent').checked });
    if (!r.ok) { msg.textContent = apiError(r); return; }
    e.target.reset();
    msg.className = 'msg ok';
    msg.textContent = t('sos.subSent');
  } catch (_) {
    msg.textContent = t('err.network');
  } finally {
    $('#sos-sub-submit').disabled = !$('#sos-sub-consent').checked;
  }
});
function handleSosResult() {
  const params = new URLSearchParams(location.search);
  const code = params.get('sos');
  const alertId = params.get('alert');
  if (!code && !alertId) return;
  params.delete('sos');
  params.delete('alert');
  const qs = params.toString();
  // links from older e-mails / Telegram messages (?alert=<id>#sos) open the alert's own page
  const hash = alertId && /^\d{1,10}$/.test(alertId) ? `#sos/signal/${alertId}` : location.hash;
  history.replaceState(null, '', location.pathname + (qs ? '?' + qs : '') + hash);
  if (['verified', 'invalid', 'unsubscribed'].includes(code)) sosResult = code;
}

// ---- admin: volunteers & shelters (inside «ME»)
async function loadSosAdmin() {
  await loadSosConfig();
  const r = await api('admin/sos/volunteers');
  if (!r.ok) { $('#sos-admin-msg').textContent = apiError(r); return; }
  const d = r.data;
  $('#sos-admin-status').textContent = t('sosAdmin.status', { mail: t(d.email ? 'sosAdmin.on' : 'sosAdmin.off'), tg: t(d.telegram ? 'sosAdmin.on' : 'sosAdmin.off') });
  table($('#sos-admin-stats'), [t('sosAdmin.col.region'), t('sosAdmin.col.verified'), t('sosAdmin.col.pending'), t('sosAdmin.col.shelters'), t('sosAdmin.col.alerts')],
    d.stats.map((s) => h('tr', null, h('td', null, regionName(s.region)), h('td', null, fmtNum(s.verified)),
      h('td', null, fmtNum(s.pending)), h('td', null, fmtNum(s.shelters)), h('td', null, fmtNum(s.alerts)))));
  table($('#sos-admin-list'), ['ID', t('sosAdmin.col.region'), t('sosAdmin.col.channel'), t('sosAdmin.col.address'), t('sosAdmin.col.name'), t('sosAdmin.col.source'), t('sosAdmin.col.state'), ''],
    d.items.map((x) => h('tr', null, h('td', null, x.id), h('td', null, regionName(x.region)), h('td', null, x.channel),
      h('td', null, x.destination), h('td', null, x.label || '—'),
      h('td', null, t(x.source === 'admin' ? 'sosAdmin.shelter' : 'sosAdmin.volunteer')),
      h('td', null, t(x.is_verified ? 'sosAdmin.confirmed' : 'sosAdmin.waiting')),
      h('td', null, h('button', { class: 'btn small danger-inline', type: 'button', onclick: () => deleteVolunteer(x.id) }, t('me.delete'))))));
  // unsubscribed / removed: only the label or a masked mark — the address itself is already gone from the DB
  const gone = d.unsubscribed || [];
  $('#sos-admin-unsub-empty').hidden = gone.length > 0;
  table($('#sos-admin-unsub'), [t('sosAdmin.col.name'), t('sosAdmin.col.region'), t('sosAdmin.col.channel'), t('sosAdmin.col.addedBy'), t('sosAdmin.col.status'), t('sosAdmin.col.unsubAt'), ''],
    gone.map((x) => h('tr', null,
      h('td', null, x.label || x.masked || t('sosAdmin.tgSubscriber')),
      h('td', null, regionName(x.region)), h('td', null, x.channel),
      h('td', null, t(x.source === 'admin' ? 'sosAdmin.byAdmin' : 'sosAdmin.bySelf')),
      h('td', null, h('span', { class: 'tag unsub-' + (x.status || 'declined'), title: t('sosAdmin.reason.' + x.reason) },
        t('sosAdmin.status.' + (x.status || 'declined')))),
      h('td', null, fmtDateTime(x.unsubscribed_at)),
      h('td', null, h('button', { class: 'btn small danger-inline', type: 'button', onclick: () => clearUnsub(x.id) }, t('sosAdmin.clear'))))));
  $('#sos-admin-unsub').hidden = gone.length === 0;
  const sel = $('#sos-admin-region');
  fillRegionSelect(sel, sel.value || sosRegion || 'ala', false);
  loadAdminReports(false);
  loadAdminActive(false);
}
let adminActive = [];
async function loadAdminActive(more) {         // active alerts never expire — the admin removes stale ones here
  const p = new URLSearchParams({ view: 'active' });
  if (more) archiveQuery(p, adminActive);
  const r = await api('sos?' + p);
  if (!r.ok) return;
  adminActive = more ? adminActive.concat(r.data) : r.data;
  $('#sos-admin-active-more').hidden = r.data.length !== SOS_PAGE;
  $('#sos-admin-active-more').disabled = false;
  table($('#sos-admin-active-list'), ['ID', t('sosAdmin.col.region'), t('sosAdmin.col.created'), t('sosAdmin.col.alert'), t('sosAdmin.col.photos1'), ''],
    adminActive.map((x) => h('tr', null, h('td', null, x.id), h('td', null, regionName(x.region)),
      h('td', null, fmtDateTime(x.created_at)),
      h('td', { class: 'report-cell' }, t('sos.cat.' + x.category), ' · ', x.landmark, ' — ',
        x.description.length > 120 ? x.description.slice(0, 120) + '…' : x.description),
      h('td', null, h('div', { class: 'mini-thumbs' }, x.photos.map((src) => h('button', {
        type: 'button', class: 'sos-thumb mini', 'aria-label': t('sos.photoAlt'), onclick: () => openLightbox(src),
      }, h('img', { src, alt: '', loading: 'lazy' }))))),
      h('td', null, h('button', { class: 'btn small danger-inline', type: 'button', onclick: () => adminDeleteSos(x.id) }, t('me.delete'))))));
}
$('#sos-admin-active-more').addEventListener('click', (e) => { e.target.disabled = true; loadAdminActive(true); });
let adminReports = [];
async function loadAdminReports(more) {        // the whole archive, all regions, page by page
  const p = new URLSearchParams({ view: 'reports' });
  if (more) archiveQuery(p, adminReports);
  const rep = await api('sos?' + p);
  if (rep.ok) {
    adminReports = more ? adminReports.concat(rep.data) : rep.data;
    $('#sos-admin-reports-more').hidden = rep.data.length !== SOS_PAGE;
    $('#sos-admin-reports-more').disabled = false;
    table($('#sos-admin-reports-list'), ['ID', t('sosAdmin.col.region'), t('sosAdmin.col.closed'), t('sosAdmin.col.report'), t('sosAdmin.col.photos'), ''],
      adminReports.map((x) => h('tr', null, h('td', null, x.id), h('td', null, regionName(x.region)),
        h('td', null, fmtDateTime(x.report.resolved_at)),
        h('td', { class: 'report-cell' }, x.report.text.length > 140 ? x.report.text.slice(0, 140) + '…' : x.report.text),
        h('td', null, h('div', { class: 'mini-thumbs' }, [...x.photos, ...x.report.photos].map((src) => h('button', {
          type: 'button', class: 'sos-thumb mini', 'aria-label': t('sos.photoAlt'), onclick: () => openLightbox(src),
        }, h('img', { src, alt: '', loading: 'lazy' }))))),
        h('td', null, h('button', { class: 'btn small danger-inline', type: 'button', onclick: () => adminDeleteReport(x.id) }, t('me.delete'))))));
  }
}
$('#sos-admin-reports-more').addEventListener('click', (e) => { e.target.disabled = true; loadAdminReports(true); });
async function clearUnsub(id) {
  if (!confirm(t('sosAdmin.clearConfirm'))) return;
  const r = await api(`admin/sos/unsubscribed/${id}`, { method: 'DELETE' });
  if (!r.ok) { toast(apiError(r)); return; }
  toast(t('sosAdmin.deleted'));
  loadSosAdmin();
}
async function deleteVolunteer(id) {
  if (!confirm(t('sosAdmin.deleteConfirm', { id }))) return;
  const r = await api(`admin/sos/volunteers/${id}`, { method: 'DELETE' });
  if (!r.ok) { toast(apiError(r)); return; }
  toast(t('sosAdmin.deleted'));
  loadSosAdmin();
}
$('#sos-admin-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const msg = $('#sos-admin-msg');
  msg.className = 'msg';
  const r = await postJson('admin/sos/volunteers', {
    region: $('#sos-admin-region').value, channel: $('#sos-admin-channel').value,
    destination: $('#sos-admin-dest').value.trim(), label: $('#sos-admin-label').value.trim(),
  });
  if (!r.ok) { msg.textContent = apiError(r); return; }
  $('#sos-admin-dest').value = '';
  $('#sos-admin-label').value = '';
  msg.className = 'msg ok';
  msg.textContent = t(r.data.invited ? 'sosAdmin.invited' : (r.data.pending ? 'sosAdmin.inviteFailed' : 'sosAdmin.added'));
  loadSosAdmin();
});
$('#sos-test-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const msg = $('#sos-test-msg');
  msg.className = 'msg';
  const r = await postJson('admin/sos/test-email', { to: $('#sos-test-to').value.trim() });
  if (!r.ok) { msg.textContent = apiError(r); return; }
  msg.className = 'msg ok';
  msg.textContent = t('sosAdmin.testOk', { id: r.data.id || '—' });
});

/* ================================================================ status, PWA */
let healthState = 'checking';
function renderHealth() {
  $('#dot').className = 'dot' + (healthState === 'ok' ? ' ok' : healthState === 'checking' ? '' : ' bad');
  $('#status-text').textContent = t('status.' + healthState);
}
async function checkHealth() {
  try {
    const r = await api('health');
    if (!r.ok) throw new Error();
    healthState = 'ok';
  } catch (_) {
    healthState = seoPage() ? 'checking' : (navigator.onLine ? 'down' : 'offline');
  }
  renderHealth();
}

if ('serviceWorker' in navigator && window.isSecureContext) {
  window.addEventListener('load', () => navigator.serviceWorker.register('/sw.js').catch(() => {}));
}
let installPrompt = null;
window.addEventListener('beforeinstallprompt', (e) => { e.preventDefault(); installPrompt = e; $('#install').hidden = false; });
$('#install').addEventListener('click', async () => {
  if (!installPrompt) return;
  installPrompt.prompt();
  await installPrompt.userChoice;
  installPrompt = null;
  $('#install').hidden = true;
});

/* ================================================================ language */
/* ================================================================ the look and the theme (see /ui.js)
   «Modern» / «Classic» and light / dark — only in this browser (localStorage), switched at once without a reload. */
function renderUiControls() {
  if (!window.KhalenUI) return;
  const st = window.KhalenUI.get();
  const dark = st.theme === 'dark';
  const tg = $('#theme-toggle');
  tg.dataset.i18nAria = dark ? 'ui.toLight' : 'ui.toDark';
  tg.setAttribute('aria-label', t(tg.dataset.i18nAria));
  tg.title = t(tg.dataset.i18nAria);
  tg.setAttribute('aria-pressed', String(dark));
  $('#theme-ico').textContent = dark ? '☀️' : '🌙';
  $$('[data-ui-set]').forEach((b) => {
    const on = b.dataset.uiSet === st.ui;
    b.classList.toggle('active', on);
    b.setAttribute(b.getAttribute('role') === 'radio' ? 'aria-checked' : 'aria-pressed', String(on));
  });
  $$('[data-theme-set]').forEach((b) => {
    const on = b.dataset.themeSet === st.theme;
    b.classList.toggle('active', on);
    b.setAttribute('aria-checked', String(on));
  });
}
document.addEventListener('click', (e) => {
  if (!window.KhalenUI) return;
  const look = e.target.closest('[data-ui-set]'), theme = e.target.closest('[data-theme-set]');
  if (e.target.closest('#theme-toggle')) window.KhalenUI.setTheme(window.KhalenUI.get().theme === 'dark' ? 'light' : 'dark');
  else if (look) { window.KhalenUI.setMode(look.dataset.uiSet); setNavOpen(false); route(); }
  else if (theme) window.KhalenUI.setTheme(theme.dataset.themeSet);
  else return;
  renderUiControls();
});

function setLanguage(lang) {
  if (!LANGS.includes(lang) || lang === LANG) return;
  LANG = lang;
  try { localStorage.setItem('khalen_lang', lang); } catch (_) { /* private mode */ }
  applyI18n();
  renderUiControls();
  renderNavRail();
  hubAt = 0;
  renderCatalog();
  if (!$('#view-home').hidden) document.title = t('hub.docTitle');
  if (!$('#view-home').hidden) loadHub();
  // everything rendered from JS is drawn again in the new language
  setAuthMode(authMode);
  renderUser();
  renderOAuthError();
  applySleep();
  refreshPreview();
  renderHealth();
  renderTags();
  renderFeed();
  renderSosStatic();
  renderSosFeed();
  if (sosDetail && !$('#sos-detail').hidden) renderSosDetail();
  if (lastAnalysis && lastAnalysis.unavailable) renderAiUnavailable(lastAnalysis.payload, lastAnalysis.d, false);
  else if (lastAnalysis) renderResult(lastAnalysis.d, lastAnalysis.srv);
  renderCabinet();
  if (!$('#view-arnur').hidden) loadArnur();       // the posts of the new language (+ «all languages»)
  if (!$('#view-me').hidden) loadAdmin();
  if ($('#support-dlg').open) { if (supCanChat()) supRenderLog($('#sup-log'), supMessages, 'user'); else supRenderLock(); }
}
$$('.lang-switch button').forEach((b) => b.addEventListener('click', () => setLanguage(b.dataset.lang)));

/* ================================================================ Arnur: manifestos and monologues of khalen
   SAFE light markup. The post text is NEVER put into innerHTML: every piece becomes a DOM text node
   (the browser escapes <, >, &, quotes itself), elements are created with h() from a fixed whitelist
   (p, h3, h4, ul, ol, li, blockquote, strong, a, br). Links: only http(s) URLs that the URL parser
   accepts — no javascript:, data:, vbscript: — opened with rel="noopener noreferrer nofollow ugc".
   Supported: ## / ### headings, **bold**, «- » / «* » and «1. » lists, «> » quotes, https://… links. */
const ARNUR_URL_RX = /https?:\/\/[^\s<>"'`]+/g;
function arnurLink(raw) {
  const url = raw.replace(/[.,;:!?)\]»"']+$/, '');                // trailing punctuation is not part of the link
  let ok = null;
  try { const u = new URL(url); if (u.protocol === 'https:' || u.protocol === 'http:') ok = u.href; } catch (_) { /* not a URL */ }
  const nodes = ok
    ? [h('a', { class: 'arnur-link', href: ok, target: '_blank', rel: 'noopener noreferrer nofollow ugc' }, url)]
    : [url];
  if (url.length < raw.length) nodes.push(raw.slice(url.length));
  return nodes;
}
function arnurLinks(text) {
  const out = [];
  let pos = 0;
  for (const m of text.matchAll(ARNUR_URL_RX)) {
    if (m.index > pos) out.push(text.slice(pos, m.index));
    out.push(...arnurLink(m[0]));
    pos = m.index + m[0].length;
  }
  if (pos < text.length) out.push(text.slice(pos));
  return out;
}
function arnurInline(text) {                       // **bold** + links; everything else stays literal text
  const out = [];
  const rx = /\*\*(?=\S)([^\n]*?\S)\*\*/g;
  let pos = 0;
  for (const m of text.matchAll(rx)) {
    if (m.index > pos) out.push(...arnurLinks(text.slice(pos, m.index)));
    out.push(h('strong', null, ...arnurLinks(m[1])));
    pos = m.index + m[0].length;
  }
  if (pos < text.length) out.push(...arnurLinks(text.slice(pos)));
  return out;
}
function arnurLines(lines) {                       // lines of one paragraph, joined with <br>
  return lines.flatMap((l, i) => (i ? [h('br'), ...arnurInline(l)] : arnurInline(l)));
}
function renderArnurMarkup(text) {
  const frag = document.createDocumentFragment();
  const lines = String(text || '').replace(/\r\n?/g, '\n').split('\n');
  const UL = /^\s*[-*•]\s+(.*)$/, OL = /^\s*(\d{1,4})[.)]\s+(.*)$/, QT = /^\s*>\s?(.*)$/, HD = /^\s*(#{2,3})\s+(.+?)\s*#*\s*$/;
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) { i++; continue; }
    let m = line.match(HD);
    if (m) { frag.append(h(m[1].length === 2 ? 'h3' : 'h4', { class: 'arnur-h' }, ...arnurInline(m[2]))); i++; continue; }
    if (UL.test(line)) {
      const ul = h('ul', { class: 'arnur-ul' });
      while (i < lines.length && (m = lines[i].match(UL))) { ul.append(h('li', null, ...arnurInline(m[1]))); i++; }
      frag.append(ul); continue;
    }
    if (OL.test(line)) {
      const first = Number(line.match(OL)[1]);
      const ol = h('ol', { class: 'arnur-ol', start: first > 1 ? String(first) : null });
      while (i < lines.length && (m = lines[i].match(OL))) { ol.append(h('li', null, ...arnurInline(m[2]))); i++; }
      frag.append(ol); continue;
    }
    if (QT.test(line)) {
      const quote = h('blockquote', { class: 'arnur-quote' });
      let para = [];
      const flush = () => { if (para.length) quote.append(h('p', null, ...arnurLines(para))); para = []; };
      while (i < lines.length && (m = lines[i].match(QT))) { if (m[1].trim()) para.push(m[1]); else flush(); i++; }
      flush();
      frag.append(quote); continue;
    }
    const para = [];
    while (i < lines.length && lines[i].trim() && !HD.test(lines[i]) && !UL.test(lines[i]) && !OL.test(lines[i]) && !QT.test(lines[i])) {
      para.push(lines[i]); i++;
    }
    frag.append(h('p', null, ...arnurLines(para)));
  }
  return frag;
}

let arnurPosts = null;
let arnurSeq = 0;
const arnurDate = (iso) => new Date(iso).toLocaleDateString(locale(), { day: 'numeric', month: 'long', year: 'numeric' });
function arnurCard(p, preview = false) {
  const shareUrl = `${location.origin}/arnur/${p.id}`;
  const edited = p.updated_at && p.updated_at !== p.created_at;
  return h('article', { class: 'card arnur-post' + (p.is_pinned ? ' pinned' : ''), id: preview ? null : `arnur-post-${p.id}` },
    h('header', { class: 'arnur-head' },
      h('span', { class: 'arnur-avatar', 'aria-hidden': 'true' }, 'K'),
      h('div', { class: 'arnur-meta' },
        h('b', { class: 'arnur-author' }, p.author || 'khalen'),
        h('span', { class: 'muted small' },
          h('time', { datetime: p.created_at }, arnurDate(p.created_at)),
          edited ? ` · ${t('arnur.updated', { d: arnurDate(p.updated_at) })}` : '')),
      p.is_pinned ? h('span', { class: 'pill arnur-pin' }, '📌 ', t('arnur.pinned')) : null),
    p.title ? h('h2', { class: 'arnur-title' }, p.title) : null,
    h('div', { class: 'arnur-body' }, renderArnurMarkup(p.body)),
    // bottom panel: reactions (like / dislike — there are NO comments) + «share link»; none in the editor preview
    preview ? null : h('footer', { class: 'arnur-foot' },
      h('div', { class: 'arnur-votes', role: 'group', 'aria-label': t('arnur.votesLabel') }, arnurVoteBtn(p, 1), arnurVoteBtn(p, -1)),
      h('button', { class: 'btn small ghost arnur-share', type: 'button',
        onclick: () => copyText(shareUrl).then(() => toast(t('arnur.linkCopied')), () => toast(t('toast.copyFail'))) },
      '🔗 ', t('arnur.share')),
      h('p', { class: 'arnur-vote-hint', role: 'status', hidden: true })));
}

/* «Arnur» reactions: 👍 / 👎 with the counts from the server; the user's active choice is highlighted.
   Only a signed-in account with a CONFIRMED e-mail or Telegram may vote (the server checks it: 401 / 403
   «contact_required»). Pressing the active reaction again removes it (toggle). No comments exist. */
let arnurVoting = false;
const arnurCanVote = () => !!(user && (user.contact_verified || user.is_admin));
function arnurVoteBtn(p, v) {
  const on = (p.user_vote || 0) === v;
  const label = t(v === 1 ? 'arnur.like' : 'arnur.dislike');
  return h('button', { class: `btn small ghost arnur-vote ${v === 1 ? 'like' : 'dislike'}${on ? ' on' : ''}`, type: 'button',
    'aria-pressed': on ? 'true' : 'false', 'aria-label': label, title: label, onclick: (e) => arnurVote(p, v, e.currentTarget) },
  h('span', { 'aria-hidden': 'true' }, v === 1 ? '👍' : '👎'),
  h('span', { class: 'arnur-vote-n' }, fmtNum((v === 1 ? p.likes_count : p.dislikes_count) || 0)));
}
function arnurNeedContact(card) {
  const hint = card && $('.arnur-vote-hint', card);
  if (!hint) { toast(t('arnur.voteNeedContact')); return; }
  hint.replaceChildren(t('arnur.voteNeedContact'), ' ',
    h('a', { href: '#account', class: 'arnur-link' }, t(user ? 'arnur.voteToProfile' : 'arnur.voteSignIn')));
  hint.hidden = false;
}
async function arnurVote(p, v, btn) {
  const card = btn && btn.closest('.arnur-post');
  if (!arnurCanVote()) { arnurNeedContact(card); return; }
  if (arnurVoting) return;
  arnurVoting = true;
  try {
    const r = await postJson(`arnur/${p.id}/vote`, { vote: v });     // the server toggles an already active vote off
    if (!r.ok) {
      if (r.status === 401) { user = null; renderUser(); arnurNeedContact(card); return; }
      if (r.data && r.data.code === 'contact_required') { if (user) user.contact_verified = false; arnurNeedContact(card); return; }
      toast(apiError(r));
      return;
    }
    Object.assign(p, { likes_count: r.data.likes_count, dislikes_count: r.data.dislikes_count, user_vote: r.data.user_vote });
    if (card) {
      $('.arnur-votes', card).replaceChildren(arnurVoteBtn(p, 1), arnurVoteBtn(p, -1));
      $('.arnur-vote-hint', card).hidden = true;
      $(`.arnur-vote.${v === 1 ? 'like' : 'dislike'}`, card).focus();
    }
  } catch (_) {
    toast(t('err.network'));
  } finally {
    arnurVoting = false;
  }
}
function renderArnur() {
  const box = $('#arnur-list');
  if (arnurPosts === null) return;
  // (p) => arnurCard(p): NOT .map(arnurCard) — map's index would arrive as `preview` and strip every card after
  // the first of its id (share anchor), its «share link» button and its reactions
  box.replaceChildren(...(arnurPosts.length ? arnurPosts.map((p) => arnurCard(p)) : [h('p', { class: 'muted' }, t('arnur.empty'))]));
  const m = routeKey().match(ARNUR_POST_RE);
  const target = m && document.getElementById(`arnur-post-${m[1]}`);
  if (target) { target.classList.add('focus'); target.scrollIntoView({ block: 'start' }); }
}
async function loadArnur() {
  const seq = ++arnurSeq;
  try {
    const r = await api('arnur?lang=' + encodeURIComponent(LANG));
    if (seq !== arnurSeq) return;                     // a newer load (language switch) won
    if (!r.ok) { if (!(r.data && r.data.sleep) && !seoPage()) $('#arnur-list').replaceChildren(h('p', { class: 'msg' }, t('arnur.loadFail'))); return; }
    arnurPosts = r.data;
    seoDone();
    renderArnur();
  } catch (_) {
    if (seq === arnurSeq && !seoPage()) $('#arnur-list').replaceChildren(h('p', { class: 'msg' }, t('arnur.loadFail')));
  }
}

/* «ME» editor: create / edit / pin / delete. Only khalen's session can call admin/arnur (server: admin_user + CSRF). */
const ARNUR_MAX = 30000;
let arnurEditId = null;
let arnurAdminPosts = [];
const arnurLangLabel = (l) => ({ kk: 'ҚАЗ', ru: 'РУС', en: 'ENG' })[l] || t('arnur.lang.all');
function arnurCount() {
  $('#arnur-count').textContent = `${fmtNum($('#arnur-body').value.length)} / ${fmtNum(ARNUR_MAX)}`;
}
/* ---- the editor's formatting toolbar (light markup in the textarea) + «Редактор / Предпросмотр».
   Every button edits the textarea text only (never HTML) and puts the cursor / selection back, so the next
   button press continues where the admin was — on a PC and on a phone. The preview is drawn by the SAME safe
   renderer as the public page (arnurCard -> renderArnurMarkup). */
const MD_LIST_RX = /^(\s*)(?:[-*•]\s+|\d{1,4}[.)]\s+)/;
function mdEdit(ta, start, end, text, selStart, selEnd) {
  ta.focus();
  ta.setSelectionRange(start, end);
  // insertText keeps the browser's undo history (Ctrl+Z); setRangeText is the fallback
  let done = false;
  try { done = document.execCommand && document.execCommand('insertText', false, text); } catch (_) { done = false; }
  if (!done) {
    ta.setRangeText(text, start, end, 'end');
    ta.dispatchEvent(new Event('input', { bubbles: true }));
  }
  ta.setSelectionRange(selStart, selEnd);
}
function mdLineRange(ta) {                           // whole lines touched by the selection / the cursor
  const v = ta.value;
  let { selectionStart: s, selectionEnd: e } = ta;
  if (e > s && v[e - 1] === '\n') e -= 1;            // a selection ending at a line start does not take that line
  const start = v.lastIndexOf('\n', s - 1) + 1;
  let end = v.indexOf('\n', e);
  if (end === -1) end = v.length;
  return { start, end, lines: v.slice(start, end).split('\n') };
}
function mdLines(ta, transform) {
  const { start, end, lines } = mdLineRange(ta);
  const out = transform(lines).join('\n');
  mdEdit(ta, start, end, out, start, start + out.length);
}
function mdHeading(ta, level) {
  const prefix = '#'.repeat(level) + ' ';
  mdLines(ta, (lines) => {
    const all = lines.filter((l) => l.trim()).every((l) => l.startsWith(prefix));
    return lines.map((l) => {
      if (!l.trim()) return l;
      const bare = l.replace(/^\s*#{1,6}\s+/, '').replace(MD_LIST_RX, '$1').replace(/^\s*>\s?/, '');
      return all ? bare : prefix + bare;            // the same level again = switch the heading off
    });
  });
}
function mdList(ta, ordered) {
  mdLines(ta, (lines) => {
    const filled = lines.filter((l) => l.trim());
    const is = (l) => (ordered ? /^\s*\d{1,4}[.)]\s+/ : /^\s*[-*•]\s+/).test(l);
    if (filled.length && filled.every(is)) return lines.map((l) => l.replace(MD_LIST_RX, '$1'));
    let n = 0;
    return lines.map((l) => {
      if (!l.trim()) return l;
      const bare = l.replace(/^\s*#{1,6}\s+/, '').replace(/^\s*>\s?/, '').replace(MD_LIST_RX, '');
      return (ordered ? `${++n}. ` : '- ') + bare;
    });
  });
}
function mdQuote(ta) {
  mdLines(ta, (lines) => {
    const filled = lines.filter((l) => l.trim());
    if (filled.length && filled.every((l) => /^\s*>/.test(l))) return lines.map((l) => l.replace(/^\s*>\s?/, ''));
    return lines.map((l) => (l.trim() ? '> ' + l.replace(/^\s*#{1,6}\s+/, '') : '>'));
  });
}
function mdBold(ta) {
  const v = ta.value;
  let { selectionStart: s, selectionEnd: e } = ta;
  while (e > s && /\s/.test(v[e - 1])) e--;          // «**word **» would not render: keep spaces outside
  while (s < e && /\s/.test(v[s])) s++;
  const sel = v.slice(s, e);
  if (v.slice(s - 2, s) === '**' && v.slice(e, e + 2) === '**') {             // **|text|** -> text
    mdEdit(ta, s - 2, e + 2, sel, s - 2, e - 2); return;
  }
  if (sel.length >= 4 && sel.startsWith('**') && sel.endsWith('**')) {        // |**text**| -> text
    mdEdit(ta, s, e, sel.slice(2, -2), s, e - 4); return;
  }
  const inner = sel || t('arnurEd.boldPh');
  mdEdit(ta, s, e, `**${inner}**`, s + 2, s + 2 + inner.length);
}
let mdLinkSel = null;
function mdLinkOpen(ta) {
  mdLinkSel = { s: ta.selectionStart, e: ta.selectionEnd };
  const sel = ta.value.slice(mdLinkSel.s, mdLinkSel.e).trim();
  $('#arnur-link-url').value = /^https?:\/\//i.test(sel) ? sel : '';
  $('#arnur-link-msg').textContent = '';
  $('#arnur-link-row').hidden = false;
  $('#arnur-link-url').focus();
}
function mdLinkClose(refocus = true) {
  $('#arnur-link-row').hidden = true;
  $('#arnur-link-msg').textContent = '';
  const ta = $('#arnur-body');
  if (refocus && mdLinkSel) { ta.focus(); ta.setSelectionRange(mdLinkSel.s, mdLinkSel.e); }
  mdLinkSel = null;
}
function mdSafeUrl(raw) {                            // only http:// and https:// — what the public page links
  const v = String(raw || '').trim();
  if (!/^https?:\/\/[^\s<>"'`]+$/i.test(v)) return null;
  try { const u = new URL(v); return (u.protocol === 'https:' || u.protocol === 'http:') && u.hostname ? v : null; } catch (_) { return null; }
}
function mdLinkInsert() {
  const url = mdSafeUrl($('#arnur-link-url').value);
  if (!url) { $('#arnur-link-msg').textContent = t('arnurEd.linkBad'); $('#arnur-link-url').focus(); return; }
  const ta = $('#arnur-body');
  const { s, e } = mdLinkSel || { s: ta.selectionStart, e: ta.selectionEnd };
  const v = ta.value;
  const sel = v.slice(s, e).trim();
  const body = sel && !/^https?:\/\//i.test(sel) ? `${sel} — ${url}` : url;    // the parser links bare URLs
  const text = (s > 0 && !/\s/.test(v[s - 1]) ? ' ' : '') + body + (e < v.length && !/\s/.test(v[e]) ? ' ' : '');
  mdLinkClose(false);
  mdEdit(ta, s, e, text, s + text.length, s + text.length);
}
function mdApply(fmt) {
  const ta = $('#arnur-body');
  if (ta.hidden) return;                             // preview mode: nothing to format
  if (fmt === 'h2') mdHeading(ta, 2);
  else if (fmt === 'h3') mdHeading(ta, 3);
  else if (fmt === 'bold') mdBold(ta);
  else if (fmt === 'ul') mdList(ta, false);
  else if (fmt === 'ol') mdList(ta, true);
  else if (fmt === 'quote') mdQuote(ta);
  else if (fmt === 'link') mdLinkOpen(ta);
}
function arnurPreviewRender() {
  const text = $('#arnur-body').value;
  const box = $('#arnur-preview');
  if (!text.trim()) { box.replaceChildren(h('p', { class: 'muted' }, t('arnurEd.previewEmpty'))); return; }
  const now = new Date().toISOString();
  box.replaceChildren(arnurCard({ id: 0, author: 'khalen', title: $('#arnur-title').value.trim(), body: text,
    is_pinned: $('#arnur-pin').checked, created_at: now, updated_at: now }, true));
}
function arnurSetMode(mode, focus = true) {
  const preview = mode === 'preview';
  if (preview) { mdLinkClose(false); arnurPreviewRender(); }
  $('#arnur-body').hidden = preview;
  $('#arnur-preview').hidden = !preview;
  $$('#arnur-toolbar .md-btn').forEach((b) => { b.disabled = preview; });
  $$('#arnur-mode button').forEach((b) => {
    const on = b.dataset.mode === mode;
    b.classList.toggle('active', on);
    b.setAttribute('aria-selected', String(on));
  });
  if (!preview && focus) $('#arnur-body').focus({ preventScroll: true });
}
// pointerdown + preventDefault: the textarea keeps focus and its selection (the phone keyboard stays open)
$$('#arnur-toolbar .md-btn').forEach((b) => {
  b.addEventListener('pointerdown', (e) => e.preventDefault());
  b.addEventListener('click', () => mdApply(b.dataset.fmt));
});
$$('#arnur-mode button').forEach((b) => b.addEventListener('click', () => arnurSetMode(b.dataset.mode)));
$('#arnur-body').addEventListener('keydown', (e) => {
  if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === 'b') { e.preventDefault(); mdBold(e.target); }
});
$('#arnur-link-ok').addEventListener('click', mdLinkInsert);
$('#arnur-link-cancel').addEventListener('click', () => mdLinkClose());
$('#arnur-link-url').addEventListener('keydown', (e) => {
  if (e.key === 'Enter') { e.preventDefault(); mdLinkInsert(); }
  if (e.key === 'Escape') { e.preventDefault(); mdLinkClose(); }
});

function arnurResetForm() {
  arnurEditId = null;
  arnurSetMode('edit', false);
  mdLinkClose(false);
  $('#arnur-form').reset();
  $('#arnur-editing').hidden = true;
  $('#arnur-cancel').hidden = true;
  $('#arnur-submit').textContent = t('arnurAdmin.publish');
  arnurCount();
}
function arnurEdit(p) {
  arnurEditId = p.id;
  arnurSetMode('edit', false);
  mdLinkClose(false);
  $('#arnur-lang').value = p.lang;
  $('#arnur-title').value = p.title;
  $('#arnur-body').value = p.body;
  $('#arnur-pin').checked = p.is_pinned;
  $('#arnur-editing').textContent = t('arnurAdmin.editing', { id: p.id });
  $('#arnur-editing').hidden = false;
  $('#arnur-cancel').hidden = false;
  $('#arnur-submit').textContent = t('arnurAdmin.saveEdit');
  $('#arnur-msg').textContent = '';
  arnurCount();
  $('#arnur-form').scrollIntoView({ block: 'start', behavior: 'smooth' });
}
async function arnurPin(p) {
  const r = await postJson(`admin/arnur/${p.id}`, { is_pinned: !p.is_pinned }, 'PUT');
  if (!r.ok) { toast(apiError(r)); return; }
  toast(t('arnurAdmin.saved'));
  loadArnurAdmin();
}
async function arnurDelete(p) {
  if (!confirm(t('arnurAdmin.deleteConfirm', { id: p.id }))) return;
  const r = await api(`admin/arnur/${p.id}`, { method: 'DELETE' });
  if (!r.ok) { toast(apiError(r)); return; }
  if (arnurEditId === p.id) arnurResetForm();
  toast(t('arnurAdmin.deleted'));
  loadArnurAdmin();
}
function renderArnurAdmin() {
  const head = (p) => p.title || (p.body.split('\n').find((l) => l.trim()) || '').replace(/^[#>*\-\s]+/, '').slice(0, 90);
  table($('#arnur-admin-list'), ['ID', t('arnurAdmin.colLang'), t('arnurAdmin.colTitle'), t('me.col.date'), ''],
    arnurAdminPosts.map((p) => h('tr', null,
      h('td', null, p.id),
      h('td', null, arnurLangLabel(p.lang)),
      h('td', null, p.is_pinned ? h('span', { class: 'tag live' }, '📌 ', t('arnur.pinned')) : null, ' ', head(p) || '—'),
      h('td', null, fmtDateTime(p.created_at)),
      h('td', { class: 'arnur-actions' },
        h('button', { class: 'btn small', type: 'button', onclick: () => arnurEdit(p) }, t('arnurAdmin.edit')),
        h('button', { class: 'btn small', type: 'button', onclick: () => arnurPin(p) }, t(p.is_pinned ? 'arnurAdmin.unpinBtn' : 'arnurAdmin.pinBtn')),
        h('button', { class: 'btn small danger-inline', type: 'button', onclick: () => arnurDelete(p) }, t('me.delete'))))));
}
async function loadArnurAdmin() {
  if (!(user && user.is_admin)) return;
  if (arnurEditId === null) $('#arnur-submit').textContent = t('arnurAdmin.publish');
  arnurCount();
  const r = await api('arnur');                       // every language
  if (!r.ok) { $('#arnur-msg').textContent = apiError(r); return; }
  arnurAdminPosts = r.data;
  renderArnurAdmin();
}
$('#arnur-body').addEventListener('input', arnurCount);
$('#arnur-cancel').addEventListener('click', arnurResetForm);
$('#arnur-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const msg = $('#arnur-msg');
  const body = { lang: $('#arnur-lang').value, title: $('#arnur-title').value.trim(), body: $('#arnur-body').value, is_pinned: $('#arnur-pin').checked };
  if (!body.body.trim()) { msg.textContent = t('arnurAdmin.needBody'); return; }
  if (body.body.length > ARNUR_MAX) { msg.textContent = `${fmtNum(body.body.length)} / ${fmtNum(ARNUR_MAX)}`; return; }
  $('#arnur-submit').disabled = true;
  try {
    const r = arnurEditId === null ? await postJson('admin/arnur', body) : await postJson(`admin/arnur/${arnurEditId}`, body, 'PUT');
    if (!r.ok) { msg.textContent = apiError(r); return; }
    msg.textContent = '';
    toast(r.data.pii_removed_on_server ? t('arnurAdmin.scrubbed', { n: r.data.pii_removed_on_server }) : t('arnurAdmin.saved'));
    arnurResetForm();
    arnurPosts = null;                                 // the public page reloads on its next visit
    loadArnurAdmin();
  } catch (_) {
    msg.textContent = t('err.network');
  } finally {
    $('#arnur-submit').disabled = false;
  }
});

/* ================================================================ «Обратиться к Khalen»: private support chat
   Only for a signed-in user with a confirmed Email / Telegram; the administrator answers from «ME».
   Message text is ALWAYS put in as a DOM text node (never innerHTML). The server removes IINs / phones
   again and stores the text without IP; the user may clear the dialog at any time. */
const SUP_MAX = 2000;
let supMessages = [];
let supPoll = null;
const supCanChat = () => !!(user && !user.is_admin && user.contact_verified && user.consent_current !== false);

function renderSupportBadge() {
  const n = (user && user.support_unread) || 0;
  const forUser = !!(user && !user.is_admin && n > 0);
  $$('.sup-open .sup-dot').forEach((d) => { d.hidden = !forUser; d.textContent = forUser ? String(n) : ''; });
  $$('.sup-open').forEach((b) => b.setAttribute('aria-label', t('sup.open') + (forUser ? ` — ${t('sup.unread', { n })}` : '')));
  const admin = !!(user && user.is_admin && n > 0);
  for (const id of ['#nav-me-badge', '#support-admin-badge', '#nav-more-badge']) {
    $(id).hidden = !admin;
    $(id).textContent = admin ? String(n) : '';
  }
  $('#nav-me-badge').title = admin ? t('supAdmin.unread', { n }) : '';
}

// mineRole: whose side is on the right — 'user' in the user's chat, 'admin' in «ME»
function supBubble(m, mineRole) {
  const mine = m.sender_role === mineRole;
  const fromAdmin = m.sender_role === 'admin';
  return h('div', { class: 'sup-msg ' + (mine ? 'mine' : 'theirs') + (fromAdmin ? ' from-admin' : '') },
    fromAdmin && !mine ? h('div', { class: 'sup-who' }, 'khalen') : null,
    h('div', { class: 'sup-body' }, m.body),
    h('time', { class: 'sup-time', datetime: m.created_at }, fmtDateTime(m.created_at)));
}
function supRenderLog(el, msgs, mineRole) {
  const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
  el.replaceChildren(...(msgs.length ? msgs.map((m) => supBubble(m, mineRole))
    : [h('p', { class: 'muted small sup-empty' }, t(mineRole === 'admin' ? 'supAdmin.threadEmpty' : 'sup.empty'))]));
  if (atBottom || el.dataset.stick === '1') el.scrollTop = el.scrollHeight;   // auto-scroll to the newest
  el.dataset.stick = '0';
}
function supRenderLock() {
  const link = $('#sup-lock-link');
  const key = !user ? 'sup.needSignIn' : (user.consent_current === false ? 'sup.needConsent' : 'sup.needContact');
  $('#sup-lock-text').textContent = t(key);
  link.textContent = t(user ? 'arnur.voteToProfile' : 'arnur.voteSignIn');
}
async function supLoad(quiet) {
  if (!supCanChat()) return;
  const msg = $('#sup-msg');
  try {
    const r = await api('support/messages');
    if (!r.ok) {
      if (r.status === 401 || (r.data && ['contact_required', 'consent_required'].includes(r.data.code))) {
        if (r.data && r.data.code === 'consent_required') user.consent_current = false; else await loadMe();
        openSupport();
        return;
      }
      if (!quiet) msg.textContent = apiError(r);
      return;
    }
    supMessages = r.data.messages;
    supRenderLog($('#sup-log'), supMessages, 'user');
    if (user.support_unread) { user.support_unread = 0; renderSupportBadge(); }
  } catch (_) { if (!quiet) msg.textContent = t('err.network'); }
}
function openSupport() {
  const dlg = $('#support-dlg');
  $$('dialog[open]').forEach((d) => d !== dlg && d.close());
  const ok = supCanChat();
  $('#sup-lock').hidden = ok;
  $('#sup-chat').hidden = !ok;
  $('#sup-msg').textContent = '';
  if (!ok) supRenderLock();
  if (!dlg.open) dlg.showModal();
  if (ok) {
    $('#sup-log').dataset.stick = '1';
    supLoad(false);
    supCount();
    clearInterval(supPoll);
    supPoll = setInterval(() => { if (dlg.open && !document.hidden) supLoad(true); }, 20000);
    $('#sup-text').focus();
  }
}
function supCount() { $('#sup-count').textContent = String($('#sup-text').value.length); }
$('#support-dlg').addEventListener('close', () => { clearInterval(supPoll); supPoll = null; });
$('#sup-lock-link').addEventListener('click', () => $('#support-dlg').close());
$$('[data-support-open]').forEach((b) => b.addEventListener('click', () => {
  if (user && user.is_admin) { location.hash = '#me'; setTimeout(() => meScreen('support'), 200); return; }
  openSupport();
}));
$('#sup-text').addEventListener('input', supCount);
$('#sup-text').addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); $('#sup-form').requestSubmit(); }
});
$('#sup-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const msg = $('#sup-msg');
  const text = $('#sup-text').value;
  msg.textContent = '';
  if (!text.trim()) { msg.textContent = t('sup.emptyMsg'); return; }
  if (text.length > SUP_MAX) { msg.textContent = `${fmtNum(text.length)} / ${fmtNum(SUP_MAX)}`; return; }
  $('#sup-submit').disabled = true;
  try {
    const r = await postJson('support/messages', { body: text });
    if (!r.ok) { msg.textContent = apiError(r); return; }
    $('#sup-text').value = '';
    supCount();
    if (r.data.pii_removed_on_server) toast(t('sup.scrubbed', { n: r.data.pii_removed_on_server }));
    $('#sup-log').dataset.stick = '1';
    await supLoad(true);
  } catch (_) {
    msg.textContent = t('err.network');
  } finally {
    $('#sup-submit').disabled = false;
  }
});
$('#sup-clear').addEventListener('click', async () => {
  if (!supMessages.length || !confirm(t('sup.clearConfirm'))) return;
  const r = await api('support/messages', { method: 'DELETE' });
  if (!r.ok) { $('#sup-msg').textContent = apiError(r); return; }
  supMessages = [];
  supRenderLog($('#sup-log'), supMessages, 'user');
  toast(t('sup.cleared'));
});

/* ---- administrator: «🔔 Тестовое уведомление в приложение» — one «test» event into the notification stream */
$('#admin-test-event').addEventListener('click', async () => {
  const btn = $('#admin-test-event'), msg = $('#admin-test-msg');
  btn.disabled = true;
  msg.textContent = '';
  const r = await postJson('admin/test-event', {});
  btn.disabled = false;
  msg.textContent = r.ok ? t('adminTest.sent', { id: r.data.id }) : apiError(r);
});

/* ---- the personal Android app (KhalenKApp bridge): only for the administrator's session.
   adminReady() makes the app flush its cookies and (re)start its own event listener right after sign-in;
   the page's own EventSource (the WebView's cookie) forwards events too — the app dedups them by id.
   Event type + id only: no text, no account. */
var appEvents = null;                               // var: renderUser() may run before this line
function syncAppBridge() {
  const bridge = window.KhalenKApp;
  const admin = !!(user && user.is_admin);
  if (bridge && typeof bridge.adminReady === 'function') { try { bridge.adminReady(admin); } catch (e) { /* old app */ } }
  if (!admin || !bridge || typeof bridge.adminEvent !== 'function' || !window.EventSource) {
    if (appEvents) { appEvents.close(); appEvents = null; }
    return;
  }
  if (appEvents) return;
  appEvents = new EventSource('/api/admin/events');
  for (const type of ['support_message', 'new_user', 'ai_run', 'test', 'spam_alert']) {
    appEvents.addEventListener(type, (ev) => { try { bridge.adminEvent(type, Number(ev.lastEventId) || 0); } catch (e) { /* ignore */ } });
  }
}

/* ---- administrator: «💬 Обращения к Khalen» in «ME» */
let supAdminThread = null;          // user_id of the open dialog
async function loadSupportAdmin() {
  if (!(user && user.is_admin)) return;
  const r = await api('admin/support/threads');
  if (!r.ok) { $('#sup-admin-msg').textContent = apiError(r); return; }
  const threads = r.data;
  user.support_unread = threads.reduce((s, x) => s + x.unread, 0);
  renderSupportBadge();
  const list = $('#sup-threads');
  list.replaceChildren(...(threads.length ? threads.map((x) => h('li', null,
    h('button', { class: 'sup-thread-btn' + (x.unread ? ' unread' : ''), type: 'button', onclick: () => openSupportThread(x.user_id) },
      h('span', { class: 'sup-t-top' },
        h('b', null, x.username),
        x.unread ? h('span', { class: 'nav-badge inline', 'aria-label': t('supAdmin.unread', { n: x.unread }) }, String(x.unread)) : null,
        h('span', { class: 'muted small sup-t-date' }, fmtDateTime(x.last_at))),
      h('span', { class: 'muted small sup-t-last' }, (x.last_sender === 'admin' ? 'khalen: ' : '') + x.last_message)))) :
    [h('li', { class: 'muted small' }, t('supAdmin.empty'))]));
  list.hidden = supAdminThread !== null;
  if (supAdminThread !== null) openSupportThread(supAdminThread, true);
}
async function openSupportThread(uid, quiet) {
  const r = await api(`admin/support/threads/${uid}`);
  if (!r.ok) {
    if (!quiet) toast(apiError(r));
    supAdminThread = null; $('#sup-thread').hidden = true; $('#sup-threads').hidden = false; return;
  }
  const first = supAdminThread !== uid;
  supAdminThread = uid;
  $('#sup-thread-name').textContent = r.data.username;
  $('#sup-threads').hidden = true;
  $('#sup-thread').hidden = false;
  if (first) $('#sup-admin-log').dataset.stick = '1';
  supRenderLog($('#sup-admin-log'), r.data.messages, 'admin');
  if (first) { $('#sup-admin-msg').textContent = ''; $('#sup-admin-text').focus(); }
  if (!quiet) {      // the user's messages are read now: refresh the counters
    const m = await api('me');
    if (m.ok) { user.support_unread = m.data.support_unread; renderSupportBadge(); }
  }
}
function closeSupportThread() {
  supAdminThread = null;
  $('#sup-thread').hidden = true;
  loadSupportAdmin();
}
$('#sup-back').addEventListener('click', closeSupportThread);
$('#sup-admin-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const msg = $('#sup-admin-msg');
  const text = $('#sup-admin-text').value;
  if (!text.trim() || supAdminThread === null) { msg.textContent = t('sup.emptyMsg'); return; }
  const r = await postJson(`admin/support/threads/${supAdminThread}/reply`, { body: text });
  if (!r.ok) { msg.textContent = apiError(r); return; }
  msg.textContent = '';
  $('#sup-admin-text').value = '';
  if (r.data.pii_removed_on_server) toast(t('sup.scrubbed', { n: r.data.pii_removed_on_server }));
  $('#sup-admin-log').dataset.stick = '1';
  openSupportThread(supAdminThread, true);
});
$('#sup-admin-text').addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); $('#sup-admin-form').requestSubmit(); }
});
$('#sup-thread-delete').addEventListener('click', async () => {
  if (supAdminThread === null || !confirm(t('supAdmin.deleteConfirm', { nick: $('#sup-thread-name').textContent }))) return;
  const r = await api(`admin/support/threads/${supAdminThread}`, { method: 'DELETE' });
  if (!r.ok) { toast(apiError(r)); return; }
  toast(t('supAdmin.deleted'));
  closeSupportThread();
});
// unread replies / requests: refreshed quietly while the page is visible (no PII travels, just a counter)
setInterval(async () => {
  if (!user || document.hidden) return;
  try {
    const r = await api('me');
    if (r.ok && user) { user.support_unread = r.data.support_unread; renderSupportBadge(); }
  } catch (_) { /* offline */ }
}, 90000);

/* ================================================================ init */
applyI18n();
renderUiControls();
renderNavRail();
setAuthMode('login');
handleOAuthResult();
handleSosResult();
route();
document.querySelector('meta[name="khalen-route"]')?.remove();   // the server's start route: used once, at start
refreshPreview();
renderHealth();
checkHealth();
loadStatus();
loadMe();
loadProviders();
loadTags();
setTimeout(() => document.body.classList.remove('booting'), 4000);   // never stay blank if the API is slow
track('page_view');
