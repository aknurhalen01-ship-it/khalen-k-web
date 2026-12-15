// /pilot-agent: Khalen AI chat. Several chats in this browser (pilot.sessions), the active pair stays in pilot.sid / pilot.key
// (shared with the floating widget on the main page). No inline code (strict CSP), no innerHTML for data.
(function () {
  "use strict";
  var LS_SID = "pilot.sid", LS_KEY = "pilot.key", LS_LANG = "pilot.lang", LS_LIST = "pilot.sessions";
  var T = {
    ru: { name: "Khalen AI · Когнитивный ИИ", hello: "Чем я могу помочь?", newchat: "+ Новый чат", recent: "Недавние",
      untitled: "Новый чат", del: "Удалить чат", menu: "Меню",
      privacy: "Khalen AI может ошибаться — сверяйте нормы по ссылке на Әділет. Не юридическая консультация. История зашифрована, ключ — только в этом браузере.",
      starters: ["Продавец нагрубил при возврате товара", "В акимате отказали устно", "Задерживают зарплату на работе",
                 "Как правильно оформить расписку"],
      label: "Сообщение", ph: "Опишите ситуацию…", send: "Отправить",
      sending: "Секунду…", confirm: "Удалить этот чат? Отменить нельзя.",
      mismatch: "Ключ в этом браузере не подходит к сохранённому чату. Начать новый?", err: "Ошибка: ", pii: "скрыто личных данных: ",
      copy: "Копировать", copied: "Скопировано", draft: "Черновик документа", art: "ст.", open: "Текст на adilet.zan.kz", source: "Открыть источник",
      highlight: "Открыть и подсветить в Әділет ↗", article: "Вся статья",
      think: ["Разбираю детали ситуации…", "Проверяю нормы 6 кодексов РК (Әділет)…", "Собираю план действий…"] },
    kz: { name: "Khalen AI · Когнитивті ЖИ", hello: "Қандай көмек қажет?", newchat: "+ Жаңа чат", recent: "Соңғылар",
      untitled: "Жаңа чат", del: "Чатты жою", menu: "Мәзір",
      privacy: "Khalen AI қателесуі мүмкін — нормаларды Әділет сілтемесі арқылы тексеріңіз. Заң кеңесі емес. Тарих шифрланған, кілт тек осы браузерде.",
      starters: ["Сатушы тауарды қайтарғанда дөрекілік көрсетті", "Әкімдікте ауызша бас тартты", "Жұмыста жалақыны кешіктіреді",
                 "Қолхатты қалай дұрыс жазу керек"],
      label: "Хабарлама", ph: "Жағдайды сипаттаңыз…", send: "Жіберу",
      sending: "Бір сәт…", confirm: "Осы чатты жою керек пе? Қайтару мүмкін емес.",
      mismatch: "Осы браузердегі кілт сақталған чатқа сәйкес келмейді. Жаңасын бастау керек пе?", err: "Қате: ", pii: "жасырылған жеке деректер: ",
      copy: "Көшіру", copied: "Көшірілді", draft: "Құжат жобасы", art: "бап", open: "adilet.zan.kz мәтіні", source: "Дереккөзді ашу",
      highlight: "Әділетте ашып, белгілеу ↗", article: "Бүкіл бап",
      think: ["Жағдайдың егжей-тегжейін талдаймын…", "ҚР 6 кодексінің нормаларын тексеремін (Әділет)…", "Әрекет жоспарын құрастырамын…"] },
    en: { name: "Khalen AI · Cognitive AI", hello: "How can I help you?", newchat: "+ New chat", recent: "Recent",
      untitled: "New chat", del: "Delete chat", menu: "Menu",
      privacy: "Khalen AI can make mistakes — check the norms via the Adilet link. Not legal advice. History is encrypted; the key stays in this browser only.",
      starters: ["A seller was rude when I returned an item", "The akimat refused me verbally", "My salary is being delayed",
                 "How to write a loan receipt properly"],
      label: "Message", ph: "Describe your situation…", send: "Send",
      sending: "One moment…", confirm: "Delete this chat? This cannot be undone.",
      mismatch: "The key in this browser does not match the saved chat. Start a new one?", err: "Error: ", pii: "personal data hidden: ",
      copy: "Copy", copied: "Copied", draft: "Document draft", art: "Art.", open: "Text on adilet.zan.kz", source: "Open source",
      highlight: "Open and highlight on Adilet ↗", article: "Whole article",
      think: ["Looking into the details…", "Checking the 6 codes of Kazakhstan (Adilet)…", "Putting together an action plan…"] }
  };
  var saved = localStorage.getItem(LS_LANG);
  var lang = saved === "kz" || saved === "en" ? saved : "ru";
  var busy = false, history = [];
  var $ = function (id) { return document.getElementById(id); };
  function apiLang() { return lang === "kz" ? "kz" : "ru"; }   // the engine answers in RU / KZ

  function b64u(bytes) {
    var s = ""; for (var i = 0; i < bytes.length; i++) s += String.fromCharCode(bytes[i]);
    return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }
  function newKey() { var b = new Uint8Array(32); crypto.getRandomValues(b); return b64u(b); }
  function key() {
    var k = localStorage.getItem(LS_KEY);
    if (!k || !/^[A-Za-z0-9_-]{43}$/.test(k)) { k = newKey(); localStorage.setItem(LS_KEY, k); localStorage.removeItem(LS_SID); }
    return k;
  }
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function safeLink(href, text) {
    var a = el("a", null, text);
    if (/^https:\/\/adilet\.zan\.kz\//.test(href || "")) { a.href = href; a.target = "_blank"; a.rel = "noopener noreferrer"; }
    return a;
  }

  function extLink(url, text) {          // an open web source: any https page, no referrer, never a script URL
    var a = el("a", null, text);
    if (/^https:\/\/[^\s"<>]+$/.test(url || "")) { a.href = url; a.target = "_blank"; a.rel = "noopener noreferrer nofollow ugc"; a.referrerPolicy = "no-referrer"; }
    return a;
  }

  // ---------------------------------------------------------------- the list of chats (this browser only)
  function list() {
    var first = localStorage.getItem(LS_LIST) === null;
    var l; try { l = JSON.parse(localStorage.getItem(LS_LIST) || "[]"); } catch (e) { l = []; }
    l = Array.isArray(l) ? l.filter(function (s) { return s && s.sid && s.session_key; }) : [];
    var sid = localStorage.getItem(LS_SID), k = localStorage.getItem(LS_KEY);
    if (first && sid && k) {             // once: the old single session becomes the first chat
      l.unshift({ id: sid, sid: sid, session_key: k, title: "", updated_at: Date.now() });
      saveList(l);
    }
    return l;
  }
  function saveList(l) { localStorage.setItem(LS_LIST, JSON.stringify(l.slice(0, 50))); }
  function titleFrom(h) {
    for (var i = 0; i < (h || []).length; i++) {
      if (h[i].r === "u" && h[i].t) { var s = h[i].t.replace(/\s+/g, " ").trim(); return s.length > 38 ? s.slice(0, 38).trim() + "…" : s; }
    }
    return "";
  }
  function remember(sid, k, h) {
    var l = list(), cur = null, title = titleFrom(h);
    l.forEach(function (s) { if (s.sid === sid) cur = s; });
    if (!cur && !title) return;          // a new chat is listed once it has a user message
    if (!cur) { cur = { id: sid, sid: sid, session_key: k }; l.unshift(cur); }
    cur.session_key = k; cur.title = cur.title || title;
    if (title) cur.updated_at = cur.updated_at || Date.now();
    saveList(l);
  }
  function touch(sid) {
    var l = list();
    l.forEach(function (s) { if (s.sid === sid) s.updated_at = Date.now(); });
    l.sort(function (a, b) { return (b.updated_at || 0) - (a.updated_at || 0); });
    saveList(l);
  }
  function renderList() {
    var nav = $("chats"); nav.textContent = "";
    var active = localStorage.getItem(LS_SID);
    list().filter(function (s) { return s.title || s.sid === active; }).forEach(function (s) {
      var row = el("div", "chat" + (s.sid === active ? " on" : ""));
      var b = el("button", "chat-open", s.title || T[lang].untitled); b.type = "button"; b.title = s.title || "";
      if (s.sid === active) b.setAttribute("aria-current", "true");
      b.addEventListener("click", function () { openChat(s); });
      var d = el("button", "chat-del", "✕"); d.type = "button"; d.setAttribute("aria-label", T[lang].del); d.title = T[lang].del;
      d.addEventListener("click", function () { delChat(s); });
      row.appendChild(b); row.appendChild(d); nav.appendChild(row);
    });
  }
  function openChat(s) {
    if (busy) return;
    localStorage.setItem(LS_SID, s.sid); localStorage.setItem(LS_KEY, s.session_key);
    side(false); send("");
  }
  function newChat() {
    if (busy) return;
    localStorage.setItem(LS_KEY, newKey()); localStorage.removeItem(LS_SID);
    side(false); render([]); $("msg").value = ""; grow(); send("");
    $("msg").focus();
  }
  function delChat(s) {
    if (busy || !confirm(T[lang].confirm)) return;
    var done = function () {
      saveList(list().filter(function (x) { return x.sid !== s.sid; }));
      if (localStorage.getItem(LS_SID) === s.sid) newChat(); else renderList();
    };
    post("/api/pilot/clear", { sid: s.sid }).then(done, done);
  }
  function side(open) {
    document.body.classList.toggle("side-open", open);
    $("scrim").hidden = !open;
    $("menu").setAttribute("aria-expanded", String(open));
  }

  // ---------------------------------------------------------------- texts
  function applyLang() {
    var t = T[lang];
    document.documentElement.lang = lang === "kz" ? "kk" : lang;
    document.querySelectorAll("[data-i]").forEach(function (n) { n.textContent = t[n.getAttribute("data-i")]; });
    $("msg").placeholder = t.ph;
    $("sendbtn").setAttribute("aria-label", t.send);
    $("menu").setAttribute("aria-label", t.menu);
    document.querySelectorAll("[data-lang]").forEach(function (b) {
      b.setAttribute("aria-pressed", String(b.getAttribute("data-lang") === lang));
    });
    var st = $("starters"); st.textContent = "";
    t.starters.forEach(function (s) {
      var b = el("button", "starter", s); b.type = "button";
      b.addEventListener("click", function () { send(s); });
      st.appendChild(b);
    });
    renderList();
  }

  // ---------------------------------------------------------------- cards and messages
  function renderCard(c) {
    var t = T[lang];
    if (c.type === "norm" && c.quote) {          // an exact citation with the highlighted sub-point
      var q = el("figure", "card cite");
      q.appendChild(el("figcaption", "cite-ref", c.ref + " — " + c.title));
      var bq = el("blockquote", "cite-text"), i = c.highlight ? c.quote.indexOf(c.highlight) : -1;
      if (i >= 0) {
        bq.appendChild(document.createTextNode(c.quote.slice(0, i)));
        bq.appendChild(el("mark", null, c.highlight));
        bq.appendChild(document.createTextNode(c.quote.slice(i + c.highlight.length)));
      } else { bq.textContent = c.quote; }
      q.appendChild(bq);
      var row = el("p", "cite-links"), go = safeLink(c.url, t.highlight); go.className = "btn small primary";
      row.appendChild(go);
      if (c.article_url) { var ar = safeLink(c.article_url, t.article); ar.className = "btn small ghost"; row.appendChild(ar); }
      q.appendChild(row);
      return q;
    }
    if (c.type === "norm") {
      var n = el("div", "card norm");
      n.appendChild(el("h3", null, (lang === "kz" ? c.num + "-" + t.art : t.art + " " + c.num) + ". " + c.title));
      n.appendChild(el("p", null, c.summary));
      var p = el("p", "arts"); p.appendChild(safeLink(c.url, t.open)); n.appendChild(p);
      return n;
    }
    if (c.type === "source") {                   // an open web source of a web / essay answer
      var sc = el("div", "card source");
      sc.appendChild(el("h3", null, "[" + c.n + "] " + c.title));
      if (c.site) sc.appendChild(el("p", "src-site", c.site));
      var sr = el("p", "src-links"), sl = extLink(c.url, t.source); sl.className = "btn small ghost"; sr.appendChild(sl);
      sc.appendChild(sr);
      return sc;
    }
    if (c.type === "violation") {
      var v = el("div", "card " + (c.sev || "info"));
      v.appendChild(el("h3", null, c.title));
      v.appendChild(el("p", null, c.text));
      if (c.arts && c.arts.length) v.appendChild(el("p", "arts", (lang === "kz" ? "ӘРПК баптары: " : "АППК, ст.: ") + c.arts.join(", ")));
      return v;
    }
    if (c.type === "check" || c.type === "deadline") {
      var d = el("div", "card");
      d.appendChild(el("h3", null, c.title));
      var ul = el("ul", "checks");
      (c.items || []).forEach(function (it) {
        var li;
        if (c.type === "check") {
          li = el("li", it.status, (it.status === "ok" ? "✓ " : it.status === "partial" ? "≈ " : "✗ ") + it.req);
          if (it.match) li.appendChild(el("small", null, it.match));
        } else {
          li = el("li", null, it.label + (it.date ? ": " + it.date : ""));
          if (it.note) li.appendChild(el("small", null, it.note));
        }
        ul.appendChild(li);
      });
      d.appendChild(ul);
      return d;
    }
    return el("div");
  }
  function renderDraft(dr) {
    var box = el("div", "draft");
    box.appendChild(el("strong", null, T[lang].draft));
    var pre = el("pre", null, dr.text);
    var btn = el("button", "btn small", T[lang].copy); btn.type = "button";
    btn.addEventListener("click", function () {
      navigator.clipboard.writeText(dr.text).then(function () { btn.textContent = T[lang].copied; });
    });
    box.appendChild(btn); box.appendChild(pre);
    return box;
  }
  function bubble(role, text) {
    var b = el("div", "msg " + role);
    if (role === "a") b.appendChild(el("div", "ava", "K"));
    var body = el("div", "body"); if (text != null) body.appendChild(el("div", "txt", text));
    b.appendChild(body);
    return b;
  }
  function render(h, animate) {
    history = h || [];
    var log = $("log"); log.textContent = "";
    var hasUser = history.some(function (m) { return m.r === "u"; });
    $("welcome").hidden = hasUser; log.hidden = !hasUser;
    var n = history.length;
    var first = -1; history.some(function (m, i) { if (m.r === "u") { first = i; return true; } return false; });
    if (hasUser) history.forEach(function (m, i) {
      if (i < first) return;                 // the engine's service greeting stays hidden
      var role = m.r === "u" ? "u" : "a", b = bubble(role, m.t), body = b.lastChild;
      if (role === "u" && m.t.length > 400) body.firstChild.classList.add("long");
      if (animate && i === n - 1 && role === "a") b.classList.add("reveal");
      if (m.pii) body.appendChild(el("span", "meta", T[lang].pii + m.pii));
      if (m.c && m.c.length) {
        var cs = el("div", "cards");
        m.c.forEach(function (c, k) {
          var card = renderCard(c);
          if (animate && i === n - 1) card.classList.add("reveal", "d" + Math.min(k + 1, 4));
          cs.appendChild(card);
        });
        body.appendChild(cs);
      }
      if (m.d) body.appendChild(renderDraft(m.d));
      log.appendChild(b);
    });
    var last = n ? history[n - 1] : null;
    renderOptions(hasUser && last && last.r === "a" ? last.o : []);
    var lastMsg = log.lastElementChild;
    if (lastMsg) lastMsg.scrollIntoView({ block: "start", behavior: animate ? "smooth" : "auto" });
    renderList();
  }
  function renderOptions(opts) {
    var box = $("opts"); box.textContent = "";
    (opts || []).forEach(function (o) {
      var b = el("button", "chip", o); b.type = "button";
      b.addEventListener("click", function () { send(o); });
      box.appendChild(b);
    });
  }
  function status(s) { $("status").textContent = s || ""; }

  function post(url, body) {
    return fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, credentials: "same-origin",
      body: JSON.stringify(body) }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (j) { j._status = r.status; return j; });
    });
  }

  // «Thinking»: the user's bubble at once, then ~1.5 s of changing statuses while the request runs in parallel
  function thinking(text) {
    var log = $("log");
    $("welcome").hidden = true; log.hidden = false;
    log.appendChild(bubble("u", text));
    var b = bubble("a"); b.classList.add("thinking"); b.setAttribute("role", "status"); b.setAttribute("aria-live", "polite");
    var dots = el("span", "dots"); dots.setAttribute("aria-hidden", "true");
    for (var i = 0; i < 3; i++) dots.appendChild(el("i"));
    var line = el("span", "think-line", T[lang].think[0]);
    b.lastChild.appendChild(dots); b.lastChild.appendChild(line); log.appendChild(b);
    b.scrollIntoView({ block: "end", behavior: "smooth" });
    renderOptions([]);
    var total = 1500, timers = [];
    [1, 2].forEach(function (k) {
      timers.push(setTimeout(function () {
        line.classList.remove("swap"); void line.offsetWidth; line.classList.add("swap");
        line.textContent = T[lang].think[k];
      }, Math.round(total * k / 3)));
    });
    return { done: new Promise(function (res) { setTimeout(res, total); }),
             stop: function () { timers.forEach(clearTimeout); if (b.parentNode) b.parentNode.removeChild(b); } };
  }

  function send(text) {
    if (busy) return;
    busy = true; $("sendbtn").disabled = true;
    var th = text ? thinking(text) : null;
    if (!th) status(T[lang].sending);
    var k = key();
    var req = post("/api/pilot/step", { sid: localStorage.getItem(LS_SID), key: k, message: text || "", lang: apiLang() });
    Promise.all([req, th ? th.done : null]).then(function (r) { return r[0]; }).then(function (j) {
      busy = false; $("sendbtn").disabled = false; status("");
      if (th) th.stop();
      if (j._status === 409) {
        if (confirm(T[lang].mismatch)) newChat();
        return;
      }
      if (j._status !== 200) { status(T[lang].err + (j.detail || j._status)); return; }
      localStorage.setItem(LS_SID, j.sid);
      if (j.key) { localStorage.setItem(LS_KEY, j.key); k = j.key; }
      if (text) { $("msg").value = ""; grow(); }
      remember(j.sid, k, j.history);
      if (text) touch(j.sid);
      render(j.history, !!th);
    }).catch(function (e) { busy = false; $("sendbtn").disabled = false; if (th) th.stop(); status(T[lang].err + e); });
  }

  function grow() {                    // the composer grows with the text, up to ~8 lines
    var m = $("msg"); m.style.height = "auto"; m.style.height = Math.min(m.scrollHeight, 200) + "px";
  }

  document.addEventListener("DOMContentLoaded", function () {
    applyLang();
    $("form").addEventListener("submit", function (e) {
      e.preventDefault();
      var v = $("msg").value.trim(); if (v) send(v);
    });
    $("msg").addEventListener("keydown", function (e) {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("form").requestSubmit(); }
    });
    $("msg").addEventListener("input", grow);
    $("newchat").addEventListener("click", newChat);
    // the site's theme (/ui.js: data-theme on <html>, remembered in this browser) — the same switch as on the main page
    var themeBtn = $("theme"), dark = function () { return document.documentElement.getAttribute("data-theme") === "dark"; };
    var themeIcon = function () { themeBtn.textContent = dark() ? "☀" : "☾"; };
    themeIcon();
    themeBtn.addEventListener("click", function () {
      if (window.KhalenUI) window.KhalenUI.setTheme(dark() ? "light" : "dark");
      else document.documentElement.setAttribute("data-theme", dark() ? "light" : "dark");
      themeIcon();
    });
    $("menu").addEventListener("click", function () { side(!document.body.classList.contains("side-open")); });
    $("side-close").addEventListener("click", function () { side(false); });
    $("scrim").addEventListener("click", function () { side(false); });
    document.addEventListener("keydown", function (e) { if (e.key === "Escape") side(false); });
    window.addEventListener("storage", function (e) { if (e.key === LS_LIST || e.key === LS_SID) renderList(); });
    document.querySelectorAll("[data-lang]").forEach(function (b) {
      b.addEventListener("click", function () {
        lang = b.getAttribute("data-lang"); localStorage.setItem(LS_LANG, lang); applyLang(); render(history);
      });
    });
    send("");   // restore the active chat (or start a new one)
  });
})();
