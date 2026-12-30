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

export function CalendarCard({ write, onYes, onNo }) {
  const [title, yes] = CALENDAR[write.op] || ['Unknown calendar request', null]
  const rows = Object.entries(write.args || {}).filter(([, v]) => v !== null && v !== '')
  return (
    <div className="card" role="group" aria-label={title}>
      <h3>{title}</h3>
      {rows.map(([k, v]) => (
        <div key={k} className="wrap"><span className="sm">{FIELDS[k] || k}:</span> {typeof v === 'object' ? JSON.stringify(v) : String(v)}</div>
      ))}
      <div className="row">
        {yes && <button type="button" className="btn" onClick={onYes}>{yes}</button>}
        <button type="button" onClick={onNo}>Dismiss</button>
      </div>
    </div>
  )
}
