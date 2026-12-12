// /pilot-agent: chat with the offline APPK assistant. No inline code (strict CSP), no innerHTML for data.
(function () {
  "use strict";
  var LS_SID = "pilot.sid", LS_KEY = "pilot.key", LS_LANG = "pilot.lang";
  var T = {
    ru: { tag: "6 кодексов РК (Әділет) · без ИИ", title: "Законодательный SOS",
      lead: "Расскажите, что случилось, — подскажу шаги и покажу точные нормы АППК, ГК, КоАП, Трудового кодекса, Кодекса о браке и семье и УК прямо из базы Әділет. Без ИИ и внешних сервисов. Не юридическая консультация.",
      privacy: "Личные данные скрываются до сохранения. История хранится бессрочно в зашифрованном виде; ключ есть только в этом браузере — без него запись не прочитать никому, включая сервер. Очистите данные браузера — история станет недоступна.",
      label: "Сообщение", ph: "Например: продавец нагрубил при возврате товара", send: "Отправить", clear: "Очистить историю",
      sending: "Обрабатываю…", cleared: "История удалена.", confirm: "Удалить всю историю этого диалога с сервера? Отменить нельзя.",
      mismatch: "Ключ в этом браузере не подходит к сохранённой сессии. Начать новую?", err: "Ошибка: ", pii: "скрыто личных данных: ",
      copy: "Копировать", copied: "Скопировано", draft: "Черновик документа", art: "ст.", open: "Текст на adilet.zan.kz",
      highlight: "Открыть и подсветить в Әділет ↗", article: "Вся статья",
      think: ["Разбираю детали ситуации…", "Проверяю нормы по 6 кодексам РК (Әділет)…", "Собираю план действий…"] },
    kz: { tag: "ҚР 6 кодексі (Әділет) · ЖИ-сыз", title: "Заң SOS",
      lead: "Не болғанын айтыңыз — қадамдарды ұсынып, Әділет базасынан ӘРПК, АК, ӘҚБтК, Еңбек кодексі, Неке және отбасы кодексі мен ҚК нақты нормаларын көрсетемін. ЖИ-сыз және сыртқы сервистерсіз. Заң кеңесі емес.",
      privacy: "Жеке деректер сақталар алдында жасырылады. Тарих шифрланған түрде мерзімсіз сақталады; кілт тек осы браузерде — онсыз жазбаны ешкім, сервер де оқи алмайды. Браузер деректерін тазаласаңыз, тарих қолжетімсіз болады.",
      label: "Хабарлама", ph: "Мысалы: сатушы тауарды қайтарғанда дөрекілік көрсетті", send: "Жіберу", clear: "Тарихты тазалау",
      sending: "Өңделуде…", cleared: "Тарих жойылды.", confirm: "Осы диалогтың бүкіл тарихын серверден жою керек пе? Қайтару мүмкін емес.",
      mismatch: "Осы браузердегі кілт сақталған сессияға сәйкес келмейді. Жаңасын бастау керек пе?", err: "Қате: ", pii: "жасырылған жеке деректер: ",
      copy: "Көшіру", copied: "Көшірілді", draft: "Құжат жобасы", art: "бап", open: "adilet.zan.kz мәтіні",
      highlight: "Әділетте ашып, белгілеу ↗", article: "Бүкіл бап",
      think: ["Жағдайдың егжей-тегжейін талдаймын…", "ҚР 6 кодексі бойынша нормаларды тексеремін (Әділет)…", "Әрекет жоспарын құрастырамын…"] }
  };
  var lang = localStorage.getItem(LS_LANG) === "kz" ? "kz" : "ru";
  var busy = false;
  var $ = function (id) { return document.getElementById(id); };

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
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function safeLink(href, text) {
    var a = el("a", null, text);
    if (/^https:\/\/adilet\.zan\.kz\//.test(href)) { a.href = href; a.target = "_blank"; a.rel = "noopener noreferrer"; }
    return a;
  }
  function applyLang() {
    document.documentElement.lang = lang === "kz" ? "kk" : "ru";
    document.querySelectorAll("[data-i]").forEach(function (n) { n.textContent = T[lang][n.getAttribute("data-i")]; });
    $("msg").placeholder = T[lang].ph;
    document.querySelectorAll("[data-lang]").forEach(function (b) {
      b.setAttribute("aria-pressed", String(b.getAttribute("data-lang") === lang));
    });
  }

  function renderCard(c) {
    var t = T[lang];
    if (c.type === "norm" && c.quote) {          // a sniper citation from codes_rk.db
      var q = el("figure", "card cite");
      q.appendChild(el("figcaption", "cite-ref", c.ref + " — " + c.title));
      var bq = el("blockquote", "cite-text"), i = c.highlight ? c.quote.indexOf(c.highlight) : -1;
      if (i >= 0) {
        bq.appendChild(document.createTextNode(c.quote.slice(0, i)));
        bq.appendChild(el("mark", null, c.highlight));
        bq.appendChild(document.createTextNode(c.quote.slice(i + c.highlight.length)));
      } else { bq.textContent = c.quote; }
      q.appendChild(bq);
      if (c.edition) q.appendChild(el("p", "arts", c.edition));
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
          li.appendChild(el("small", null, "score " + it.score + (it.match ? " · " + it.match : "")));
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

  function render(history, animate) {
    var log = $("log"); log.textContent = "";
    var n = (history || []).length;
    (history || []).forEach(function (m, i) {
      var b = el("div", "msg " + (m.r === "u" ? "u" : "a"));
      if (animate && i === n - 1 && m.r === "a") b.classList.add("reveal");
      var body = el("div", m.r === "u" && m.t.length > 400 ? "long" : null, m.t); b.appendChild(body);
      if (m.pii) b.appendChild(el("span", "meta", T[lang].pii + m.pii));
      if (m.c && m.c.length) {
        var cs = el("div", "cards");
        m.c.forEach(function (c, k) {
          var card = renderCard(c);
          if (animate && i === n - 1) card.classList.add("reveal", "d" + Math.min(k + 1, 4));   // cards follow the text one by one
          cs.appendChild(card);
        });
        b.appendChild(cs);
      }
      if (m.d) b.appendChild(renderDraft(m.d));
      log.appendChild(b);
    });
    var last = history && history.length ? history[history.length - 1] : null;
    renderOptions(last && last.r === "a" ? last.o : []);
    var lastMsg = log.lastElementChild; if (lastMsg) lastMsg.scrollIntoView({ block: "start", behavior: animate ? "smooth" : "auto" });
  }
  function renderOptions(opts) {
    var box = $("opts"); box.textContent = "";
    (opts || []).forEach(function (o) {
      var b = el("button", "btn small", o); b.type = "button";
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

  // «Thinking»: the user's bubble at once, then 1.4–2.2 s (by the length of the request) of changing statuses while the
  // request runs in parallel; the answer and its cards then fade in. The server answer is never delayed beyond that.
  function thinking(text) {
    var log = $("log");
    log.appendChild(el("div", "msg u", text));
    var b = el("div", "msg a thinking"); b.setAttribute("role", "status"); b.setAttribute("aria-live", "polite");
    var dots = el("span", "dots"); dots.setAttribute("aria-hidden", "true");
    for (var i = 0; i < 3; i++) dots.appendChild(el("i"));
    var line = el("span", "think-line", T[lang].think[0]);
    b.appendChild(dots); b.appendChild(line); log.appendChild(b);
    b.scrollIntoView({ block: "end", behavior: "smooth" });
    renderOptions([]);
    var total = Math.round(1400 + Math.min(800, text.length * 9)), timers = [];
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
    busy = true;
    var th = text ? thinking(text) : null;
    if (!th) status(T[lang].sending);
    var req = post("/api/pilot/step", { sid: localStorage.getItem(LS_SID), key: key(), message: text || "", lang: lang });
    Promise.all([req, th ? th.done : null]).then(function (r) { return r[0]; }).then(function (j) {
      busy = false; status("");
      if (th) th.stop();
      if (j._status === 409) {
        if (confirm(T[lang].mismatch)) { localStorage.removeItem(LS_SID); send(""); }
        return;
      }
      if (j._status !== 200) { status(T[lang].err + (j.detail || j._status)); return; }
      localStorage.setItem(LS_SID, j.sid);
      if (j.key) localStorage.setItem(LS_KEY, j.key);
      if (text) $("msg").value = "";
      render(j.history, !!th);
    }).catch(function (e) { busy = false; if (th) th.stop(); status(T[lang].err + e); });
  }

  document.addEventListener("DOMContentLoaded", function () {
    applyLang();
    $("form").addEventListener("submit", function (e) {
      e.preventDefault();
      var v = $("msg").value.trim(); if (v) send(v);
    });
    $("msg").addEventListener("keydown", function (e) {
      if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); $("form").requestSubmit(); }
    });
    $("clear").addEventListener("click", function () {
      var sid = localStorage.getItem(LS_SID);
      if (!confirm(T[lang].confirm)) return;
      var done = function () {
        localStorage.removeItem(LS_SID); localStorage.removeItem(LS_KEY);
        $("log").textContent = ""; renderOptions([]); status(T[lang].cleared); send("");
      };
      if (sid) post("/api/pilot/clear", { sid: sid }).then(done, done); else done();
    });
    document.querySelectorAll("[data-lang]").forEach(function (b) {
      b.addEventListener("click", function () {
        lang = b.getAttribute("data-lang"); localStorage.setItem(LS_LANG, lang); applyLang();
      });
    });
    send("");   // restore the dialogue (or start a new one)
  });
})();
