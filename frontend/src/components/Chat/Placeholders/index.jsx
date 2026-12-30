import { useState } from 'react'
import { SHOW_DETAILS_SWITCH, SHOW_SUGGESTED_QUESTIONS } from '../../../lib/placeholders.js'

// Not designed yet.
// Will show or hide the technical details under each answer. Not connected yet.
function DetailsSwitch() {
  const [on, setOn] = useState(false)
  return <label><input type="checkbox" checked={on} onChange={e => setOn(e.target.checked)} /> Details</label>
}

// Not designed yet.
// Questions a new chat could offer. Pressing one fills the message box.
function SuggestedQuestions({ onPick }) {
  return <button type="button" onClick={() => onPick('Suggested question')}>Suggested question</button>
}

export default function Placeholders({ emptyChat, onPick }) {
  return (
    <>
      {SHOW_DETAILS_SWITCH && <DetailsSwitch />}
      {SHOW_SUGGESTED_QUESTIONS && emptyChat && <SuggestedQuestions onPick={onPick} />}
    </>
  )
}
