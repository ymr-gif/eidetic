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
