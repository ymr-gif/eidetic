import { useEffect, useRef, useState } from 'react'
import { usePanelProps } from '../PanelPropsContext.js'
import { fmtDate } from '../../../lib/chatUtils.js'
import Icon from '../../ui/Icon.jsx'
import { useLayer } from '../../ui/layers.js'
import Facts from './Facts.jsx'
import Goals from './Goals.jsx'
import Insights from './Insights.jsx'
import Menu from './Menu.jsx'
import History from './History.jsx'
import AsText from './AsText.jsx'

export default function MemoryDrawer({ tab, setTab, onClose, onGraph }) {
  const { mem, goals, insights } = usePanelProps()
  const [anchor, setAnchor] = useState(null)
  const [dialog, setDialog] = useState(null)
  const ref = useRef(null)
  useLayer(onClose)

  useEffect(() => {
    const before = document.activeElement
    ref.current.focus({ preventScroll: true })
    mem.setMemOpen(true)
    mem.loadConflicts()
    return () => {
      mem.setMemOpen(false); goals.setGoalsOpen(false); insights.setInsightsOpen(false)
      if (before?.isConnected) before.focus?.({ preventScroll: true })
    }
  }, [])

  useEffect(() => {
    goals.setGoalsOpen(tab === 'goals')
    insights.setInsightsOpen(tab === 'insights')
  }, [tab])

  const news = insights.unreadCount

  return (
    <aside className="mem" id="mem" ref={ref} tabIndex={-1} aria-label="Memory">
      <div className="ph">
        <button type="button" className="ib mem-back" aria-label="Back to the chat" title="Back to the chat" onClick={onClose}><Icon name="back" /></button>
        <div className="grow">
          <h2>Memory</h2>
          <div className="sm">{mem.memPending ? 'Updating…' : mem.memData?.updated_at ? `Updated ${fmtDate(mem.memData.updated_at)}` : 'Nothing yet'}</div>
        </div>
        <button type="button" className="ib" aria-label="Memory actions" title="Memory actions" aria-haspopup="menu"
          onClick={e => { const el = e.currentTarget; setAnchor(a => a ? null : el) }}><Icon name="more" /></button>
        <button type="button" className="ib mem-x" aria-label="Close Memory" title="Close Memory" onClick={onClose}><Icon name="x" /></button>
      </div>
      <div className="tabs" role="group" aria-label="Memory sections">
        {[['facts', 'Facts'], ['goals', 'Goals'], ['insights', news ? `Insights (${news} new)` : 'Insights']].map(([id, label]) => (
          <button key={id} type="button" className="text" aria-pressed={tab === id} onClick={() => setTab(id)}>{label}</button>
        ))}
      </div>
      <div className="pb">
        {tab === 'facts' && <Facts onGraph={onGraph} />}
        {tab === 'goals' && <Goals />}
        {tab === 'insights' && <Insights />}
      </div>
      {mem.memNote && <div className="note" role="status">{mem.memNote.text}</div>}
      {anchor && <Menu anchor={anchor} onClose={() => setAnchor(null)} onOpen={d => { setAnchor(null); setDialog(d) }} />}
      {dialog === 'history' && <History onClose={() => setDialog(null)} />}
      {dialog === 'text' && <AsText onClose={() => setDialog(null)} />}
    </aside>
  )
}
