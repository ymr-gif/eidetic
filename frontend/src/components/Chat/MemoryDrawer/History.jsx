import { useEffect } from 'react'
import { usePanelProps } from '../PanelPropsContext.js'
import { computeDiff, fmtDate } from '../../../lib/chatUtils.js'
import Dialog from '../../ui/Dialog.jsx'

const text = v => (v?.content || '') + '\n' + (v?.project_summary || '')

export default function History({ onClose }) {
  const { mem } = usePanelProps()
  useEffect(() => { mem.setMemTab('history'); return () => mem.setMemTab('view') }, [])

  return (
    <Dialog title="What changed" size="mid" onClose={onClose}>
      <div className="pb">
        {mem.histLoading && <p className="sm">Loading…</p>}
        {!mem.histLoading && mem.memHistory.length === 0 && <p className="sm">No history yet.</p>}
        {!mem.histLoading && mem.memHistory.map((v, i) => {
          const changes = computeDiff(text(v), text(i ? mem.memHistory[i - 1] : mem.memData)).filter(d => d.type !== 'same')
          return (
            <div key={v.version} className="li block">
              <b>Version {v.version}</b> <span className="sm">{fmtDate(v.created_at)}</span>
              {changes.map((d, j) => d.type === 'added'
                ? <div key={j} className="wrap">Added: <span className="hl">{d.line}</span></div>
                : <div key={j} className="q wrap">Removed: <s>{d.line}</s></div>)}
              {changes.length === 0 && <div className="sm">No change after this version.</div>}
            </div>
          )
        })}
      </div>
    </Dialog>
  )
}
