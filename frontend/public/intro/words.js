      (function (d) {
        var v = null; try { v = localStorage.getItem('eidetic-intro-words'); } catch (e) {}
        if (!v) return;
        d.getElementById('say').value = v; d.getElementById('title').textContent = 'You told it one thing.';
        d.getElementById('kept').textContent = 'That was on an earlier visit. It was kept in this browser and nowhere else.';
      })(document);
