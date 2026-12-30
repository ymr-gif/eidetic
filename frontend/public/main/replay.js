/* The replay. The words are read from the page itself, so they can't drift from what it shows. */
(function () {
  var rec = document.querySelector('.rec'), go = rec.querySelector('.rp-go');
  var view = rec.querySelector('.rp-view'), at = view.querySelector('.rp-at');
  var q = view.querySelector('.q'), a = view.querySelector('.a'), s = view.querySelector('.s');
  var field = rec.querySelector('.f'), foot = rec.querySelector('.rp-foot'), line = rec.querySelector('.rp-line');
  var tabs = rec.querySelectorAll('.side span');
  var still = window.matchMedia ? matchMedia('(prefers-reduced-motion: reduce)') : { matches: false };
  var hint = field.textContent;

  function words(sel) {
    var n = document.querySelector(sel).cloneNode(true), who = n.querySelector('.who');
    if (who) who.remove();
    return n.innerHTML;
  }
  function plain(html) { var n = document.createElement('div'); n.innerHTML = html; return n.textContent; }

  var kite = { tab: 0, q: q.innerHTML, a: a.innerHTML, s: s.innerHTML };
  var chats = [
    { tab: 2, q: words('.c1 .msg') },
    { tab: 1, q: words('.c2 .turn:not(.ai) .msg'), a: words('.c2 .turn.ai .msg') },
    kite
  ];

  function open(chat) {
    at.textContent = tabs[chat.tab].textContent;
    for (var i = 0; i < tabs.length; i++) tabs[i].classList.toggle('on', i === chat.tab);
    q.innerHTML = chat.q; a.innerHTML = chat.a || ''; s.innerHTML = chat.s || '';
    q.classList.add('rp-off'); a.classList.add('rp-off'); s.classList.add('rp-off');
  }
  function typed(text) {
    field.textContent = text === null ? hint : text;
    field.classList.toggle('rp-typing', text !== null);
  }
  function show(el) { return function () { el.classList.remove('rp-off'); }; }

  /* [time in ms, what happens], about 17 seconds in all */
  var steps = [], end = 0;
  function then(wait, fn) { end += wait; steps.push([end, fn]); }
  chats.forEach(function (chat, n) {
    var text = plain(chat.q), per = n === 0 ? 40 : 45;
    then(n === 0 ? 0 : n === 1 ? 1900 : 2100, function () { open(chat); typed(''); });
    then(500, function () {});
    Array.prototype.forEach.call(text, function (c, i) {
      then(per, function () { typed(text.slice(0, i + 1)); });
    });
    then(350, function () { typed(null); show(q)(); });
    if (chat.a) then(800, function () { a.innerHTML = chat.a; show(a)(); });
    if (chat.s) then(800, show(s));
  });
  then(900, finish);

  var again = document.createElement('button');
  again.type = 'button'; again.className = 'rp-again'; again.textContent = 'Play again';

  var running = false, next = 0, clock = 0, last = null, frame = 0;
  function tick(now) {
    if (last !== null) clock += Math.min(now - last, 100); /* a hidden tab waits, it doesn't skip */
    last = now;
    while (running && next < steps.length && steps[next][0] <= clock) steps[next++][1]();
    if (running) frame = requestAnimationFrame(tick);
  }
  function play() {
    if (running || still.matches) return;
    running = true; next = 0; clock = 0; last = null;
    var held = rec.contains(document.activeElement);
    if (!foot.firstChild) { foot.appendChild(line); foot.appendChild(again); }
    rec.setAttribute('data-state', 'playing');
    if (held) rec.focus({ preventScroll: true }); /* the button that had focus is now hidden */
    frame = requestAnimationFrame(tick);
  }
  function finish() {
    running = false;
    cancelAnimationFrame(frame);
    if (q.innerHTML !== kite.q) open(kite); /* cut short: jump to the last chat */
    typed(null);
    q.classList.remove('rp-off'); a.classList.remove('rp-off'); s.classList.remove('rp-off');
    rec.setAttribute('data-state', 'done');
    if (document.activeElement === rec) again.focus({ preventScroll: true });
  }
  go.addEventListener('click', play);
  again.addEventListener('click', play);

  /* Reduced motion switched on part way: go straight to the finished chat. */
  function calm() {
    if (!still.matches || rec.getAttribute('data-state') === 'idle') return;
    finish(); again.hidden = true;
  }
  if (still.addEventListener) still.addEventListener('change', function () { again.hidden = false; calm(); });
})();
