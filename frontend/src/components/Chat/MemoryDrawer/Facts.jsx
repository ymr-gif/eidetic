import { useState } from 'react'
import { usePanelProps } from '../PanelPropsContext.js'
import { groups } from './factLines.js'

export default function Facts({ onGraph }) {
  const { mem } = usePanelProps()
  const [edit, setEdit] = useState(null)
  const about = groups(mem.memData?.content)
  const project = groups(mem.memData?.project_summary).map(g => ({ ...g, name: g.name || 'Project notes' }))
  const all = [...about.map(g => ({ ...g, field: 'content' })), ...project.map(g => ({ ...g, field: 'project_summary' }))]

  async function save(e) {
    e.preventDefault()
    const text = edit.text.trim()
    if (await mem.changeLine(edit.field, edit.line, text || null)) setEdit(null)
  }

  function forget(field, line) {
    if (window.confirm(`Forget this?\n\n${line}`)) mem.changeLine(field, line, null)
  }

  return (
    <>
      {mem.conflicts.map(c => (
        <section key={c.id} className="ask" aria-label="Conflict">
          <h3>Which is right?</h3>
          <p className="sm">{c.conflict_type}</p>
          <button type="button" className="opt wrap" onClick={() => mem.resolveConflict(c.id, 'keep_a')}>{c.fact_a}</button>
          <button type="button" className="opt wrap" onClick={() => mem.resolveConflict(c.id, 'keep_b')}>{c.fact_b}</button>
          <div className="row">
            <button type="button" className="text" onClick={() => mem.resolveConflict(c.id, 'keep_both')}>Keep both</button>
            <button type="button" className="text" onClick={() => mem.resolveConflict(c.id, 'merge')}>Merge</button>
            <button type="button" className="text" onClick={() => mem.resolveConflict(c.id, 'discard_both')}>Remove both</button>
          </div>
        </section>
      ))}
      {mem.memLoading && !mem.memData && <p className="sm">Loading…</p>}
      {!mem.memLoading && all.length === 0 && <p>Nothing remembered yet. Tell Eidetic something about you and it shows up here.</p>}
      <p><button type="button" className="line" onClick={onGraph}>See how these connect</button></p>
      {all.map((g, gi) => (
        <section key={`${g.field}-${gi}`}>
          {g.name && <h3 className="sec">{g.name}</h3>}
          {g.lines.map((line, i) => edit && edit.field === g.field && edit.line === line ? (
            <form key={i} className="fact" onSubmit={save}>
              <label className="f"><span>Change this fact</span>
                <textarea autoFocus rows={2} value={edit.text} onChange={e => setEdit({ ...edit, text: e.target.value })} />
              </label>
              <div className="row">
                <button type="submit" className="btn" disabled={mem.memBusy === 'line'}>Save</button>
                <button type="button" className="text" onClick={() => setEdit(null)}>Cancel</button>
              </div>
            </form>
          ) : (
            <div key={i} className="fact">
              <p>{line.trim()}</p>
              <div className="row">
                <button type="button" className="text" onClick={() => setEdit({ field: g.field, line, text: line.trim() })}>Change</button>
                <button type="button" className="text" disabled={!!mem.memBusy} onClick={() => forget(g.field, line)}>Forget</button>
              </div>
            </div>
          ))}
        </section>
      ))}
    </>
  )
}
