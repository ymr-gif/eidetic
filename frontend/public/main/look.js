/* Runs before the first paint, so the page never flashes in the wrong mode. */
(function () {
  var root = document.documentElement, look = null;
  try { look = localStorage.getItem('eidetic-look'); } catch (e) {}
  if (look !== 'light' && look !== 'dark') {
    var t = root.getAttribute('data-theme');
    look = (t === 'light' || t === 'dark') ? t
      : (window.matchMedia && matchMedia('(prefers-color-scheme: dark)').matches) ? 'dark' : 'light';
  }
  root.setAttribute('data-look', look);
  root.classList.add('js');
  var m = document.querySelector('meta[name="theme-color"]');
  if (m) m.content = look === 'dark' ? '#0C1017' : '#F5F7F6';
})();
/* Back button: the browser may bring this page back as it was. Follow the look chosen since. */
addEventListener('pageshow', function (e) {
  if (!e.persisted) return;
  var s = null; try { s = localStorage.getItem('eidetic-look'); } catch (x) {}
  var b = s && s !== document.documentElement.getAttribute('data-look') && document.querySelector('.look [data-set="' + s + '"]');
  if (b) b.click();
});
