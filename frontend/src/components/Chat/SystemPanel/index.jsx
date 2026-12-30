import { useEffect, useState } from 'react'
import s from '../../../lib/chatStyles.js'
import { apiCall } from '../../../lib/api.js'
import { usePanelProps } from '../PanelPropsContext.js'
import ActionNote from '../ActionNote'

const SOURCES = [
  ['Requests', '/api/metrics/overview'],
  ['Speed', '/api/metrics/latency'],
  ['Models used', '/api/metrics/models'],
  ['Health', '/api/health'],
  ['Machine', '/api/hardware'],
]

// { cpu: { cores: 4 } } -> [['cpu cores', 4]]
function flatten(obj, prefix = '') {
  return Object.entries(obj || {}).flatMap(([k, v]) => {
    const name = `${prefix}${k.replace(/_/g, ' ')}`
    return v && typeof v === 'object' && !Array.isArray(v) ? flatten(v, `${name} `) : [[name, Array.isArray(v) ? JSON.stringify(v) : String(v ?? 'none')]]
  })
}

export default function SystemPanel() {
  const { token } = usePanelProps()
  const [data, setData] = useState({})
  const [loading, setLoading] = useState(false)

  async function load() {
    setLoading(true)
    const all = await Promise.all(SOURCES.map(([, path]) => apiCall(token, 'GET', path)))
    setData(Object.fromEntries(SOURCES.map(([name], i) => [name, all[i]])))
    setLoading(false)
  }
  useEffect(() => { load() }, [])

  return (
    <div style={s.toolLogPanel}>
      <div style={s.toolLogHdr}>
        <span style={s.toolLogTitle}>System</span>
        <button onClick={load} disabled={loading} style={s.refreshBtn}>{loading ? '…' : 'Refresh'}</button>
      </div>
      <div style={s.toolLogBody}>
        {SOURCES.map(([name]) => {
          const res = data[name]
          const rows = res?.data ? flatten(res.data) : []
          return (
            <div key={name} style={{ marginBottom: '1rem' }}>
              <div style={s.editLabel}>{name}</div>
              {res && !res.ok && <ActionNote note={{ ok: false, text: res.error }} />}
              {res?.ok && rows.length === 0 && <div style={s.usageKey}>Nothing yet</div>}
              {rows.map(([k, v]) => (
                <div key={k} style={s.usageStat}>
                  <span style={s.usageKey}>{k}</span>
                  <span style={{ ...s.usageVal, wordBreak: 'break-word', textAlign: 'right' }}>{v}</span>
                </div>
              ))}
            </div>
          )
        })}
      </div>
    </div>
  )
}
