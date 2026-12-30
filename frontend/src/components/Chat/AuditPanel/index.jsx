import { useEffect, useState } from 'react'
import s, { FG1, FG4 } from '../../../lib/chatStyles.js'
import { apiCall } from '../../../lib/api.js'
import { usePanelProps } from '../PanelPropsContext.js'
import ActionNote from '../ActionNote'

const PAGE = 50

export default function AuditPanel() {
  const { token } = usePanelProps()
  const [rows, setRows] = useState([])
  const [action, setAction] = useState('')
  const [target, setTarget] = useState('')
  const [more, setMore] = useState(false)
  const [loading, setLoading] = useState(false)
  const [note, setNote] = useState(null)

  async function load(offset = 0) {
    setLoading(true); setNote(null)
    const qs = new URLSearchParams({ limit: String(PAGE), offset: String(offset) })
    if (action.trim()) qs.set('action', action.trim())
    if (target.trim()) qs.set('target_user_id', target.trim())
    const res = await apiCall(token, 'GET', `/api/admin/audit-log?${qs}`)
    if (res.ok) {
      setRows(prev => offset ? [...prev, ...res.data] : res.data)
      setMore(res.data.length === PAGE)
    } else setNote({ ok: false, text: res.error })
    setLoading(false)
  }
  useEffect(() => { load() }, [])

  return (
    <div style={s.toolLogPanel}>
      <div style={s.toolLogHdr}>
        <span style={s.toolLogTitle}>Audit log</span>
        <button onClick={() => load()} disabled={loading} style={s.refreshBtn}>{loading ? '…' : 'Refresh'}</button>
      </div>
      <form onSubmit={e => { e.preventDefault(); load() }} style={{ ...s.urlRow, flexWrap: 'wrap' }}>
        <input value={action} onChange={e => setAction(e.target.value)} placeholder="Action, like env.updated" style={{ ...s.urlInput, flex: '1 1 100px' }} />
        <input value={target} onChange={e => setTarget(e.target.value.replace(/\D/g, ''))} placeholder="User id" style={{ ...s.urlInput, flex: '0 0 70px', minWidth: 0 }} />
        <button type="submit" disabled={loading} style={s.ingestBtn}>Filter</button>
      </form>
      <div style={s.toolLogBody}>
        <ActionNote note={note} />
        {!loading && !note && rows.length === 0 && <p style={s.emptyMem}>Nothing logged.</p>}
        {rows.map(r => (
          <div key={r.id} style={{ ...s.toolLogRow, marginBottom: '6px' }}>
            <div style={{ color: FG1, fontSize: '14px' }}>{r.action}</div>
            <div style={{ color: FG4, fontSize:'14px' }}>
              {new Date(r.created_at).toLocaleString()} · by #{r.admin_id}{r.target_user_id != null ? ` · user #${r.target_user_id}` : ''}
            </div>
            {r.detail && <div style={{ color: FG4, fontSize:'14px', wordBreak: 'break-word' }}>{typeof r.detail === 'string' ? r.detail : JSON.stringify(r.detail)}</div>}
          </div>
        ))}
        {more && <button onClick={() => load(rows.length)} disabled={loading} style={s.actionBtn}>Load more</button>}
      </div>
    </div>
  )
}
