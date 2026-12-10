/* Local AI v8.0 — чат-интерфейс юридического ассистента.
   Один файл для двух страниц:
   - khalen-k.com/local-ai/ — запросы через /api/local-node/* (адрес узла и токен добавляет бэкенд, в браузер не попадают);
   - локальная страница узла (web/index.html, есть <meta name="node-token">) — прямо в /api/health и /api/ask.
   Безопасность: весь рендер — DOM API (createElement/textContent), innerHTML не используется; ссылки — только
   https://adilet.zan.kz/ (safeUrl). Память диалога (Zero-PII) — только в переменных этой вкладки. */
(() => {
  'use strict';
  const $ = (id) => document.getElementById(id);

  /* ---------- окружение ---------- */
  const tokenMeta = document.querySelector('meta[name="node-token"]');
  const LOCAL = !!tokenMeta;
  const injected = LOCAL ? tokenMeta.content : '';
  const hasInjected = !!injected && !injected.startsWith('{{');
  const API = LOCAL ? { status: '/api/health', ask: '/api/ask' }
                    : { status: '/api/local-node/status', ask: '/api/local-node/ask' };
  if (LOCAL && !hasInjected) {  // страница узла открыта не с этого ПК — токен вводится вручную (хранится только токен)
    $('laTokenBox').hidden = false;
    try { $('laTok').value = localStorage.getItem('nodeToken') || ''; } catch (_) { /* приватный режим */ }
    $('laTok').addEventListener('change', () => { try { localStorage.setItem('nodeToken', $('laTok').value.trim()); } catch (_) {} });
  }
  const token = () => (hasInjected ? injected : ($('laTok').value || '').trim());

  /* ---------- состояние (только в памяти вкладки) ---------- */
  const state = { mode: 'qa', profile: 'legal', lang: 'both', ui_lang: 'ru', online: false, checked: false,
                  busy: false, modes: ['qa', 'draft'] };
  const HISTORY_TURNS = 4, HISTORY_CHARS = 600;
  const freshChat = () => ({ history: [], caseState: null, users: [] });
  let dialog = freshChat();

  const MODE_NAME = { qa: 'Консультация', chat: 'Диалог с ИИ-агентом', draft: 'Черновик документа' };
  const PLACEHOLDER = {
    qa: 'Спросите о своих правах или опишите ситуацию...',
    chat: 'Опишите ситуацию — агент уточнит детали и соберёт досье...',
    draft: 'Кто, что нарушил, когда, какие суммы и сроки — составлю претензию или жалобу...',
    kz: 'Жағдайыңызды сипаттаңыз — агент нақтылап, досье жинайды...',
  };
  const BUSY = { qa: 'Анализирую на домашней GTX 1060', chat: 'Агент разбирает ситуацию на GTX 1060',
                 draft: 'Составляю документ на GTX 1060', kz: 'Аударма және талдау · GTX 1060' };
  const CARDS = {
    ru: [
      { t: 'Купил куртку, не по размеру — можно вернуть?', s: 'Защита прав потребителей · обмен и возврат',
        q: 'Купил куртку, не подошёл размер. Можно вернуть?' },
      { t: 'Работодатель задерживает расчёт при увольнении', s: 'Трудовой кодекс · окончательный расчёт',
        q: 'Меня уволили, а работодатель задерживает окончательный расчёт. Что делать?' },
      { t: 'Акимат прислал формальную отписку', s: 'АППК · обжалование действий госоргана',
        q: 'Акимат прислал формальную отписку на моё обращение. Куда и в какой срок её обжаловать?' },
      { t: 'Оштрафовали — как обжаловать постановление?', s: 'КоАП · сроки и порядок',
        q: 'Меня оштрафовали. В какой срок и куда можно обжаловать постановление по делу об административном правонарушении?' },
    ],
    kz: [
      { t: 'Куртка алдым, өлшемі келмеді — қайтаруға бола ма?', s: 'Тұтынушылардың құқықтары · айырбастау',
        q: 'Куртка алдым, өлшемі келмеді. Қайтаруға бола ма?' },
      { t: 'Жұмыстан шығарғанда есеп айырысуды кешіктіріп жатыр', s: 'Еңбек кодексі · соңғы есеп',
        q: 'Жұмыстан шықтым, жұмыс беруші соңғы есеп айырысуды кешіктіріп жатыр. Не істеуім керек?' },
      { t: 'Әкімдік формальды жауап жіберді', s: 'ӘРПК · шағымдану',
        q: 'Әкімдік өтінішіме формальды жауап жіберді. Қайда және қандай мерзімде шағымдануға болады?' },
      { t: 'Айыппұл салынды — қалай шағымданамын?', s: 'ӘҚБтК · мерзімдер',
        q: 'Маған айыппұл салынды. Қаулыға қандай мерзімде және қайда шағымдануға болады?' },
    ],
  };

  /* ---------- DOM-помощники ---------- */
  const el = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  };
  const safeUrl = (u) => (typeof u === 'string' && /^https:\/\/adilet\.zan\.kz\//.test(u) ? u : null);
  const link = (u, text, cls, title) => {
    const a = el('a', cls || null, text);
    a.href = u; a.target = '_blank'; a.rel = 'noopener noreferrer';
    if (title) a.title = title;
    return a;
  };
  const plural = (n, one, few, many) => {
    const m10 = n % 10, m100 = n % 100;
    return m10 === 1 && m100 !== 11 ? one : m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14) ? few : many;
  };
  const scroller = $('laScroll');
  const toBottom = () => { scroller.scrollTop = scroller.scrollHeight; };

  /* ---------- переключатели ---------- */
  function setSeg(name, value) {
    state[name] = value;
    document.querySelectorAll(`[data-name="${name}"] button`).forEach((b) => {
      b.setAttribute('aria-checked', b.dataset.value === value ? 'true' : 'false');
    });
  }
  function applyMode() {
    const chat = state.mode === 'chat';
    // казахский язык — у диалога с агентом (вход и ответ переводит NLLB); вне диалога — русский
    if (!chat && state.ui_lang !== 'ru') setSeg('ui_lang', 'ru');
    $('laLang').hidden = chat;  // в диалоге эталонный KZ-текст норм показывается всегда
    const draft = state.mode === 'draft';
    [...$('laProfile').options].forEach((o) => { o.disabled = draft && o.value !== 'legal'; });
    if (draft && state.profile !== 'legal') { state.profile = 'legal'; $('laProfile').value = 'legal'; }
    $('laQ').placeholder = chat && state.ui_lang === 'kz' ? PLACEHOLDER.kz : PLACEHOLDER[state.mode];
    renderCards();
  }
  document.querySelectorAll('[data-name]').forEach((group) => {
    group.addEventListener('click', (e) => {
      const b = e.target.closest('button');
      if (!b || b.disabled || state.busy) return;
      const name = group.dataset.name;
      setSeg(name, b.dataset.value);
      if (name === 'ui_lang' && b.dataset.value === 'kz' && state.mode !== 'chat') setSeg('mode', 'chat');
      applyMode();
      if (name !== 'lang') $('laQ').focus();
    });
  });
  $('laUiLang').title = 'Язык диалога с ИИ-агентом. ҚАЗ: вопрос и ответ переводит офлайн-переводчик, нормы — дословно из Әділет';
  $('laProfile').addEventListener('change', () => { state.profile = $('laProfile').value; });
  function applyModes() {  // узел старой версии без какого-то режима — вкладка недоступна
    document.querySelectorAll('[data-name="mode"] button').forEach((b) => { b.disabled = !state.modes.includes(b.dataset.value); });
    if (!state.modes.includes(state.mode)) { setSeg('mode', 'qa'); applyMode(); }
  }

  /* ---------- приветственный экран ---------- */
  function renderCards() {
    const kz = state.mode === 'chat' && state.ui_lang === 'kz';
    $('laCards').replaceChildren(...CARDS[kz ? 'kz' : 'ru'].map((c) => {
      const b = el('button', 'la-card');
      b.type = 'button';
      b.append(el('b', null, c.t), el('span', null, c.s));
      b.disabled = !state.online || state.busy;
      b.title = state.online ? 'Отправить этот вопрос' : 'Узел сейчас offline';
      b.addEventListener('click', () => send(c.q));
      return b;
    }));
  }
  const showWelcome = (on) => { $('laWelcome').hidden = !on; };

  /* ---------- статус узла ---------- */
  function lockComposer() {
    const q = $('laQ');
    q.disabled = !state.online;
    $('laGo').disabled = !state.online || state.busy || !q.value.trim();
    $('laOffline').hidden = state.online || !state.checked;
    $('laForm').classList.toggle('locked', !state.online);
    $('laNewChat').disabled = state.busy;
    $('laCards').querySelectorAll('button').forEach((b) => { b.disabled = !state.online || state.busy; });
    updateDocButtons();
  }
  function showStatus(kind, text, title) {
    const s = $('laStatus');
    s.classList.remove('online', 'offline', 'checking');
    s.classList.add(kind);
    const gpu = text.match(/^(GTX 1060 · )(.*)$/);  // на узком экране остаётся только «Online»
    if (gpu) $('laStatusText').replaceChildren(el('span', 'la-long', gpu[1]), document.createTextNode(gpu[2]));
    else $('laStatusText').textContent = text;
    s.title = `${title} · нажмите, чтобы проверить ещё раз`;
  }
  async function refreshStatus() {
    showStatus('checking', 'Проверка…', 'Соединение с домашним ПК');
    try {
      const r = await fetch(API.status, { headers: { Accept: 'application/json' }, cache: 'no-store' });
      const s = await r.json();
      state.online = r.ok && s.status === 'online';
      if (state.online) {
        state.modes = Array.isArray(s.modes) && s.modes.length ? s.modes : ['qa', 'draft'];
        applyModes();
        const tr = s.translator === 'warming' ? ' · переводчик KZ прогревается' : '';
        showStatus('online', 'GTX 1060 · Online',
          `Модель ${s.model || 'qwen-kz-lite'} готова${tr} · проверено ${new Date().toLocaleTimeString('ru-RU')}`);
      } else {
        showStatus('offline', 'Offline', 'Домашний компьютер выключен или туннель недоступен');
      }
    } catch (_) {
      state.online = false;
      showStatus('offline', 'Offline', LOCAL ? 'Сервер узла не отвечает' : 'Не удалось связаться с сервером khalen-k.com');
    } finally {
      state.checked = true;
      lockComposer();
    }
  }
  $('laStatus').addEventListener('click', () => { if (!state.busy) refreshStatus(); });
  setInterval(() => { if (!state.busy && document.visibilityState === 'visible') refreshStatus(); }, 60000);

  /* ---------- нормы ответа: RU-фрагменты + казахские эталоны тех же статей ---------- */
  const ACTS = [
    { short: 'ЗПП', rx: /потребител|Тұтынушы/i },
    { short: 'ТК', rx: /Трудовой кодекс|Еңбек кодексі/i },
    { short: 'АППК', rx: /АППК|ӘРПК/ },
    { short: 'ГК', rx: /ГК РК|ҚР АК/ },
    { short: 'КоАП', rx: /КоАП|ӘҚБтК/ },
    { short: 'Закон об образовании', rx: /Об образовании|Білім туралы/i },
  ];
  const actOf = (h) => (ACTS.find((a) => a.rx.test(h || '')) || {}).short || null;
  const ruNum = (h) => ((h || '').match(/Статья\s+(\d+(?:-\d+)?)/) || [])[1] || null;
  const kzNum = (h) => ((h || '').match(/(\d+(?:-\d+)?)-бап/) || [])[1] || null;

  function buildNorms(r) {
    const cites = (r.kz_citations || []).map((c) => ({ c, act: actOf(c.header), num: kzNum(c.header), used: false }));
    const norms = (r.fragments || []).map((f) => {
      const act = actOf(f.header), num = ruNum(f.header), parts = f.parts || [];
      const m = cites.find((x) => !x.used && x.act === act && x.num === num && num
        && (!x.c.part || !parts.length || parts.includes(String(x.c.part))));
      if (m) m.used = true;
      return { act, num, parts, frag: f, cite: m ? m.c : null };
    });
    for (const x of cites) {  // казахский эталон без русской пары — тоже норма ответа
      if (!x.used) norms.push({ act: x.act, num: x.num, parts: x.c.part ? [String(x.c.part)] : [], frag: null, cite: x.c });
    }
    return norms;
  }
  function normLabel(n) {
    if (n.num) return `${n.act || 'ст.'}${n.act ? ' ст.' : ''} ${n.num}${n.parts.length ? ` ч. ${n.parts.join(', ')}` : ''}`;
    const h = (n.frag || n.cite || {}).header || 'Норма';
    return h.length > 42 ? `${h.slice(0, 40)}…` : h;
  }
  // «[ст. 14 ч. 1]», «[1, ст. 14 ч. 2]», «[14-бап 1-бөлік]» → номер нормы ответа (или -1)
  // «[1, ч. 1]» — номер найденного фрагмента (как в списке источников) без номера статьи
  function findNorm(norms, ref) {
    const num = (ref.match(/(?:ст\.?|стать\S*)\s*(\d+(?:-\d+)?)/i) || ref.match(/(\d+(?:-\d+)?)-бап/) || [])[1];
    const part = (ref.match(/ч\.?\s*(\d+)/i) || ref.match(/(\d+)-бөлік/) || [])[1];
    const fragNo = (ref.match(/^\s*(\d+)\s*(?:,|$)/) || [])[1];
    if (fragNo && !num) return norms.findIndex((n) => n.frag && String(n.frag.n) === fragNo);
    if (!num) return -1;
    let i = norms.findIndex((n) => n.num === num && part && n.parts.includes(part));
    if (i < 0) i = norms.findIndex((n) => n.num === num);
    return i;
  }

  /* ---------- сноски о поправках (adilet) ---------- */
  // Текст сноски → узлы: номера законов о поправках («№ 504-V») из links — ссылки на adilet.zan.kz.
  function linkifyNodes(text, links) {
    const queues = new Map();
    for (const l of Array.isArray(links) ? links : []) {
      if (!l || typeof l.label !== 'string' || !l.label || !safeUrl(l.url)) continue;
      if (!queues.has(l.label)) queues.set(l.label, []);
      queues.get(l.label).push(l.url);
    }
    const s = String(text == null ? '' : text);
    if (!queues.size) return [document.createTextNode(s)];
    const alt = [...queues.keys()].sort((a, b) => b.length - a.length).map((k) => k.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
    const rx = new RegExp(`(?:${alt.join('|')})(?![\\p{L}\\p{N}-])`, 'gu');  // «№ 504-V» не внутри «№ 504-VI»
    const out = [];
    let last = 0;
    for (const m of s.matchAll(rx)) {
      const q = queues.get(m[0]);
      const url = q.length > 1 ? q.shift() : q[0];
      if (m.index > last) out.push(document.createTextNode(s.slice(last, m.index)));
      out.push(link(url, m[0], 'la-law', 'Закон о поправках на adilet.zan.kz'));
      last = m.index + m[0].length;
    }
    if (last < s.length) out.push(document.createTextNode(s.slice(last)));
    return out;
  }
  function amendNodes(x, histTitle) {
    const nodes = [];
    const links = Array.isArray(x.amendment_links) ? x.amendment_links : [];
    if (x.amendment_label) {
      const badge = el('span', 'la-amend' + (x.status === 'repealed' ? ' repealed' : ''));
      badge.append(...linkifyNodes(x.amendment_label, [...links].reverse()));  // последнее упоминание закона
      nodes.push(badge);
    }
    if (x.amendment_info) {
      const hist = el('details', 'la-amend-hist');
      const p = el('p');
      p.append(...linkifyNodes(x.amendment_info, links));
      hist.append(el('summary', null, histTitle), p);
      nodes.push(hist);
    }
    return nodes;
  }
  const adiletLink = (u, text, what) => link(u, text, 'la-adilet', `Откроется ${what} на adilet.zan.kz с подсветкой пункта`);

  /* ---------- отметка просмотренных норм ----------
     Чип статьи, ссылка-ссылка в тексте ответа, сноска, номер закона о поправках, «Открыть на adilet» — после клика
     ПОСТОЯННАЯ оранжевая обводка (.la-active), без таймера; норма, открытая в шторке, — .flash. Сброс — новый запрос. */
  const ACTIVE_SEL = 'a.la-law, a.la-adilet, .la-amend-hist > summary, .la-chip, .la-ref';
  // Содержимое шторки строится один раз на ответ и переиспользуется: отметки .la-active и раскрытые сноски
  // внутри неё сохраняются при переоткрытии и переходе к другой норме. Сброс всего — только при новом запросе.
  let drawerCache = new WeakMap();
  const drawerViews = new Set();
  const clearActive = () => {
    const roots = [document, ...drawerViews];
    roots.forEach((root) => root.querySelectorAll('.la-active, .flash').forEach((n) => n.classList.remove('la-active', 'flash')));
  };
  document.addEventListener('click', (e) => {
    const node = e.target.closest(ACTIVE_SEL);
    if (!node || !(node.closest('#laThread') || node.closest('#laDrawer'))) return;
    node.classList.add('la-active');
    // клик мышью/пальцем: снимаем фокус, иначе вернувшаяся из новой вкладки ссылка снова рисует рамку фокуса
    if (e.detail > 0 && node.tagName === 'A') setTimeout(() => node.blur(), 0);
  });

  /* ---------- боковая панель эталонов Әділет ---------- */
  let drawerReturn = null;
  function openDrawer(r, focus, trigger) {
    let view = drawerCache.get(r);
    if (!view) {
      view = el('div', 'la-drawer-view');
      view.append(...drawerNodes(r));
      drawerCache.set(r, view);
      drawerViews.add(view);
    }
    const body = $('laDrawerBody');
    if (body.firstChild !== view) body.replaceChildren(view);
    $('laBackdrop').hidden = false;
    const d = $('laDrawer');
    d.classList.add('open');
    d.setAttribute('aria-hidden', 'false');
    drawerReturn = trigger || document.activeElement;
    // активная статья шторки — одна (.flash); отметки .la-active на ссылках и сносках остаются
    view.querySelectorAll('.la-norm.flash').forEach((n) => n.classList.remove('flash'));
    const target = focus >= 0 ? view.querySelector(`.la-norm[data-i="${focus}"]`) : null;
    if (target) {
      target.classList.add('flash');
      requestAnimationFrame(() => target.scrollIntoView({ block: 'start' }));
    } else body.scrollTop = 0;
    setTimeout(() => $('laDrawerClose').focus({ preventScroll: true }), 50);  // фокус в диалог, не подсветка
  }
  function drawerNodes(r) {
    const norms = buildNorms(r);
    const both = r.lang === 'both';
    const nodes = norms.map((n, i) => {
      const sec = el('section', 'la-norm');
      sec.dataset.i = String(i);
      sec.append(el('p', 'la-norm-act', normLabel(n)));
      const c = n.cite, f = n.frag;
      if (c && both) {
        let h = c.header || '';
        if (c.part) h += ` — ${c.part}-бөлік`;
        if (c.subitems && c.subitems.length) h += ` (${c.subitems.join(', ')} тармақшалар)`;
        sec.append(el('h3', null, h));
        sec.append(c.text ? el('p', 'la-norm-text kz', c.text) : el('p', 'la-empty', 'Казахский текст этой части отсутствует в базе.'));
        const lk = el('div', 'la-norm-links');
        const u = safeUrl(c.url);
        if (u) lk.append(adiletLink(u, 'Ресми мәтін · adilet.zan.kz ↗', c.part ? `${c.part}-бөлік` : 'бап'));
        if (c.truncated) lk.append(el('span', 'la-dim', 'мәтін қысқартылған'));
        if (lk.childNodes.length) sec.append(lk);
        sec.append(...amendNodes(c, 'Бапқа енгізілген барлық өзгерістер'));
      } else if (f) {
        sec.append(el('h3', null, f.header || ''));
        if (!both) sec.append(el('p', 'la-empty', 'Выбран вывод «Только RU» — казахский эталон не запрашивался.'));
      }
      if (f) {
        const d = el('details', 'la-norm-ru');
        d.open = !(c && both);
        let s = 'Русский оригинал';
        if (f.parts && f.parts.length) s += ` · ч. ${f.parts.join(', ')}`;
        if (f.subitems && f.subitems.length) s += ` · пп. ${f.subitems.join(', ')}`;
        const sum = el('summary', null, s);
        if (f.paired_with) sum.append(el('span', 'la-pair', ` · в паре с ${f.paired_with}`));
        d.append(sum, el('pre', null, f.text || ''));
        const lk = el('div', 'la-norm-links');
        const u = safeUrl(f.url);
        if (u) lk.append(adiletLink(u, 'Открыть на adilet.zan.kz ↗', f.parts && f.parts.length ? `ч. ${f.parts.join(', ')}` : 'статья'));
        if (lk.childNodes.length) d.append(lk);
        d.append(...amendNodes(f, 'Все изменения статьи'));
        sec.append(d);
      }
      return sec;
    });
    if (!nodes.length) nodes.push(el('p', 'la-empty', 'Ответ не опирается на статьи базы — эталонных текстов нет.'));
    nodes.push(el('p', 'la-drawer-foot', 'Тексты — дословно из ИПС «Әділет» (adilet.zan.kz). Сверяйте актуальную редакцию по ссылкам.'));
    return nodes;
  }
  function closeDrawer() {
    const d = $('laDrawer');
    if (!d.classList.contains('open')) return;
    d.classList.remove('open');
    d.setAttribute('aria-hidden', 'true');
    $('laBackdrop').hidden = true;
    if (drawerReturn && document.contains(drawerReturn)) drawerReturn.focus({ preventScroll: true });
    drawerReturn = null;
  }
  $('laDrawerClose').addEventListener('click', closeDrawer);
  $('laBackdrop').addEventListener('click', closeDrawer);
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeDrawer(); });

  /* ---------- сообщения ---------- */
  const HEAD_RX = /^\s*\**\s*(Что делать|Не істеу керек|Уточните,? пожалуйста|Нақтылап жіберіңізші)\s*:?\s*\**\s*(.*)$/i;
  // Строка → узлы: **жирный** и ссылки [ст. 14 ч. 1] (кнопка открывает норму в шторке)
  function inlineNodes(s, r, norms) {
    const out = [];
    const rx = /\*\*([^*\n]+)\*\*|\[([^\]\n]{1,40})\]/g;
    let last = 0;
    for (const m of s.matchAll(rx)) {
      if (m.index > last) out.push(document.createTextNode(s.slice(last, m.index)));
      if (m[1] != null) out.push(el('strong', null, m[1]));
      else {
        const i = findNorm(norms, m[2]);
        if (i >= 0) {
          const b = el('button', 'la-ref', m[2]);
          b.type = 'button';
          b.title = `Открыть ${normLabel(norms[i])} — эталон Әділет`;
          b.addEventListener('click', () => openDrawer(r, i, b));
          out.push(b);
        } else out.push(document.createTextNode(m[0]));
      }
      last = m.index + m[0].length;
    }
    if (last < s.length) out.push(document.createTextNode(s.slice(last)));
    return out;
  }
  function formatAnswer(text, r, norms) {
    const box = el('div', 'la-answer');
    let list = null, para = null;
    const endBlocks = () => { list = null; para = null; };
    for (const raw of String(text || '').split('\n')) {
      const line = raw.trimEnd();
      if (!line.trim()) { endBlocks(); continue; }
      const h = line.match(HEAD_RX);
      if (h) {
        endBlocks();
        box.append(el('p', 'la-h', `${h[1]}:`));
        if (h[2]) { para = el('p'); para.append(...inlineNodes(h[2], r, norms)); box.append(para); }
        continue;
      }
      const li = line.match(/^\s*(?:(\d+)[.)]|[-•*])\s+(.*)$/);
      if (li) {
        const tag = li[1] ? 'OL' : 'UL';
        if (!list || list.tagName !== tag) {
          list = el(tag.toLowerCase());
          if (li[1] && li[1] !== '1') list.start = Number(li[1]);
          box.append(list);
        }
        para = null;
        const item = el('li');
        item.append(...inlineNodes(li[2], r, norms));
        list.append(item);
        continue;
      }
      list = null;
      if (para) para.append(document.createElement('br'));
      else { para = el('p'); box.append(para); }
      para.append(...inlineNodes(line, r, norms));
    }
    return box;
  }

  function addUser(text, mode) {
    const li = el('li', 'la-msg user');
    if (mode !== 'qa') li.append(el('span', 'la-mode-tag', MODE_NAME[mode]));
    li.append(el('div', 'la-bubble', text));
    $('laThread').append(li);
    return li;
  }
  function botShell(mode) {
    const li = el('li', 'la-msg bot');
    const body = el('div', 'la-bot-body');
    const name = el('div', 'la-bot-name', 'ИИ-ассистент');
    name.append(el('span', 'la-mode-tag', MODE_NAME[mode]));
    body.append(name);
    li.append(el('div', 'la-avatar', '⚖'), body);
    return { li, body };
  }
  let tick = null;
  function addPending(mode) {
    const { li, body } = botShell(mode);
    li.classList.add('pending');
    const t = el('div', 'la-typing');
    const dots = el('span', 'la-dots');
    dots.append(el('i'), el('i'), el('i'));
    const txt = el('span', null, `${BUSY[mode === 'chat' && state.ui_lang === 'kz' ? 'kz' : mode]}…`);
    const timer = el('span', 'la-dim');
    t.append(dots, txt, timer);
    body.append(t);
    $('laThread').append(li);
    const t0 = Date.now();
    clearInterval(tick);
    tick = setInterval(() => { timer.textContent = `${Math.round((Date.now() - t0) / 1000)} с`; }, 500);
    return li;
  }

  function renderBot(li, r) {
    clearInterval(tick);
    const { li: fresh, body } = botShell(r.mode);
    li.replaceWith(fresh);
    const norms = buildNorms(r);
    const paper = r.mode === 'draft' && !!r.stats;
    if (paper) body.append(el('div', 'la-paper', r.answer || ''));
    else body.append(formatAnswer(r.answer, r, norms));

    // чипы норм: клик открывает шторку с эталоном
    const chips = el('div', 'la-chips');
    norms.forEach((n, i) => {
      const b = el('button', 'la-chip' + (((n.frag || n.cite || {}).status === 'repealed') ? ' repealed' : ''));
      b.type = 'button';
      b.append(document.createTextNode(`📜 ${normLabel(n)}`));
      if (r.lang === 'both' && n.cite && n.cite.text) b.append(el('span', 'la-chip-sub', '· Әділет KZ'));
      b.title = (n.frag || n.cite).header || '';
      b.addEventListener('click', () => openDrawer(r, i, b));
      chips.append(b);
    });
    if (norms.length && r.lang === 'both' && (r.kz_citations || []).length) {
      const b = el('button', 'la-chip kz', 'Ресми мәтін · Әділет KZ');
      b.type = 'button';
      b.title = 'Все нормы ответа — дословно на казахском и русском';
      b.addEventListener('click', () => openDrawer(r, -1, b));
      chips.append(b);
    }
    if (chips.childNodes.length) body.append(chips);

    if (r.mode === 'chat') body.append(caseBlock(r.case_state || dialog.caseState, r.ui_lang === 'kz'));

    const warns = r.warnings || [];
    if (warns.length) {
      const d = el('details', 'la-warns');
      d.append(el('summary', null, `Примечания (${warns.length})`));
      const ul = el('ul');
      ul.append(...warns.map((w) => el('li', null, w)));
      d.append(ul);
      body.append(d);
    }

    const act = el('div', 'la-actions');
    const copy = el('button', 'la-ghost', paper ? 'Скопировать документ' : 'Скопировать');
    copy.type = 'button';
    let withKz = null;
    if (paper && (r.kz_citations || []).some((c) => c.text)) {
      withKz = el('input');
      withKz.type = 'checkbox';
      const lab = el('label', 'la-check');
      lab.append(withKz, document.createTextNode('+ KZ-текст норм'));
      act.append(copy, lab);
    } else act.append(copy);
    copy.addEventListener('click', async () => {
      const ok = await copyText(copyPayload(r, withKz && withKz.checked));
      const old = copy.textContent;
      copy.textContent = ok ? 'Скопировано ✓' : 'Не удалось скопировать';
      setTimeout(() => { copy.textContent = old; }, 1800);
    });
    const meta = [];
    if (r.stats) meta.push(`${r.model || 'qwen-kz-lite'} · ${r.stats.completion_tokens} ток. за ${r.stats.seconds} с`);
    if (r.search_ms != null) meta.push(`поиск ${r.search_ms} мс`);
    const a = r.analysis || {};
    if (LOCAL && a.source) meta.push(`разбор: ${a.source}${a.ms ? ` ${a.ms} мс` : ''}`);
    if (meta.length) act.append(el('span', 'la-meta', meta.join(' · ')));
    body.append(act);
    updateDocButtons();
    return fresh;
  }

  function caseBlock(cs, kz) {
    cs = cs || {};
    const facts = cs.facts || [], missing = cs.missing_info || [];
    const d = el('details', 'la-case');
    d.open = !!cs.ready_for_draft;
    const sum = el('summary');
    const n = facts.length;
    sum.append(document.createTextNode(`🗂 ${kz ? 'Іс досьесі / ' : ''}Досье дела (${n} ${plural(n, 'факт', 'факта', 'фактов')})`));
    if (cs.ready_for_draft) sum.append(el('span', 'la-case-ready-tag', '· готово к документу'));
    d.append(sum);
    const b = el('div', 'la-case-body');
    if (facts.length) {
      b.append(el('div', 'la-lbl', kz ? 'Фактілер / Факты' : 'Факты'));
      const ul = el('ul');
      ul.append(...facts.map((f) => el('li', null, f)));
      b.append(ul);
    }
    if (missing.length) {
      b.append(el('div', 'la-lbl', kz ? 'Агентке жетіспейді / Не хватает' : 'Агенту не хватает'));
      const ul = el('ul');
      ul.append(...missing.map((m) => el('li', null, m)));
      b.append(ul);
    }
    const btn = el('button', 'la-makedoc ' + (cs.ready_for_draft ? 'la-primary' : 'la-primary soft'), 'Сформировать документ по диалогу');
    btn.type = 'button';
    btn.addEventListener('click', makeDoc);
    b.append(btn, el('p', 'la-case-note', 'Досье хранится только в этой вкладке и исчезнет при «Новом чате» или закрытии страницы.'));
    d.append(b);
    return d;
  }
  // кнопка «Сформировать документ» активна только у последнего досье
  function updateDocButtons() {
    const all = [...document.querySelectorAll('.la-makedoc')];
    all.forEach((b, i) => {
      b.disabled = i !== all.length - 1 || state.busy || !state.online || !state.modes.includes('draft') || !dialog.users.length;
      b.title = b.disabled && i !== all.length - 1 ? 'Документ формируется по последнему досье' : 'Черновик претензии или жалобы по фактам из диалога';
    });
  }

  /* ---------- копирование ---------- */
  function copyPayload(r, withKz) {
    let t = r.answer || '';
    if (withKz && r.kz_citations && r.kz_citations.length) {
      t += '\n\n— Қазақ тіліндегі ресми мәтін / Официальный текст на казахском —\n\n' + r.kz_citations
        .filter((c) => c.text).map((c) => `${c.header}${c.part ? ` — ${c.part}-бөлік` : ''}\n${c.text}`).join('\n\n');
    }
    return t;
  }
  async function copyText(text) {
    try { await navigator.clipboard.writeText(text); return true; } catch (_) {
      const ta = document.createElement('textarea');  // http через туннель — без secure context
      ta.value = text; ta.setAttribute('readonly', ''); ta.className = 'la-offscreen';
      document.body.append(ta); ta.select();
      let ok = false;
      try { ok = document.execCommand('copy'); } catch (_) { ok = false; }
      ta.remove();
      return ok;
    }
  }

  /* ---------- запросы ---------- */
  function setBusy(on) {
    state.busy = on;
    if (!on) clearInterval(tick);
    lockComposer();
  }
  async function request(payload) {
    const headers = { 'Content-Type': 'application/json', Accept: 'application/json' };
    if (LOCAL && token()) headers['X-Node-Token'] = token();
    const res = await fetch(API.ask, { method: 'POST', headers, body: JSON.stringify(payload) });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      if (data.code === 'offline') { state.online = false; refreshStatus(); }
      const msg = res.status === 429 && !data.code ? 'Слишком много запросов — подождите минуту.' : (data.detail || data.error);
      throw new Error(typeof msg === 'string' && msg ? msg : `Ошибка HTTP ${res.status}`);
    }
    return data;
  }
  function failed(pending, err, fallback) {
    clearInterval(tick);
    const { li, body } = botShell('qa');
    body.querySelector('.la-bot-name').lastChild.remove();
    body.append(el('div', 'la-error', err && err.message ? err.message : fallback));
    li.setAttribute('role', 'alert');
    pending.replaceWith(li);
  }
  async function run(question, mode, payload, userLi) {
    clearActive();
    showWelcome(false);
    const pending = addPending(mode);
    userLi.scrollIntoView({ block: 'start', behavior: 'smooth' });
    setBusy(true);
    try {
      const data = await request(payload);
      return { data, li: renderBot(pending, data) };
    } catch (err) {
      failed(pending, err, 'Не удалось выполнить запрос.');
      return null;
    } finally {
      setBusy(false);
    }
  }
  async function send(text) {
    const question = String(text || '').trim();
    if (!question || state.busy || !state.online) return;
    const mode = state.mode, chat = mode === 'chat';
    const payload = { question, profile: state.profile, mode, lang: state.lang };
    if (chat) {
      Object.assign(payload, { lang: 'both', ui_lang: state.ui_lang, case_state: dialog.caseState,
                               history: dialog.history.slice(-HISTORY_TURNS) });
    }
    const userLi = addUser(question, mode);
    $('laQ').value = '';
    autosize();
    const res = await run(question, mode, payload, userLi);
    if (!res) {  // реплика не дошла: текст возвращается в поле ввода
      if (!$('laQ').value) { $('laQ').value = question; autosize(); }
      lockComposer();
      return;
    }
    const { data } = res;
    if (chat) {
      const ru = data.question_ru || question;
      if (ru !== question) {  // казахский диалог: что понял агент (перевод KZ→RU)
        const u = el('div', 'la-understood');
        u.append(el('b', null, 'Түсінілгені / понято как: '), document.createTextNode(ru));
        userLi.append(u);
      }
      dialog.users.push({ text: question, ru });
      // в историю — версии реплик, на которых рассуждает модель (в казахском диалоге — русские)
      const turn = Array.isArray(data.history_turn) && data.history_turn.length ? data.history_turn
        : [{ role: 'user', text: question }, { role: 'assistant', text: data.answer || '' }];
      dialog.history = dialog.history.concat(turn.map((h) => ({ role: h.role, text: String(h.text).slice(0, HISTORY_CHARS) })))
        .slice(-HISTORY_TURNS);
      if (data.case_state) dialog.caseState = data.case_state;
      updateDocButtons();
    }
    lockComposer();
  }
  // «Сформировать документ по диалогу»: досье и история → конвейер mode=draft (режим диалога не меняется)
  async function makeDoc() {
    const lastUser = dialog.users[dialog.users.length - 1];
    if (!lastUser || state.busy || !state.online) return;
    const userLi = addUser('Сформируй документ по диалогу', 'draft');
    await run(lastUser.ru, 'draft', {
      question: (lastUser.ru || lastUser.text).slice(0, 2000), profile: 'legal', mode: 'draft', lang: 'both',
      case_state: dialog.caseState, history: dialog.history.slice(-HISTORY_TURNS) }, userLi);
    lockComposer();
  }
  // «+ Новый чат»: сброс памяти вкладки, ленты и отметок просмотренных норм
  $('laNewChat').addEventListener('click', () => {
    if (state.busy) return;
    dialog = freshChat();
    drawerCache = new WeakMap();  // новый чат: сохранённые шторки старых ответов больше не нужны
    drawerViews.clear();
    closeDrawer();
    clearActive();
    $('laThread').replaceChildren();
    showWelcome(true);
    $('laQ').value = '';
    autosize();
    lockComposer();
    $('laQ').focus();
  });

  /* ---------- поле ввода ---------- */
  function autosize() {
    const q = $('laQ');
    q.style.height = 'auto';
    q.style.height = `${Math.min(q.scrollHeight, 200)}px`;
    $('laGo').disabled = !state.online || state.busy || !q.value.trim();
  }
  $('laQ').addEventListener('input', autosize);
  $('laQ').addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); send($('laQ').value); }
  });
  $('laForm').addEventListener('submit', (e) => { e.preventDefault(); send($('laQ').value); });

  applyMode();
  lockComposer();
  refreshStatus();
})();
