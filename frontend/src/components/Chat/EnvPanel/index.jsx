import { useEffect, useState } from 'react'
import s from '../../../lib/chatStyles.js'
import { apiCall } from '../../../lib/api.js'
import useAction from '../../../hooks/useAction.js'
import { usePanelProps } from '../PanelPropsContext.js'
import ActionNote from '../ActionNote'

// Server settings (.env). The backend masks secrets, so an edit always starts
// from an empty box: saving the masked text back would overwrite the real value.
export default function EnvPanel() {
  const { token } = usePanelProps()
  const [env, setEnv] = useState(null)
  const [filter, setFilter] = useState('')
  const [edit, setEdit] = useState(null) // { key, value }
  const { busy, note, setNote, run } = useAction()

  async function load() {
    const res = await apiCall(token, 'GET', '/api/admin/env')
    if (res.ok) setEnv(res.data || {})
    else setNote({ ok: false, text: res.error })
  }
  useEffect(() => { load() }, [])

  async function save() {
    if (!window.confirm(`Change ${edit.key} on the server? It takes effect at once.`)) return
    const res = await run('save', () => apiCall(token, 'PUT', `/api/admin/env/${encodeURIComponent(edit.key)}`, { value: edit.value }), `${edit.key} saved`)
    if (res.ok) { setEdit(null); load() }
  }
  async function reload() {
    if (!window.confirm('Reload the server settings from the .env file?')) return
    const res = await run('reload', () => apiCall(token, 'POST', '/api/admin/env/reload'), 'Settings reloaded')
    if (res.ok) load()
  }

  const keys = Object.keys(env || {}).filter(k => k.toLowerCase().includes(filter.trim().toLowerCase()))
  return (
    <div style={s.toolLogPanel}>
      <div style={s.toolLogHdr}>
        <span style={s.toolLogTitle}>Server settings</span>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.4rem' }}>
          <button onClick={reload} disabled={!!busy} style={s.actionBtn}>Reload file</button>
          <button onClick={load} style={s.refreshBtn}>Refresh</button>
        </div>
      </div>
      <div style={s.urlRow}>
        <input value={filter} onChange={e => setFilter(e.target.value)} placeholder="Find a setting" style={s.urlInput} />
      </div>
      <div style={s.toolLogBody}>
        <ActionNote note={note} />
        {env === null && !note && <p style={s.emptyMem}>Loading…</p>}
        {env && keys.length === 0 && <p style={s.emptyMem}>No settings found.</p>}
        {keys.map(k => (
          <div key={k} style={{ ...s.toolLogRow, marginBottom: '6px' }}>
            <div style={{ display: 'flex', gap: '0.4rem', alignItems: 'center' }}>
              <div style={{ flex: 1, minWidth: 0, wordBreak: 'break-all' }}>
                <div style={s.usageKey}>{k}</div>
                <div style={s.usageVal}>{String(env[k] ?? '') || '(empty)'}</div>
              </div>
              <button onClick={() => { setNote(null); setEdit(edit?.key === k ? null : { key: k, value: '' }) }} style={s.actionBtn}>Edit</button>
            </div>
            {edit?.key === k && (
              <div style={{ marginTop: '0.4rem' }}>
                <input value={edit.value} onChange={e => setEdit({ ...edit, value: e.target.value })} placeholder="New value" autoComplete="off"
                  style={{ ...s.sideSearchInput, width: '100%', padding: '0.4rem 0.6rem', fontSize:'14px', boxSizing: 'border-box' }} />
                <div style={s.editBtns}>
                  <button onClick={save} disabled={!!busy} style={s.saveBtn}>{busy === 'save' ? 'Saving…' : 'Save'}</button>
                  <button onClick={() => setEdit(null)} style={s.cancelBtn}>Cancel</button>
                </div>
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  )
}
