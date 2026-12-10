// Shows the current K-Chat version from /kchat/version.json; the static text stays if the request fails.
(function () {
  'use strict';
  var HEX64 = /^[0-9a-f]{64}$/;
  function set(id, text) {
    var el = document.getElementById(id);
    if (el && text) el.textContent = text;
  }
  fetch('/kchat/version.json', { cache: 'no-store', credentials: 'omit' })
    .then(function (r) { return r.ok ? r.json() : null; })
    .then(function (v) {
      if (!v || typeof v.versionName !== 'string') return;
      set('kc-version', v.versionName + ' (versionCode ' + v.versionCode + ')');
      if (typeof v.sha256 === 'string' && HEX64.test(v.sha256)) set('kc-sha', v.sha256);
      if (v.serviceStatus === 'stopped') set('kc-status', 'Поддержка приостановлена');
    })
    .catch(function (e) { console.info('K-Chat: version.json unavailable, the page shows its built-in version', e); });
})();
