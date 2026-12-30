import { useState } from 'react'
import s from '../../../lib/chatStyles.js'
import { apiCall } from '../../../lib/api.js'
import useAction from '../../../hooks/useAction.js'
import ActionNote from '../ActionNote'

// Memory reset and restore for one user. The backend also asks for a typed
// phrase ("RESET 12", "RESTORE 12"), so the admin types it here.
export default function UserMemoryAdmin({ user, token }) {
  const [level, setLevel] = useState('soft')
  const [report, setReport] = useState(null)
  const [versions, setVersions] = useState(null)
  const { busy, note, setNote, run } = useAction()

  async function preview() {
    const res = await run('dry', () => apiCall(token, 'POST', '/api/admin/memory/reset', { user_id: user.id, level, dry_run: true }), 'This is what a reset touches. Nothing changed yet.')
    if (res.ok) setReport(res.data.report)
  }
  async function reset() {
    const phrase = `RESET ${user.id}`
    const typed = window.prompt(`This resets the memory of ${user.username} (${level}). Type ${phrase} to go on.`)
    if (typed === null) return
    if (typed.trim() !== phrase) { setNote({ ok: false, text: `Not done: type exactly ${phrase}` }); return }
    const res = await run('reset', () => apiCall(token, 'POST', '/api/admin/memory/reset', { user_id: user.id, level, dry_run: false, confirm: phrase }), 'Memory reset')
    if (res.ok) { setReport(null); if (versions) loadVersions() }
  }
  async function loadVersions() {
    const res = await apiCall(token, 'GET', `/api/admin/memory/versions?user_id=${user.id}`)
    if (res.ok) setVersions(res.data.versions || [])
    else setNote({ ok: false, text: res.error })
  }
  async function restore(v) {
    const phrase = `RESTORE ${user.id}`
    const typed = window.prompt(`This puts back memory version ${v.version} for ${user.username}. Type ${phrase} to go on.`)
    if (typed === null) return
    if (typed.trim() !== phrase) { setNote({ ok: false, text: `Not done: type exactly ${phrase}` }); return }
    const res = await run('restore', () => apiCall(token, 'POST', '/api/admin/memory/restore', { user_id: user.id, version_id: v.id, confirm: phrase }), r => `Restored as version ${r.data.new_version}`)
    if (res.ok) loadVersions()
  }

  return (
    <div style={{ marginTop: '0.75rem' }}>
      <div style={s.editLabel}>Memory</div>
      <div style={{ display: 'flex', gap: '0.3rem', flexWrap: 'wrap' }}>
        <select value={level} onChange={e => { setLevel(e.target.value); setReport(null) }} aria-label="Reset level" style={s.modelsSelect}>
          <option value="soft">Soft reset</option>
          <option value="hard">Hard reset</option>
        </select>
        <button onClick={preview} disabled={!!busy} style={s.actionBtn}>Preview reset</button>
        <button onClick={reset} disabled={!!busy || !report} style={s.delBtn} title={report ? undefined : 'Preview first'}>Reset memory</button>
        <button onClick={() => versions ? setVersions(null) : loadVersions()} disabled={!!busy} style={s.actionBtn}>{versions ? 'Hide versions' : 'Show versions'}</button>
      </div>
      <ActionNote note={note} />
      {report && Object.entries(report).map(([k, v]) => (
        <div key={k} style={s.usageStat}><span style={s.usageKey}>{k.replace(/_/g, ' ')}</span><span style={s.usageVal}>{typeof v === 'object' ? JSON.stringify(v) : String(v)}</span></div>
      ))}
      {versions?.length === 0 && <p style={s.emptyMem}>No saved versions.</p>}
      {versions?.map(v => (
        <div key={v.id} style={s.usageStat}>
          <span style={s.usageKey}>v{v.version} · {new Date(v.created_at).toLocaleString()} · {v.content_len} characters</span>
          <button onClick={() => restore(v)} disabled={!!busy} style={s.restoreBtn}>Restore</button>
        </div>
      ))}
    </div>
  )
}
