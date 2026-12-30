(function () {
  var root = document.documentElement;
  var KEY = 'eidetic-look';
  var buttons = [].slice.call(document.querySelectorAll('.look button'));
  var still = window.matchMedia ? matchMedia('(prefers-reduced-motion: reduce)') : { matches: false };
  var system = window.matchMedia ? matchMedia('(prefers-color-scheme: dark)') : null;
  var FONTS = {
    light: ['500 60px "Schibsted Grotesk"', '400 17px "Schibsted Grotesk"', '600 17px "Schibsted Grotesk"', '400 13px "IBM Plex Mono"'],
    dark: ['700 60px "Bricolage Grotesque"', '600 22px "Bricolage Grotesque"', '400 17px "IBM Plex Sans"', '500 17px "IBM Plex Sans"', '600 17px "IBM Plex Sans"', '400 13px "IBM Plex Mono"']
  };
  function now() { return root.getAttribute('data-look'); }
  function saved() { try { return localStorage.getItem(KEY); } catch (e) { return null; } }
  function fonts(look) {
    if (!document.fonts || !document.fonts.load) return Promise.resolve();
    return Promise.all(FONTS[look].map(function (f) { return document.fonts.load(f); })).catch(function () {});
  }
  function paint(look) {
    root.setAttribute('data-look', look);
    buttons.forEach(function (b) { b.setAttribute('aria-pressed', String(b.dataset.set === look)); });
    var m = document.querySelector('meta[name="theme-color"]');
    if (m) m.content = look === 'dark' ? '#0C1017' : '#F5F7F6';
  }
  /* The two modes have different heights. Keep the visitor at the same spot of the same section. */
  function paintInPlace(look) {
    var line = innerHeight * 0.35, parts = document.querySelectorAll('[data-part]'), at = null, share = 0;
    if (scrollY > 40) {
      for (var i = 0; i < parts.length; i++) {
        var r = parts[i].getBoundingClientRect();
        if (r.top <= line) { at = parts[i]; share = Math.min(1, (line - r.top) / r.height); }
      }
    }
    paint(look);
    if (at) {
      var n = at.getBoundingClientRect();
      scrollTo({ top: scrollY + n.top + n.height * share - line, behavior: 'instant' });
    }
  }
  var want = now();
  function change(look, from) {
    if (look === want) return;
    want = look;
    if (from) {
      var b = from.getBoundingClientRect();
      root.style.setProperty('--x', (b.left + b.width / 2) + 'px');
      root.style.setProperty('--y', (b.top + b.height / 2) + 'px');
    }
    var ready = Promise.race([fonts(look), new Promise(function (r) { setTimeout(r, 300); })]);
    ready.then(function () {
      if (want !== look || now() === look) return; /* pressed again meanwhile */
      if (document.startViewTransition && !still.matches && !document.hidden) document.startViewTransition(function () { paintInPlace(look); });
      else paintInPlace(look);
    });
  }
  paint(now());
  buttons.forEach(function (b) {
    b.addEventListener('click', function () {
      try { localStorage.setItem(KEY, b.dataset.set); } catch (e) {}
      change(b.dataset.set, b);
    });
  });
  /* Until the visitor picks one, follow their device, also when it changes at sunset. */
  if (system && system.addEventListener) system.addEventListener('change', function (e) {
    if (!saved()) change(e.matches ? 'dark' : 'light');
  });
  /* Fetch the other mode's fonts once the page is idle, so the switch doesn't flicker. */
  addEventListener('load', function () {
    if (navigator.connection && navigator.connection.saveData) return;
    (window.requestIdleCallback || function (f) { setTimeout(f, 1200); })(function () { fonts(now() === 'dark' ? 'light' : 'dark'); });
  });

  var top = document.querySelector('.top');
  function edge() { top.classList.toggle('moved', scrollY > 8); }
  addEventListener('scroll', edge, { passive: true }); edge();

  var card = document.querySelector('.sug'), said = card.querySelector('.said');
  card.addEventListener('click', function (e) {
    var b = e.target.closest('[data-do]');
    if (!b) return;
    var s = b.dataset.do;
    card.dataset.state = s;
    said.textContent = s === 'yes' ? 'Kept, and there for the next chat.' : s === 'no' ? 'Suggestion dismissed.' : '';
    card.querySelector(s === 'ask' ? '[data-do="yes"]' : '[data-do="ask"]').focus({ preventScroll: true });
  });
})();
