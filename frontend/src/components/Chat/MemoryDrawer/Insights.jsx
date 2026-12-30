import { usePanelProps } from '../PanelPropsContext.js'
import { fmtDate } from '../../../lib/chatUtils.js'

export default function Insights() {
  const { insights: ins } = usePanelProps()
  return (
    <>
      <p><button type="button" className="line" disabled={ins.insightsLoading} onClick={() => ins.loadInsights(true)}>Refresh</button></p>
      {ins.insightsNote && <p className="sm" role="status">{ins.insightsNote.text}</p>}
      {ins.insightsLoading && ins.insights.length === 0 && <p className="sm">Loading…</p>}
      {!ins.insightsLoading && ins.insights.length === 0 && <p className="sm">No insights yet. They appear after about 10 exchanges.</p>}
      {ins.insights.map(i => (
        <div key={i.id} className="fact">
          <p>{!i.is_read && <b>New: </b>}{i.content}</p>
          <div className="row">
            <span className="sm">{fmtDate(i.created_at)}</span>
            {i.is_read ? <span className="sm">read</span> : <button type="button" className="text" onClick={() => ins.markInsightRead(i.id)}>Mark read</button>}
            <button type="button" className="text" onClick={() => ins.deleteInsight(i.id)}>Delete</button>
          </div>
        </div>
      ))}
    </>
  )
}
