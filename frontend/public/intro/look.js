(function (d) {
  var look = null; try { look = localStorage.getItem('eidetic-look'); } catch (e) {}
  if (look !== 'light' && look !== 'dark') look = d.dataset.theme || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
  d.dataset.look = look; d.className = 'js';
  var c = navigator.connection;
  if (matchMedia('(prefers-reduced-motion: reduce)').matches || (c && c.saveData)) d.className = 'js still';
})(document.documentElement);
/* Back button: the browser may bring this page back as it was. Follow the look chosen since. */
addEventListener('pageshow', function (e) {
  if (!e.persisted) return;
  var s = null; try { s = localStorage.getItem('eidetic-look'); } catch (x) {}
  var b = s && s !== document.documentElement.getAttribute('data-look') && document.querySelector('.look [data-set="' + s + '"]');
  if (b) b.click();
});
