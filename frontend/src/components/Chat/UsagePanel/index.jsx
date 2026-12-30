import { useState } from 'react'
import s, { LINE, FG5, FG3 } from '../../../lib/chatStyles.js'
import { usePanelProps } from '../PanelPropsContext.js'
import ActionNote from '../ActionNote'

export default function UsagePanel() {
  const p = usePanelProps()
  const { usageOpen, setUsageOpen, usageData, usageLoading, loadUsage, usageNote, setUsageNote, usageByChat, setUsageByChat, loadUsageByChat } = p.usage
  const { token } = p
  const [exporting, setExporting] = useState(false)

  async function exportAll() {
    setExporting(true)
    try {
      const r = await fetch('/api/export/full', { headers: { Authorization: `Bearer ${token}` } })
      if (!r.ok) { setUsageNote({ ok: false, text: `Export failed (${r.status})` }); return }
      const blob = await r.blob()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url; a.download = 'export.zip'; a.click()
      URL.revokeObjectURL(url)
      setUsageNote({ ok: true, text: 'Export downloaded' })
    } catch { setUsageNote({ ok: false, text: 'Export failed' }) } finally { setExporting(false) }
  }

  return (
    <div style={s.usagePanel}>
      <div style={s.usageHdr}>
        <span style={s.usageTitle}>$ Token Usage</span>
        <div style={{ display:'flex', gap:'0.4rem', alignItems:'center' }}>
          <button onClick={() => { loadUsage(); if (usageByChat) loadUsageByChat() }} style={s.refreshBtn} disabled={usageLoading}>{usageLoading ? '…' : 'Refresh'}</button>
        </div>
      </div>
      <div style={s.usageBody}>
        <ActionNote note={usageNote} />
        {!usageData && !usageLoading && <div style={s.emptyMem}>No data</div>}
        {usageData && (
          <>
            {[
              ['Messages',    usageData.message_count?.toLocaleString()],
              ['Prompt tok',  usageData.prompt_tokens?.toLocaleString()],
              ['Output tok',  usageData.completion_tokens?.toLocaleString()],
              ['Total tok',   usageData.total_tokens?.toLocaleString()],
              ['Est. cost',   `$${(usageData.cost_usd || 0).toFixed(4)}`],
            ].map(([k, v]) => (
              <div key={k} style={s.usageStat}>
                <span style={s.usageKey}>{k}</span>
                <span style={s.usageVal}>{v}</span>
              </div>
            ))}
          </>
        )}
        <button onClick={() => usageByChat ? setUsageByChat(null) : loadUsageByChat()} disabled={usageLoading} style={{ ...s.actionBtn, marginTop:'0.75rem' }}>
          {usageByChat ? 'Hide usage by chat' : 'Show usage by chat'}
        </button>
        {usageByChat && usageByChat.length === 0 && <div style={s.emptyMem}>No chats yet</div>}
        {usageByChat && usageByChat.map(c => (
          <div key={c.conversation_id} style={s.usageStat}>
            <span style={{ ...s.usageKey, flex:1, minWidth:0, overflow:'hidden', textOverflow:'ellipsis', whiteSpace:'nowrap', marginRight:'0.5rem' }} title={c.title}>{c.title || 'Untitled'}</span>
            <span style={s.usageVal}>{c.total_tokens.toLocaleString()} tok · ${c.cost_usd.toFixed(4)}</span>
          </div>
        ))}
        <div style={{ marginTop:'1.25rem', borderTop:`1px solid ${LINE}`, paddingTop:'1rem' }}>
          <button onClick={exportAll} disabled={exporting} style={{ ...s.actionBtn, width:'100%', justifyContent:'center', padding:'0.45rem' }}>
            {exporting ? 'Exporting…' : 'Download everything'}
          </button>
          <div style={{ fontSize:'14px', color:FG5, marginTop:'0.4rem', textAlign:'center' }}>
            ZIP: conversations · files · memory · graph
          </div>
        </div>
      </div>
    </div>
  )
}
