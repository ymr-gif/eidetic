import { RED, GRN, TERM } from '../../../lib/chatStyles.js'

export default function ActionNote({ note, style }) {
  if (!note) return null
  return (
    <div role="status" style={{ color: note.ok ? GRN : RED, fontFamily: TERM, fontSize: '14px', margin: '0.4rem 0', wordBreak: 'break-word', ...style }}>
      {note.text}
    </div>
  )
}
