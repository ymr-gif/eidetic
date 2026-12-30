import s, { LINE } from '../../../lib/chatStyles.js'
import { fmtDate } from '../../../lib/chatUtils.js'
import { usePanelProps } from '../PanelPropsContext.js'
import ActionNote from '../ActionNote'

export default function ToolLogPanel() {
  const p = usePanelProps()
  const { toolLogOpen, setToolLogOpen, toolLogs, toolLogsLoading, loadToolLogs, toolLogAll, setToolLogAll, toolLogNote } = p.toolLog
  const { activeConvId } = p.conv
  const showAll = toolLogAll || !activeConvId
  return (
    <div style={s.toolLogPanel}>
      <div style={s.toolLogHdr}>
        <span style={s.toolLogTitle}>What the tools did</span>
        <div style={{ display:'flex', gap:'0.4rem', alignItems:'center' }}>
          <button onClick={() => loadToolLogs(showAll ? null : activeConvId)} style={s.refreshBtn} disabled={toolLogsLoading}>
            {toolLogsLoading ? '…' : 'Refresh'}
          </button>
        </div>
      </div>
      <div style={{ padding:'0.5rem 1.25rem', borderBottom:`1px solid ${LINE}`, flexShrink:0, display:'flex', gap:'0.4rem' }}>
        <button onClick={() => setToolLogAll(false)} disabled={!activeConvId} aria-pressed={!showAll}
          style={{ ...s.wsPill, ...(!showAll ? s.wsPillActive : {}) }}>
          This conversation
        </button>
        <button onClick={() => setToolLogAll(true)} aria-pressed={showAll}
          style={{ ...s.wsPill, ...(showAll ? s.wsPillActive : {}) }}>
          All
        </button>
      </div>
      <div style={s.toolLogBody}>
        <ActionNote note={toolLogNote} />
        {toolLogsLoading && <p style={s.emptyMem}>Loading…</p>}
        {!toolLogsLoading && toolLogs.length === 0 && (
          <p style={s.emptyMem}>No tool calls yet.<br /><span style={{ fontSize:'14px' }}>Attach files and ask the AI to read or edit them.</span></p>
        )}
        {!toolLogsLoading && toolLogs.map(log => (
          <div key={log.id} style={s.toolLogRow}>
            <div style={s.toolLogMeta}>
              <span style={s.toolLogName}>{log.tool_name}</span>
              <span style={s.toolLogTime}>{fmtDate(log.created_at)}</span>
            </div>
            {log.args && Object.keys(log.args).length > 0 && (
              <div style={s.toolLogArgs}>
                {Object.entries(log.args).map(([k, v]) =>
                  `${k}: ${typeof v === 'string' ? v.slice(0, 80) : JSON.stringify(v).slice(0, 80)}`
                ).join(' · ')}
              </div>
            )}
            {log.result_preview && (
              <div style={s.toolLogResult}>{log.result_preview.slice(0, 200)}</div>
            )}
          </div>
        ))}
      </div>
    </div>
  )
}
