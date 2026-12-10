/* Local AI page (/local-ai/): status of the home GPU node + requests through /api/local-node/*.
   The node's address and token never reach the browser — the khalen-k.com backend adds them. */
(() => {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const state = { mode: 'qa', profile: 'legal', lang: 'both', online: false, busy: false, result: null };

  const UI = {
    qa: { label: 'Ваш вопрос', go: 'Спросить', busy: 'Анализирую на домашней GTX 1060…',
          ph: 'Например: в какой срок продавец обязан вернуть деньги за некачественный товар?' },
    draft: { label: 'Опишите ситуацию: кто, что нарушил, когда, какие суммы и сроки', go: 'Составить черновик',
             busy: 'Составляю документ на домашней GTX 1060…',
             ph: 'Например: купил телефон 3 недели назад, он перестал заряжаться, продавец отказывается вернуть деньги.' },
  };

  /* ---------- segmented controls ---------- */
  function setSeg(name, value) {
    state[name] = value;
    document.querySelectorAll(`.seg[data-name="${name}"] button`).forEach((b) => {
      const on = b.dataset.value === value;
      b.classList.toggle('active', on);
      b.setAttribute('aria-checked', on ? 'true' : 'false');
    });
    if (name === 'mode') applyMode();
  }
  function applyMode() {
    const ui = UI[state.mode];
    $('laQLabel').textContent = ui.label;
    $('laQ').placeholder = ui.ph;
    $('laGo').textContent = ui.go;
    // a document draft is built only from the law base
    document.querySelectorAll('.seg[data-name="profile"] button').forEach((b) => {
      b.disabled = state.mode === 'draft' && b.dataset.value !== 'legal';
    });
    if (state.mode === 'draft' && state.profile !== 'legal') setSeg('profile', 'legal');
  }
  document.querySelectorAll('.seg[data-name]').forEach((seg) => {
    seg.addEventListener('click', (e) => {
      const b = e.target.closest('button');
      if (b && !b.disabled && !state.busy) setSeg(seg.dataset.name, b.dataset.value);
    });
  });

  /* ---------- node status ---------- */
  function lockForm() {
    const locked = !state.online || state.busy;
    $('laForm').classList.toggle('locked', !state.online);
    $('laQ').disabled = !state.online;
    $('laGo').disabled = locked;
    $('laOffline').hidden = state.online;
  }
  function showStatus(kind, title, sub) {
    const box = document.querySelector('.la-status');
    box.classList.remove('online', 'offline', 'checking');
    box.classList.add(kind);
    $('laStatusTitle').textContent = title;
    $('laStatusSub').textContent = sub;
  }
  async function refreshStatus() {
    showStatus('checking', 'Проверяем узел…', 'Соединение с домашним ПК');
    $('laRefresh').disabled = true;
    try {
      const r = await fetch('/api/local-node/status', { headers: { Accept: 'application/json' }, cache: 'no-store' });
      const s = await r.json();
      state.online = r.ok && s.status === 'online';
      if (state.online) {
        showStatus('online', 'GTX 1060 · Online', `Модель ${s.model || 'qwen-kz-lite'} готова · проверено ${new Date().toLocaleTimeString('ru-RU')}`);
      } else {
        showStatus('offline', 'Локальный узел сейчас спит · Offline', 'Домашний компьютер выключен или туннель недоступен');
      }
    } catch (_) {
      state.online = false;
      showStatus('offline', 'Локальный узел сейчас спит · Offline', 'Не удалось связаться с сервером khalen-k.com');
    } finally {
      $('laRefresh').disabled = false;
      lockForm();
    }
  }
  $('laRefresh').addEventListener('click', refreshStatus);

  /* ---------- подсветка после клика: сноски и ссылки на законы ведут себя одинаково ---------- */
  const FLASH_MS = 2500;
  const FLASH_SEL = 'a.la-law, a.la-adilet, .la-amend-hist > summary';
  function flash(node) {
    clearTimeout(node._laFlashTimer);
    node.classList.remove('la-flash');
    void node.offsetWidth;  // перезапуск, если кликнули повторно до окончания подсветки
    node.classList.add('la-flash');
    node._laFlashTimer = setTimeout(() => node.classList.remove('la-flash'), FLASH_MS);
  }
  // Один обработчик на весь блок результатов (карточки перерисовываются при каждом ответе).
  $('laOut').addEventListener('click', (e) => {
    const node = e.target.closest(FLASH_SEL);
    if (!node || !$('laOut').contains(node)) return;
    flash(node);
    // Клик мышью/пальцем (detail > 0): снимаем фокус, иначе ссылка, открывшая новую вкладку, при возврате
    // на страницу снова получает фокус и браузер рисует постоянную рамку. Клавиатура (Enter, detail = 0) — фокус
    // остаётся для доступности.
    if (e.detail > 0) setTimeout(() => node.blur(), 0);
  });
  setInterval(() => { if (!state.busy && document.visibilityState === 'visible') refreshStatus(); }, 60000);

  /* ---------- rendering ---------- */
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
  // Текст сноски → узлы DOM: текст — textContent, номера законов о поправках («№ 504-V») из links — ссылки на
  // adilet.zan.kz (закон о поправках, якорь на пункт, меняющий статью). innerHTML не используется.
  // Один номер может встретиться несколько раз — ссылки берутся по порядку.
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
  // Бейдж редакции (номер последнего закона — ссылка) + раскрывающийся блок всех сносок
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
  // Ссылка ведёт прямо к статье (#z…) и подсвечивает пункт через текстовый фрагмент (#…:~:text=…)
  const adiletLink = (u, what) => link(u, 'Открыть на adilet.zan.kz ↗', 'la-adilet',
    `Откроется ${what} на adilet.zan.kz с подсветкой пункта`);

  function render(r) {
    state.result = r;
    const draft = r.mode === 'draft';
    const realDoc = draft && !!r.stats;
    $('laAnswerTitle').textContent = draft ? 'Черновик документа (RU)' : 'Ответ (RU)';
    $('laAnswer').textContent = r.answer || '';
    $('laAnswer').classList.toggle('doc', realDoc);
    $('laTools').hidden = !r.answer;
    $('laCopy').textContent = draft ? 'Скопировать документ' : 'Скопировать ответ';
    $('laCopyKz').disabled = !(r.kz_citations && r.kz_citations.length);

    const w = $('laWarnings');
    w.replaceChildren(...(r.warnings || []).map((t) => el('li', null, t)));

    const meta = [];
    if (r.stats) meta.push(`${r.model || 'qwen-kz-lite'} · ${r.stats.completion_tokens} ток. за ${r.stats.seconds} с`);
    if (r.search_ms != null) meta.push(`поиск по базе ${r.search_ms} мс`);
    if (r.context_tokens_est != null) meta.push(`контекст ≈${r.context_tokens_est} ток.`);
    $('laMeta').textContent = meta.join(' · ');

    const cites = $('laCites');
    if (r.lang !== 'both') {
      cites.replaceChildren(el('p', 'la-empty', 'Выбран режим «Только RU». Включите «RU + Эталонный KZ из Әділет», чтобы увидеть казахский текст.'));
    } else if (!r.kz_citations || !r.kz_citations.length) {
      cites.replaceChildren(el('p', 'la-empty', 'Нет цитат: ответ не опирается на статьи базы.'));
    } else {
      cites.replaceChildren(...r.kz_citations.map((c) => {
        const box = el('div', 'la-cite');
        let h = c.header || '';
        if (c.part) h += ` — ${c.part}-бөлік`;
        if (c.subitems && c.subitems.length) h += ` (${c.subitems.join(', ')} тармақшалар)`;
        box.append(el('h4', null, h));
        box.append(c.text ? el('p', null, c.text) : el('p', 'la-empty', 'Казахский текст этой части отсутствует в базе.'));
        const u = safeUrl(c.url);
        if (u) {
          const p = el('p', 'la-cite-link muted');
          if (c.truncated) p.append('Текст сокращён · ');
          p.append(adiletLink(u, c.part ? `${c.part}-бөлік` : 'бап'));
          box.append(p);
        }
        box.append(...amendNodes(c, 'Бапқа енгізілген барлық өзгерістер'));
        return box;
      }));
    }

    const src = $('laSources');
    const frags = r.fragments || [];
    if (!frags.length) {
      src.replaceChildren(el('li', 'la-empty', 'Подходящие статьи не найдены'));
    } else {
      src.replaceChildren(...frags.map((f) => {
        const li = el('li');
        const d = el('details');
        let s = f.header || '';
        if (f.parts && f.parts.length) s += ` · ч. ${f.parts.join(', ')}`;
        if (f.subitems && f.subitems.length) s += ` · пп. ${f.subitems.join(', ')}`;
        const sum = el('summary', null, s);
        if (f.paired_with) sum.append(el('span', 'la-pair', `в паре с ${f.paired_with}`));
        d.append(sum);
        d.append(el('pre', null, f.text || ''));
        li.append(d);
        const u = safeUrl(f.url);  // видна без раскрытия статьи
        if (u) li.append(adiletLink(u, f.parts && f.parts.length ? `ч. ${f.parts.join(', ')}` : 'статья'));
        // сведения о последней редакции (из сносок adilet), видны без раскрытия статьи
        li.append(...amendNodes(f, 'Все изменения статьи'));
        return li;
      }));
    }
    $('laOut').hidden = false;
    $('laOut').scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  /* ---------- copy ---------- */
  function copyPayload(withKz) {
    const r = state.result;
    if (!r) return '';
    let t = r.answer || '';
    if (withKz && r.kz_citations && r.kz_citations.length) {
      t += '\n\n— Қазақ тіліндегі ресми мәтін / Официальный текст на казахском —\n\n' + r.kz_citations
        .filter((c) => c.text)
        .map((c) => `${c.header}${c.part ? ` — ${c.part}-бөлік` : ''}\n${c.text}`).join('\n\n');
    }
    return t;
  }
  async function copyText(text) {
    try { await navigator.clipboard.writeText(text); return true; } catch (_) {
      const ta = document.createElement('textarea');
      ta.value = text; ta.setAttribute('readonly', '');
      ta.className = 'la-offscreen';
      document.body.append(ta); ta.select();
      let ok = false;
      try { ok = document.execCommand('copy'); } catch (_) { ok = false; }
      ta.remove();
      return ok;
    }
  }
  $('laCopy').addEventListener('click', async () => {
    const b = $('laCopy'); const old = b.textContent;
    const ok = await copyText(copyPayload($('laCopyKz').checked));
    b.textContent = ok ? 'Скопировано ✓' : 'Не удалось скопировать';
    setTimeout(() => { b.textContent = old; }, 1800);
  });

  /* ---------- submit ---------- */
  let tick = null;
  function setBusy(on) {
    state.busy = on;
    $('laBusy').hidden = !on;
    $('laBusyText').textContent = UI[state.mode].busy;
    clearInterval(tick);
    if (on) {
      const t0 = Date.now();
      $('laTimer').textContent = '';
      tick = setInterval(() => { $('laTimer').textContent = `${Math.round((Date.now() - t0) / 1000)} с`; }, 500);
    }
    lockForm();
  }
  function showError(msg) {
    $('laError').textContent = msg;
    $('laError').hidden = !msg;
  }
  async function submit(e) {
    if (e) e.preventDefault();
    const question = $('laQ').value.trim();
    if (!question || state.busy || !state.online) return;
    showError('');
    setBusy(true);
    try {
      const res = await fetch('/api/local-node/ask', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ question, profile: state.profile, mode: state.mode, lang: state.lang }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        if (data.code === 'offline') { state.online = false; refreshStatus(); }
        const msg = res.status === 429 && !data.code ? 'Слишком много запросов — подождите минуту.' : data.detail;
        throw new Error(typeof msg === 'string' ? msg : `Ошибка HTTP ${res.status}`);
      }
      render(data);
    } catch (err) {
      showError(err && err.message ? err.message : 'Не удалось выполнить запрос.');
    } finally {
      setBusy(false);
    }
  }
  $('laForm').addEventListener('submit', submit);
  $('laQ').addEventListener('keydown', (e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) submit(e); });
  $('laQ').addEventListener('input', () => { $('laCount').textContent = String($('laQ').value.length); });

  applyMode();
  lockForm();
  refreshStatus();
})();
