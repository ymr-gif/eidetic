export function Card({ title, body, yes, onYes, onNo }) {
  return (
    <div className="card" role="group" aria-label={title}>
      <h3>{title}</h3>
      <p className="wrap">{body}</p>
      <div className="row">
        <button type="button" className="btn" onClick={onYes}>{yes}</button>
        <button type="button" onClick={onNo}>Dismiss</button>
      </div>
    </div>
  )
}

const CALENDAR = {
  create: ['Add to your calendar?', 'Add'],
  update: ['Change this calendar event?', 'Change'],
  delete: ['Delete this calendar event?', 'Delete'],
}
const FIELDS = { event_id: 'Event ID', summary: 'Title', start: 'Starts', end: 'Ends', description: 'Description', location: 'Place' }
const EVENT = ['summary', 'start', 'end', 'description', 'location']
const USED = { create: EVENT, update: ['event_id', ...EVENT], delete: ['event_id'] }

// what the card shows and what Accept sends are this one object
export function calendarArgs({ op, args }) {
  const out = {}
  for (const k of USED[op] || []) {
    const v = args?.[k]
    if (v === null || v === undefined || (v === '' && op === 'create')) continue
    out[k] = typeof v === 'object' ? JSON.stringify(v) : String(v)
  }
  return out
}

export function CalendarCard({ write, onYes, onNo }) {
  const [title, yes] = CALENDAR[write.op] || ['Unknown calendar request', null]
  return (
    <div className="card" role="group" aria-label={title}>
      <h3>{title}</h3>
      {Object.entries(calendarArgs(write)).map(([k, v]) => (
        <div key={k} className="wrap">
          <span className="sm">{write.op === 'update' && k !== 'event_id' ? `New ${FIELDS[k].toLowerCase()}` : FIELDS[k]}:</span> {v === '' ? <em>(will be cleared)</em> : v}
        </div>
      ))}
      <div className="row">
        {yes && <button type="button" className="btn" onClick={onYes}>{yes}</button>}
        <button type="button" onClick={onNo}>Dismiss</button>
      </div>
    </div>
  )
}
