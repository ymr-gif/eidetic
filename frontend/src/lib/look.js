const KEY = 'eidetic-look'   // the intro and main pages use the same key
const dark = window.matchMedia('(prefers-color-scheme: dark)')
const listeners = new Set()

export function savedLook() {
  try { const v = localStorage.getItem(KEY); return v === 'light' || v === 'dark' ? v : '' } catch { return '' }
}

function paint() {
  document.documentElement.dataset.look = savedLook() || (dark.matches ? 'dark' : 'light')
  listeners.forEach(f => f(savedLook()))
}

export function setLook(v) {
  try { v ? localStorage.setItem(KEY, v) : localStorage.removeItem(KEY) } catch { /* private window */ }
  paint()
}

export function onLook(f) { listeners.add(f); return () => listeners.delete(f) }

export function startLook() {
  paint()
  dark.addEventListener('change', paint)
  window.addEventListener('pageshow', paint)
  window.addEventListener('storage', e => { if (e.key === KEY) paint() })
  // focus rings show for keyboard use only, as in the draft
  window.addEventListener('keydown', e => { if (e.key === 'Tab') document.body.classList.add('kb') })
  window.addEventListener('pointerdown', () => document.body.classList.remove('kb'))
}
