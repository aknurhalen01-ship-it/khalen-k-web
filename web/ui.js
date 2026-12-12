/* Khalen K — the interface look and the theme, set on <html> BEFORE the first paint (loaded synchronously in <head>:
   no flash of the wrong colours, and no inline script, so the strict CSP stays as it is).
     data-ui    = "modern" (the warm look, default) | "classic" (the engineering look of STARYI_DIZAINE)
     data-theme = "light" | "dark" — each look remembers its own; default: modern -> light, classic -> dark
   Kept ONLY in this browser (localStorage: khalen_ui_mode, khalen_theme_modern, khalen_theme_classic); nothing is sent
   to the server, nothing is stored in the database. Private mode without storage: the defaults. */
(function () {
  'use strict';
  var BAR = { 'modern-light': '#faf9f6', 'modern-dark': '#1b1a17', 'classic-light': '#f5f6fa', 'classic-dark': '#0b0d12' };

  function read(key) {
    try { return localStorage.getItem(key); } catch (e) { return null; }
  }
  function write(key, value) {
    try { localStorage.setItem(key, value); } catch (e) { /* private mode: the choice lasts until the page closes */ }
  }
  function themeOf(ui) {
    var theme = read('khalen_theme_' + ui);
    return theme === 'light' || theme === 'dark' ? theme : (ui === 'classic' ? 'dark' : 'light');
  }
  function apply(ui, theme) {
    var root = document.documentElement;
    ui = ui === 'classic' ? 'classic' : 'modern';
    theme = theme === 'light' || theme === 'dark' ? theme : themeOf(ui);
    root.setAttribute('data-ui', ui);
    root.setAttribute('data-theme', theme);
    var bar = document.querySelector('meta[name="theme-color"]');
    if (bar) bar.setAttribute('content', BAR[ui + '-' + theme]);
  }

  apply(read('khalen_ui_mode'));
  /* the side menu on a wide screen: full (256 px) or a strip of icons — remembered, also before the first paint */
  document.documentElement.setAttribute('data-nav', read('khalen_nav_collapsed') === '1' ? 'rail' : 'full');

  /* used by app.js (the switches in the header, the profile and the menu) */
  window.KhalenUI = {
    get: function () {
      var root = document.documentElement;
      return { ui: root.getAttribute('data-ui'), theme: root.getAttribute('data-theme') };
    },
    setMode: function (ui) {
      ui = ui === 'classic' ? 'classic' : 'modern';
      write('khalen_ui_mode', ui);
      apply(ui);
    },
    setNav: function (rail) {
      write('khalen_nav_collapsed', rail ? '1' : '0');
      document.documentElement.setAttribute('data-nav', rail ? 'rail' : 'full');
    },
    setTheme: function (theme) {
      var ui = document.documentElement.getAttribute('data-ui');
      write('khalen_theme_' + ui, theme);
      apply(ui, theme);
    },
  };
}());
