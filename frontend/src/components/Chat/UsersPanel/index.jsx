import { useEffect, useState } from 'react'
import s, { FG1, FG4 } from '../../../lib/chatStyles.js'
import { apiCall } from '../../../lib/api.js'
import useAction from '../../../hooks/useAction.js'
import { usePanelProps } from '../PanelPropsContext.js'
import ActionNote from '../ActionNote'
import UserMemoryAdmin from './UserMemoryAdmin.jsx'

function UserDetail({ user, token, onChanged }) {
  const [breakdown, setBreakdown] = useState(null)
  const [cap, setCap] = useState(user.cost_limit_usd ?? '')
  const [days, setDays] = useState(user.cost_window_days ?? 30)
  const { busy, note, run } = useAction()

  async function saveCap() {
    const res = await run('cap', () => apiCall(token, 'PATCH', `/api/admin/users/${user.id}/cost-limit`, { cost_limit_usd: Number(cap), cost_window_days: Number(days) || 30 }), 'Spending limit saved')
    if (res.ok) onChanged()
  }
  async function removeCap() {
    if (!window.confirm(`Remove the spending limit for ${user.username}?`)) return
    const res = await run('cap', () => apiCall(token, 'PATCH', `/api/admin/users/${user.id}/cost-limit`, { cost_limit_usd: null, cost_window_days: Number(days) || 30 }), 'Spending limit removed')
    if (res.ok) { setCap(''); onChanged() }
  }
  async function loadUsage() {
    if (breakdown) { setBreakdown(null); return }
    const res = await run('usage', () => apiCall(token, 'GET', `/api/admin/users/${user.id}/usage`))
    if (res.ok) setBreakdown(res.data.breakdown || [])
  }

  return (
    <div style={{ marginTop: '0.5rem' }}>
      <div style={s.editLabel}>Spending limit in dollars, per number of days</div>
      <div style={{ display: 'flex', gap: '0.3rem', flexWrap: 'wrap', alignItems: 'center' }}>
        <input type="number" min="0" step="0.5" value={cap} onChange={e => setCap(e.target.value)} placeholder="none" aria-label="Limit in dollars" style={s.numInput} />
        <input type="number" min="1" value={days} onChange={e => setDays(e.target.value)} aria-label="Days" style={s.numInput} />
        <button onClick={saveCap} disabled={!!busy || cap === ''} style={s.actionBtn}>Save limit</button>
        <button onClick={removeCap} disabled={!!busy || user.cost_limit_usd == null} style={s.delBtn}>Remove limit</button>
      </div>
      <button onClick={loadUsage} disabled={!!busy} style={{ ...s.actionBtn, marginTop: '0.5rem' }}>{breakdown ? 'Hide usage by chat' : 'Show usage by chat'}</button>
      <ActionNote note={note} />
      {breakdown?.length === 0 && <p style={s.emptyMem}>No chats.</p>}
      {/* Numbers only: chat titles are the user's own words. */}
      {breakdown?.map((b, i) => (
        <div key={b.conversation_id} style={s.usageStat}>
          <span style={s.usageKey}>Chat {i + 1}</span>
          <span style={s.usageVal}>{b.message_count} msg · {b.total_tokens.toLocaleString()} tok · ${b.cost_usd.toFixed(4)}</span>
        </div>
      ))}
      <UserMemoryAdmin user={user} token={token} />
    </div>
  )
}

export default function UsersPanel() {
  const { token } = usePanelProps()
  const [rows, setRows] = useState(null)
  const [openId, setOpenId] = useState(null)
  const [filter, setFilter] = useState('')
  const { busy, note, setNote, run } = useAction()

  async function load() {
    const res = await apiCall(token, 'GET', '/api/admin/users')
    if (res.ok) setRows(res.data || [])
    else setNote({ ok: false, text: res.error })
  }
  useEffect(() => { load() }, [])

  async function toggle(u) {
    if (u.is_active && !window.confirm(`Turn off the account ${u.username}? They cannot sign in until it is turned on again.`)) return
    const res = await run('toggle', () => apiCall(token, 'PATCH', `/api/admin/users/${u.id}/active`), r => `${r.data.username} is now ${r.data.is_active ? 'on' : 'off'}`)
    if (res.ok) load()
  }

  const shown = (rows || []).filter(u => u.username.toLowerCase().includes(filter.trim().toLowerCase()))
  return (
    <div style={s.toolLogPanel}>
      <div style={s.toolLogHdr}>
        <span style={s.toolLogTitle}>Users</span>
        <button onClick={load} style={s.refreshBtn}>Refresh</button>
      </div>
      <div style={s.toolLogBody}>
        <input value={filter} onChange={e => setFilter(e.target.value)} placeholder="Find a user"
          style={{ ...s.sideSearchInput, width: '100%', padding: '0.4rem 0.6rem', fontSize:'14px', boxSizing: 'border-box', marginBottom: '0.5rem' }} />
        <ActionNote note={note} />
        {rows === null && !note && <p style={s.emptyMem}>Loading…</p>}
        {rows && shown.length === 0 && <p style={s.emptyMem}>No users found.</p>}
        {shown.map(u => (
          <div key={u.id} style={{ ...s.toolLogRow, marginBottom: '8px' }}>
            <div style={{ color: FG1, fontSize: '15px', fontWeight: 700, wordBreak: 'break-all' }}>{u.username} <span style={{ color: FG4, fontWeight: 400 }}>#{u.id} · {u.role} · {u.is_active ? 'on' : 'off'}</span></div>
            <div style={{ color: FG4, fontSize:'14px' }}>
              {u.message_count} msg · {(u.total_tokens || 0).toLocaleString()} tok · ${(u.cost_usd || 0).toFixed(4)}
              {u.cost_limit_usd != null ? ` · limit $${u.cost_limit_usd} per ${u.cost_window_days} days` : ' · no limit'}
            </div>
            <div style={{ display: 'flex', gap: '0.3rem', marginTop: '0.4rem' }}>
              <button onClick={() => toggle(u)} disabled={!!busy} style={s.actionBtn}>{u.is_active ? 'Turn off' : 'Turn on'}</button>
              <button onClick={() => setOpenId(openId === u.id ? null : u.id)} style={s.actionBtn}>{openId === u.id ? 'Close' : 'Manage'}</button>
            </div>
            {openId === u.id && <UserDetail user={u} token={token} onChanged={load} />}
          </div>
        ))}
      </div>
    </div>
  )
}
