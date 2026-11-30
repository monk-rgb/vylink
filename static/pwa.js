/* Vycard — installable-app glue: service worker, install prompt, offline notice.
   Loaded after app.js; harmless in browsers without PWA support. */
(function () {
  'use strict';

  /* ---------- service worker ------------------------------------------------ */
  if ('serviceWorker' in navigator) {
    window.addEventListener('load', function () {
      navigator.serviceWorker.register('/sw.js', { scope: '/' }).catch(function () {
        /* Registration fails on http:// without localhost — the app still works. */
      });
    });
  }

  /* ---------- offline / online notice -------------------------------------- */
  var note = document.getElementById('offlineNote');
  function syncConnection() {
    if (!note) return;
    note.classList.toggle('is-visible', !navigator.onLine);
  }
  window.addEventListener('online', syncConnection);
  window.addEventListener('offline', syncConnection);
  syncConnection();

  /* ---------- install prompt ------------------------------------------------ */
  var deferredPrompt = null;
  var banner = document.getElementById('installBanner');
  var hint = document.getElementById('installHint');
  var state = document.getElementById('installState');
  var buttons = ['installButton', 'installButtonPage']
    .map(function (id) { return document.getElementById(id); })
    .filter(Boolean);

  var isStandalone = window.matchMedia('(display-mode: standalone)').matches ||
    window.navigator.standalone === true;
  var isiOS = /iphone|ipad|ipod/i.test(navigator.userAgent);
  var dismissed = false;
  try { dismissed = localStorage.getItem('vycard-install-dismissed') === '1'; } catch (err) { dismissed = false; }

  function setState(text) {
    if (state) state.textContent = text;
  }

  if (isStandalone) {
    setState('Vycard is installed on this device. Open it from your home screen or app list.');
    buttons.forEach(function (button) { button.classList.add('is-hidden'); });
  } else if (isiOS) {
    setState('On iPhone or iPad: tap Share, then “Add to Home Screen”.');
  }

  window.addEventListener('beforeinstallprompt', function (event) {
    event.preventDefault();
    deferredPrompt = event;
    buttons.forEach(function (button) { button.classList.remove('is-hidden'); });
    if (banner && !dismissed && !isStandalone) {
      banner.hidden = false;
      requestAnimationFrame(function () { banner.classList.add('is-visible'); });
    }
  });

  function install() {
    if (!deferredPrompt) {
      if (hint) hint.textContent = isiOS
        ? 'Tap Share, then “Add to Home Screen”.'
        : 'Use your browser menu and choose “Install app” (or “Add to Home screen”).';
      if (banner) banner.hidden = false;
      return;
    }
    deferredPrompt.prompt();
    deferredPrompt.userChoice.then(function (choice) {
      if (choice && choice.outcome === 'accepted') {
        setState('Installing Vycard…');
        if (banner) { banner.classList.remove('is-visible'); banner.hidden = true; }
      }
      deferredPrompt = null;
    });
  }

  buttons.forEach(function (button) { button.addEventListener('click', install); });

  window.addEventListener('appinstalled', function () {
    setState('Vycard is installed. Look for it on your home screen.');
    if (banner) { banner.classList.remove('is-visible'); banner.hidden = true; }
    buttons.forEach(function (button) { button.classList.add('is-hidden'); });
  });

  var dismiss = document.getElementById('installDismiss');
  if (dismiss) {
    dismiss.addEventListener('click', function () {
      if (banner) { banner.classList.remove('is-visible'); banner.hidden = true; }
      try { localStorage.setItem('vycard-install-dismissed', '1'); } catch (err) { /* private mode */ }
    });
  }
})();
