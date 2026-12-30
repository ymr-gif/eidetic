import { useEffect, useMemo, useState } from 'react'
import Dialog from '../../ui/Dialog.jsx'
import s, { NOMINAL, FG3, FG4, AMBER, ALERT, LINE, LINE2, PANEL } from '../../../lib/chatStyles.js'
import { toModelCards, matchesModel, checkLine } from '../../../lib/modelList.js'

// Plain layout for now, design not done.
// A plain scrolling grid of every model. Press one that is online to chat with it.
const grid = { display:'grid', gridTemplateColumns:'repeat(auto-fill, minmax(min(200px, 100%), 1fr))', gap:'6px' }
const card = { textAlign:'left', padding:'0.55rem 0.7rem', border:`1px solid ${LINE}`, borderRadius:'var(--r)', background:PANEL, color:FG3, cursor:'pointer', font:'inherit', display:'block', width:'100%', minWidth:0 }
const cardOn = { border:`1px solid ${AMBER}` }
const cardOff = { cursor:'not-allowed', border:`1px dashed ${LINE2}` }
const line = { display:'block', fontSize:'14px', color:FG4, marginTop:'0.25rem' }

function ModelCard({ m, picked, onPick }) {
  const why = m.online ? '' : 'It did not answer the last check.'
  return (
    // An offline model keeps its place in the Tab order, so its reason can be read out.
    <button type="button" aria-disabled={!m.online} aria-pressed={picked} data-model={m.id}
      aria-label={[m.name, m.maker, m.online ? 'Online' : 'Offline', m.checked, m.traits, why].filter(Boolean).join(', ')}
      title={m.id} onClick={() => m.online && onPick(m.id)}
      style={{ ...card, ...(picked ? cardOn : {}), ...(m.online ? {} : cardOff) }}>
      <span style={{ ...s.modelLabelText, whiteSpace:'normal', overflowWrap:'anywhere', ...(m.online ? {} : { color:FG4 }) }}>{m.name}</span>
      {m.maker && <span style={line}>{m.maker}</span>}
      <span style={line}>
        <span style={{ color: m.online ? NOMINAL : ALERT }}>{m.online ? 'Online' : 'Offline'}</span>{m.checked && ` · ${m.checked}`}
      </span>
      {m.traits && <span style={line}>{m.traits}</span>}
      {why && <span style={line}>{why}</span>}
    </button>
  )
}

export default function ModelPicker({ open, onClose, catalog, currentId, onPick }) {
  const [text, setText] = useState('')

  useEffect(() => {
    if (!open) return
    setText('')
    catalog.refresh()
  }, [open])

  const cards = useMemo(() => toModelCards(catalog.allModels, catalog.labelFor, currentId === 'auto' ? '' : currentId), [catalog.allModels, currentId])
  const shown = cards.filter(m => matchesModel(m, text))
  const online = cards.filter(m => m.online).length

  if (!open) return null
  const pick = id => { onPick(id); onClose() }

  return (
    <Dialog title="Choose a model" size="mid" onClose={onClose}>
      <div className="pb">
        <button type="button" data-model="auto" aria-pressed={currentId === 'auto'} onClick={() => pick('auto')}
          style={{ ...card, width:'100%', ...(currentId === 'auto' ? cardOn : {}) }}>
          <span style={s.modelLabelText}>Auto</span>
          <span style={line}>Eidetic picks the model that fits each message.</span>
        </button>
        <input value={text} onChange={e => setText(e.target.value)} aria-label="Search models"
          placeholder="Search models" style={{ width:'100%', marginTop:'0.5rem' }} />
        <div role="status" style={{ ...line, margin:'0.4rem 0' }}>
          {catalog.loading && !cards.length ? 'Loading…'
            : text.trim() ? `${shown.length} found`
            : `${online} online${cards.length > online ? ` · ${cards.length - online} offline` : ''}`}
          {catalog.check && ` · ${checkLine(catalog.check)}`}
        </div>
        {catalog.error && (
          <div role="alert" style={{ ...line, color:ALERT, marginBottom:'0.5rem' }}>
            Could not load the newest list.{' '}
            <button type="button" onClick={catalog.refresh} style={s.actionBtn}>Try again</button>
          </div>
        )}
        {!catalog.loading && !catalog.error && cards.length === 0 && (
          <div style={line}>No models to show right now. Auto still works.</div>
        )}
        {cards.length > 0 && shown.length === 0 && <div style={line}>No model matches that.</div>}
        <div style={grid}>
          {shown.map(m => <ModelCard key={m.id} m={m} picked={m.id === currentId} onPick={pick} />)}
        </div>
      </div>
    </Dialog>
  )
}
