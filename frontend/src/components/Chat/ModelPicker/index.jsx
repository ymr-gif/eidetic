import { useEffect, useMemo, useRef, useState } from 'react'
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
  const boxRef = useRef(null)
  const backTo = useRef(null)

  useEffect(() => {
    if (!open) return
    setText('')
    catalog.refresh()
    backTo.current = document.activeElement
    boxRef.current?.querySelector('[data-model="auto"]')?.focus()
    function onKey(e) {
      if (e.key === 'Escape') { onClose(); return }
      if (e.key !== 'Tab' || !boxRef.current) return
      // Tab stays inside the window
      const stops = [...boxRef.current.querySelectorAll('button:not(:disabled), input')]
      const first = stops[0], last = stops[stops.length - 1]
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus() }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus() }
    }
    window.addEventListener('keydown', onKey)
    return () => {
      window.removeEventListener('keydown', onKey)
      if (backTo.current?.isConnected) backTo.current.focus()
    }
  }, [open])

  const cards = useMemo(() => toModelCards(catalog.allModels, catalog.labelFor, currentId === 'auto' ? '' : currentId), [catalog.allModels, currentId])
  const shown = cards.filter(m => matchesModel(m, text))
  const online = cards.filter(m => m.online).length

  if (!open) return null
  const pick = id => { onPick(id); onClose() }

  return (
    <div style={{ ...s.paletteOverlay, paddingTop:'8vh' }} onClick={onClose}>
      <div ref={boxRef} role="dialog" aria-modal="true" aria-label="Choose a model"
        style={{ ...s.palette, width:'720px', maxHeight:'80vh' }} onClick={e => e.stopPropagation()}>
        <div style={s.settingsHeader}>
          <span style={s.settingsTitle}>Models</span>
          <button type="button" onClick={onClose} style={s.closeBtn} aria-label="Close the model list">✕</button>
        </div>
        <div style={{ padding:'0.6rem 0.9rem', borderBottom:`1px solid ${LINE}` }}>
          <button type="button" data-model="auto" aria-pressed={currentId === 'auto'} onClick={() => pick('auto')}
            style={{ ...card, ...(currentId === 'auto' ? cardOn : {}) }}>
            <span style={s.modelLabelText}>Auto</span>
            <span style={line}>Eidetic picks the model that fits each message.</span>
          </button>
          <input value={text} onChange={e => setText(e.target.value)} aria-label="Search models"
            placeholder="Search models…" style={{ ...s.sideSearchInput, marginTop:'0.5rem' }} />
          <div role="status" style={line}>
            {catalog.loading && !cards.length ? 'Loading…'
              : text.trim() ? `${shown.length} found`
              : `${online} online${cards.length > online ? ` · ${cards.length - online} offline` : ''}`}
            {catalog.check && ` · ${checkLine(catalog.check)}`}
          </div>
        </div>
        <div style={{ ...s.paletteBody, padding:'0.6rem 0.9rem' }}>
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
      </div>
    </div>
  )
}
