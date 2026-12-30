import { useState, useRef } from 'react'

// Busy flag + result line for a button. `fn` returns { ok, error } (see lib/api.js);
// `done` is the success text, or a function that builds it from the result.
export default function useAction() {
  const [busy, setBusy] = useState('')
  const [note, setNote] = useState(null)
  const running = useRef(false)

  async function run(key, fn, done) {
    if (running.current) return { ok: false, error: 'Still working' }
    running.current = true
    setBusy(key); setNote(null)
    try {
      const res = await fn()
      const text = res.ok ? (typeof done === 'function' ? done(res) : done) : res.error
      setNote(text ? { ok: res.ok, text } : null)
      return res
    } catch (e) {
      setNote({ ok: false, text: e?.message || 'Something went wrong' })
      return { ok: false, error: String(e) }
    } finally { running.current = false; setBusy('') }
  }

  return { busy, note, setNote, run }
}
