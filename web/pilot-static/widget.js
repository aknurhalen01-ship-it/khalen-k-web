// Floating chat widget «Online · Когнитивный ИИ без выдумок» for the main page. Talks to /api/pilot/step with the same
// localStorage session as /pilot-agent (pilot.sid / pilot.key). No inline code (strict CSP), no innerHTML for data.
(function () {
  "use strict";
  var LS_SID = "pilot.sid", LS_KEY = "pilot.key", LS_OPEN = "pilot.widget.open", LS_LIST = "pilot.sessions";
  var T = {
    ru: { pill: "Когнитивный ИИ без выдумок", online: "Online", full: "Во весь экран ↗", close: "Свернуть", ph: "Опишите ситуацию…",
          send: "Отправить", think: "Обдумываю…", err: "Не удалось отправить. Попробуйте ещё раз.", open: "Әділет ↗", src: "Источник ↗",
          mismatch: "Сессия открыта в другом браузере. Начать новую?", hello: "Здравствуйте! Расскажите, что случилось.",
          bTitle: "Поговорить с когнитивным ИИ от Khalen — ИИ без выдумок", bOpen: "Открыть чат", name: "Khalen AI · Когнитивный ИИ",
          newchat: "+ Новый чат", draft: "Черновик документа", copy: "Копировать", copied: "Скопировано", bSub: "Правовой и аналитический ассистент · 6 кодексов РК · Конфиденциально" },
    kz: { pill: "Ойдан шығармайтын когнитивті ЖИ", online: "Online", full: "Толық экран ↗", close: "Жию", ph: "Жағдайды сипаттаңыз…",
          send: "Жіберу", think: "Ойланып жатырмын…", err: "Жіберілмеді. Қайталап көріңіз.", open: "Әділет ↗", src: "Дереккөз ↗",
          mismatch: "Сессия басқа браузерде ашық. Жаңасын бастау керек пе?", hello: "Сәлеметсіз бе! Не болғанын айтыңыз.",
          bTitle: "Khalen әзірлеген когнитивті ЖИ-мен сөйлесу — ойдан шығармайтын ЖИ", bOpen: "Чатты ашу", name: "Khalen AI · Когнитивті ЖИ",
          newchat: "+ Жаңа чат", draft: "Құжат жобасы", copy: "Көшіру", copied: "Көшірілді", bSub: "Құқықтық және талдамалық көмекші · ҚР 6 кодексі · Құпия" },
    en: { pill: "Talk to the AI", online: "Online", full: "Full screen ↗", close: "Minimize", ph: "Describe your situation…",
          send: "Send", think: "Thinking…", err: "Could not send. Please try again.", open: "Adilet ↗", src: "Source ↗",
          mismatch: "The session is open in another browser. Start a new one?", hello: "Hello! Tell me what happened.",
          bTitle: "Talk to Khalen's cognitive AI — no made-up answers", bOpen: "Open chat", name: "Khalen AI · Cognitive AI",
          newchat: "+ New chat", draft: "Document draft", copy: "Copy", copied: "Copied", bSub: "Legal and analytical assistant · 6 codes of Kazakhstan · Confidential" }
  };
  var busy = false, root, pill, panel, log, opts, input, loaded = false;

  function uiLang() {
    var l = (document.documentElement.getAttribute("lang") || "ru").toLowerCase();
    return l.indexOf("kk") === 0 || l.indexOf("kz") === 0 ? "kz" : (l.indexOf("en") === 0 ? "en" : "ru");
  }
  function apiLang() { return uiLang() === "kz" ? "kz" : "ru"; }     // the engine speaks RU / KZ
  function t(k) { return T[uiLang()][k]; }
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function b64u(bytes) {
    var s = ""; for (var i = 0; i < bytes.length; i++) s += String.fromCharCode(bytes[i]);
    return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }
  function key() {
    var k = localStorage.getItem(LS_KEY);
    if (!k || !/^[A-Za-z0-9_-]{43}$/.test(k)) {
      var b = new Uint8Array(32); crypto.getRandomValues(b); k = b64u(b);
      localStorage.setItem(LS_KEY, k); localStorage.removeItem(LS_SID);
    }
    return k;
  }
  function safeLink(url, text) {
    var a = el("a", null, text);
    if (/^https:\/\/adilet\.zan\.kz\//.test(url || "")) { a.href = url; a.target = "_blank"; a.rel = "noopener noreferrer"; }
    return a;
  }

  function extLink(url, text) {          // an open web source: any https page, no referrer, never a script URL
    var a = el("a", null, text);
    if (/^https:\/\/[^\s"<>]+$/.test(url || "")) { a.href = url; a.target = "_blank"; a.rel = "noopener noreferrer nofollow ugc"; a.referrerPolicy = "no-referrer"; }
    return a;
  }

  function newKey() { var b = new Uint8Array(32); crypto.getRandomValues(b); return b64u(b); }
  function remember(sid, k, h) {        // the same chat list as /pilot-agent (a chat is listed once it has a user message)
    var l; try { l = JSON.parse(localStorage.getItem(LS_LIST) || "[]"); } catch (e) { l = []; }
    if (!Array.isArray(l)) l = [];
    var title = "", cur = null;
    (h || []).some(function (m) { if (m.r === "u" && m.t) { title = m.t.replace(/\s+/g, " ").trim(); return true; } return false; });
    if (title.length > 38) title = title.slice(0, 38).trim() + "…";
    l.forEach(function (x) { if (x && x.sid === sid) cur = x; });
    if (!cur && !title) return;
    if (!cur) { cur = { id: sid, sid: sid, session_key: k, title: title }; l.unshift(cur); }
    cur.session_key = k; cur.title = cur.title || title; cur.updated_at = Date.now();
    l.sort(function (a, b) { return ((b && b.updated_at) || 0) - ((a && a.updated_at) || 0); });
    localStorage.setItem(LS_LIST, JSON.stringify(l.slice(0, 50)));
  }
  function newChat() {
    if (busy) return;
    localStorage.setItem(LS_KEY, newKey()); localStorage.removeItem(LS_SID);
    input.value = ""; send("");
    input.focus();
  }

  function card(c) {
    var box = el("div", "kw-card");
    if (c.type === "norm" && c.quote) {
      box.appendChild(el("div", "kw-ref", (c.ref || "") + (c.title ? " — " + c.title : "")));
      var q = el("div", "kw-quote"), i = c.highlight ? c.quote.indexOf(c.highlight) : -1;
      if (i >= 0) {
        q.appendChild(document.createTextNode(c.quote.slice(0, i)));
        q.appendChild(el("mark", null, c.highlight));
        q.appendChild(document.createTextNode(c.quote.slice(i + c.highlight.length)));
      } else { q.textContent = c.quote; }
      box.appendChild(q);
      if (c.url) { var a = safeLink(c.url, t("open")); a.className = "kw-go"; box.appendChild(a); }
    } else if (c.type === "source") {     // an open web source of a web / essay answer
      box.appendChild(el("div", "kw-ref", "[" + c.n + "] " + (c.title || "")));
      if (c.site) box.appendChild(el("div", "kw-site", c.site));
      if (c.url) { var s = extLink(c.url, t("src")); s.className = "kw-go kw-src"; box.appendChild(s); }
    } else {
      box.appendChild(el("div", "kw-ref", c.ref || c.title || c.label || ""));
      if (c.url) { var b = safeLink(c.url, t("open")); b.className = "kw-go"; box.appendChild(b); }
    }
    return box;
  }

  function draft(dr) {                   // the generated document: title, «Копировать», the text
    var box = el("div", "kw-draft"), top = el("div", "kw-draft-top");
    top.appendChild(el("strong", null, t("draft")));
    var btn = el("button", "kw-copy", t("copy")); btn.type = "button";
    btn.addEventListener("click", function () {
      navigator.clipboard.writeText(dr.text).then(function () { btn.textContent = t("copied"); });
    });
    top.appendChild(btn); box.appendChild(top); box.appendChild(el("pre", null, dr.text));
    return box;
  }

  function render(history) {
    log.textContent = "";
    var h = history || [], first = -1;
    h.some(function (m, i) { if (m.r === "u") { first = i; return true; } return false; });
    if (first < 0) log.appendChild(el("div", "kw-msg a", t("hello")));   // the engine's service greeting is not shown
    h.forEach(function (m, i) {
      if (first < 0 || i < first) return;
      var b = el("div", "kw-msg " + (m.r === "u" ? "u" : "a"));
      if (m.r !== "u") b.appendChild(el("span", "kw-ava", "K"));
      var body = el("div", "kw-body");                 // text, a column of norm cards, the draft — next to the avatar
      body.appendChild(el("div", "kw-txt", m.t));
      if (m.c && m.c.length) {
        var cs = el("div", "kw-cards");
        m.c.forEach(function (c) { cs.appendChild(card(c)); });
        body.appendChild(cs);
      }
      if (m.d && m.d.text) body.appendChild(draft(m.d));
      b.appendChild(body);
      log.appendChild(b);
    });
    var last = h.length ? h[h.length - 1] : null;
    renderOptions(last && last.r === "a" ? last.o : []);
    log.scrollTop = log.scrollHeight;
  }
  function renderOptions(list) {
    opts.textContent = "";
    (list || []).slice(0, 5).forEach(function (o) {
      var b = el("button", "kw-opt", o); b.type = "button";
      b.addEventListener("click", function () { send(o); });
      opts.appendChild(b);
    });
  }

  function post(body) {
    return fetch("/api/pilot/step", { method: "POST", headers: { "Content-Type": "application/json" },
      credentials: "same-origin", body: JSON.stringify(body) }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (j) { j._status = r.status; return j; });
    });
  }

  function send(text) {
    if (busy) return;
    busy = true;
    var th = null;
    if (text) {
      log.appendChild(el("div", "kw-msg u", text));
      th = el("div", "kw-msg a kw-think"); th.setAttribute("role", "status");
      var d = el("span", "kw-dots"); for (var i = 0; i < 3; i++) d.appendChild(el("i"));
      th.appendChild(d); th.appendChild(el("span", null, t("think")));
      log.appendChild(th); log.scrollTop = log.scrollHeight; renderOptions([]);
    }
    var wait = new Promise(function (res) { setTimeout(res, text ? 1500 : 0); });
    var k = key();
    var req = post({ sid: localStorage.getItem(LS_SID), key: k, message: text || "", lang: apiLang() });
    Promise.all([req, wait]).then(function (r) { return r[0]; }).then(function (j) {
      busy = false;
      if (th && th.parentNode) th.parentNode.removeChild(th);
      if (j._status === 409) {
        if (window.confirm(t("mismatch"))) { localStorage.removeItem(LS_SID); send(""); }
        return;
      }
      if (j._status !== 200) { log.appendChild(el("div", "kw-msg a kw-err", t("err"))); return; }
      localStorage.setItem(LS_SID, j.sid);
      if (j.key) { localStorage.setItem(LS_KEY, j.key); k = j.key; }
      if (text) { input.value = ""; grow(); }
      remember(j.sid, k, j.history);
      loaded = true;
      render(j.history);
    }).catch(function () {
      busy = false;
      if (th && th.parentNode) th.parentNode.removeChild(th);
      log.appendChild(el("div", "kw-msg a kw-err", t("err")));
    });
  }

  function grow() { input.style.height = "auto"; input.style.height = Math.min(input.scrollHeight, 120) + "px"; }
  function dot() { var s = el("span", "kw-dot"); s.setAttribute("aria-hidden", "true"); return s; }

  function applyLang() {
    pill.querySelector(".kw-pill-text").textContent = t("pill");
    pill.setAttribute("aria-label", t("online") + " · " + t("pill"));
    var tt = panel.querySelector(".kw-title"); tt.textContent = "Khalen AI"; tt.title = t("name");
    panel.querySelector(".kw-new").textContent = t("newchat");
    var fl = panel.querySelector(".kw-full"); fl.textContent = "↗"; fl.title = t("full"); fl.setAttribute("aria-label", t("full"));
    var x = panel.querySelector(".kw-x"); x.setAttribute("aria-label", t("close")); x.title = t("close");
    input.placeholder = t("ph");
    panel.querySelector(".kw-send").setAttribute("aria-label", t("send"));
    Array.prototype.forEach.call(document.querySelectorAll("[data-kw]"), function (n) {   // the page banner
      var v = t(n.getAttribute("data-kw")); if (v) n.textContent = v;
    });
  }

  function setOpen(open) {
    root.classList.toggle("kw-open", open);
    panel.hidden = !open;
    pill.setAttribute("aria-expanded", open ? "true" : "false");
    try { localStorage.setItem(LS_OPEN, open ? "1" : "0"); } catch (e) { /* private mode */ }
    if (open) {
      if (!loaded) send("");             // fetch the shared history once
      setTimeout(function () { grow(); input.focus(); }, 50);
    }
  }

  function build() {
    root = el("div", "kw-root");
    pill = el("button", "kw-pill"); pill.type = "button"; pill.setAttribute("aria-controls", "kw-panel");
    pill.appendChild(dot()); pill.appendChild(el("span", "kw-online", "Online"));
    pill.appendChild(el("span", "kw-sep", "·")); pill.appendChild(el("span", "kw-pill-text"));
    pill.addEventListener("click", function () { setOpen(!root.classList.contains("kw-open")); });

    panel = el("section", "kw-panel"); panel.id = "kw-panel"; panel.hidden = true; panel.setAttribute("role", "dialog");
    var head = el("header", "kw-head");
    head.appendChild(dot()); head.appendChild(el("span", "kw-online", "Online")); head.appendChild(el("span", "kw-title"));
    var nb = el("button", "kw-new"); nb.type = "button"; nb.addEventListener("click", newChat); head.appendChild(nb);
    var full = el("a", "kw-full"); full.href = "/pilot-agent"; head.appendChild(full);
    var x = el("button", "kw-x", "✕"); x.type = "button"; x.addEventListener("click", function () { setOpen(false); pill.focus(); });
    head.appendChild(x);
    log = el("div", "kw-log"); log.setAttribute("aria-live", "polite");
    opts = el("div", "kw-opts");
    var form = el("form", "kw-form");
    input = el("textarea", "kw-in"); input.rows = 1; input.maxLength = 4000;
    var sb = el("button", "kw-send", "↑"); sb.type = "submit";
    form.appendChild(input); form.appendChild(sb);
    form.addEventListener("submit", function (e) { e.preventDefault(); var v = input.value.trim(); if (v) send(v); });
    input.addEventListener("input", grow);
    input.addEventListener("keydown", function (e) {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); form.requestSubmit ? form.requestSubmit() : sb.click(); }
    });
    document.addEventListener("keydown", function (e) { if (e.key === "Escape" && root.classList.contains("kw-open")) setOpen(false); });
    panel.appendChild(head); panel.appendChild(log); panel.appendChild(opts); panel.appendChild(form);
    root.appendChild(panel); root.appendChild(pill);
    document.body.appendChild(root);
    applyLang();
    new MutationObserver(applyLang)
      .observe(document.documentElement, { attributes: true, attributeFilter: ["lang"] });
    var wasOpen = false; try { wasOpen = localStorage.getItem(LS_OPEN) === "1"; } catch (e) { /* ignore */ }
    if (wasOpen) setOpen(true);
    document.addEventListener("click", function (e) {         // «Открыть чат» on the page banner
      var b = e.target.closest && e.target.closest("[data-kw-open]");
      if (b) { e.preventDefault(); setOpen(true); }
    });
  }
  if (location.pathname.indexOf("/pilot-agent") === 0) return;   // the full chat is already on screen there
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", build); else build();
})();
