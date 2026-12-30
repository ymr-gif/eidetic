import { useEffect, useState } from 'react'
import { usePanelProps } from '../PanelPropsContext.js'
import Dialog from '../../ui/Dialog.jsx'
import Tree from './Tree.jsx'

export default function GraphDialog({ onClose }) {
  const { insights: ins, mem } = usePanelProps()
  const [type, setType] = useState('')
  const [limit, setLimit] = useState(50)
  const [selected, setSelected] = useState(null)

  function load() {
    setSelected(null)
    const n = Math.max(5, Math.min(200, Number(limit) || 50))
    setLimit(n)
    ins.loadGraphStats()
    ins.loadGraphSample(n, type.trim())
  }
  useEffect(load, [])

  async function remove(name) { if (await mem.deleteEntity(name)) load() }
  async function prune() { if (await mem.pruneGraph()) load() }

  const sample = ins.graphSample
  const triples = sample?.triples || []
  const ready = !ins.graphSampleLoading && sample?.available
  const related = selected ? triples.filter(t => t.source === selected || t.target === selected) : []
  const note = mem.memNote || ins.graphNote

  return (
    <Dialog title="How your memory connects" size="wide graphd" onClose={onClose}>
      <div className="pb">
        <form className="row gform" onSubmit={e => { e.preventDefault(); load() }}>
          <label className="f"><span>Type</span><input type="text" value={type} placeholder="All types, or one such as PERSON" onChange={e => setType(e.target.value)} /></label>
          <label className="f"><span>Most items (5 to 200)</span><input type="number" min="5" max="200" value={limit} onChange={e => setLimit(e.target.value)} /></label>
          <button type="submit" className="line" disabled={ins.graphSampleLoading}>Refresh</button>
          <button type="button" className="text" disabled={!!mem.memBusy} onClick={prune}>Prune old items</button>
        </form>
        {ins.graphStats?.available && <p className="sm">{ins.graphStats.entities} things, {ins.graphStats.relations} links. Choose one to see what it connects to.</p>}
        {note && <p className="sm" role="status">{note.text}</p>}
        {ins.graphSampleLoading && <p className="sm">Loading…</p>}
        {!ins.graphSampleLoading && sample && !sample.available && <p>Graph memory is not available right now.</p>}
        {ready && triples.length === 0 && <p>Nothing connected yet.</p>}
        {ready && triples.length > 0 && <Tree triples={triples} selected={selected} onSelect={setSelected} />}
        {selected && (
          <div className="gside" role="status">
            <h3 className="wrap">{selected}</h3>
            {related.map((t, i) => <p key={i} className="wrap">{t.source} <span className="q">{t.relation.replace(/_/g, ' ').toLowerCase()}</span> {t.target}</p>)}
            <button type="button" className="line" disabled={!!mem.memBusy} onClick={() => remove(selected)}>Delete {selected}</button>
          </div>
        )}
      </div>
    </Dialog>
  )
}
