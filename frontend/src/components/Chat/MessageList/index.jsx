import { MODEL_LABELS, ROLE_SUBLABELS, COMPARE_MODELS } from '../../../lib/chatConstants.js'
import Turn, { Answer, CopyButton } from './Turn.jsx'
import { Card } from './Cards.jsx'

export default function MessageList({
  conv, files, catalog, ttft, onRetry, onOpenChat,
  onAcceptWrite, onDismissWrite,
  pendingCalendarWrite, onAcceptCalendarWrite, onDismissCalendarWrite,
}) {
  const { messages, activeConvId, emptyNote, bottomRef, pendingWriteFact } = conv
  const modelLabel = id => catalog.labelFor?.(id) || MODEL_LABELS[id] || id
  const subLabel = id => ROLE_SUBLABELS[catalog.roleKeyForId?.(id)] || ''
  const asked = i => { for (let k = i - 1; k >= 0; k--) if (messages[k].role === 'user') return messages[k].text; return '' }
  const retry = i => { const text = asked(i); return text && !conv.loading ? () => onRetry(text) : null }
  const last = messages.length - 1

  return (
    <div className="col chat">
      {messages.length === 0 && (activeConvId
        ? <p className="sm" role="status">{emptyNote}</p>
        : <h1 className="hello">What are we working on?</h1>)}
      {messages.map((m, i) => {
        if (m.role === 'user') return <div key={m.id} className="me"><div className="msg">{m.text}</div></div>
        if (m.role === 'err') return (
          <div key={m.id} className="card" role="alert">
            <p className="bad wrap">{m.text}</p>
            {i === last && retry(i) && <button type="button" className="line" onClick={retry(i)}>Try again</button>}
          </div>
        )
        if (m.role === 'compare') return (
          <div key={m.id} className="cmp">
            {(m.compareOrder?.length ? m.compareOrder : COMPARE_MODELS).map(id => {
              const r = m.responses[id] || { text: '', streaming: false }
              return (
                <div key={id} className="turn">
                  <h3 className="wrap">{m.compareLabels?.[id] || modelLabel(id)}</h3>
                  {subLabel(id) && <p className="sm" style={{ margin: 0 }}>{subLabel(id)}</p>}
                  <div className="msg">{(!r.error || r.text) && <Answer text={r.text} streaming={r.streaming || !r.text} />}</div>
                  {r.error && <p role="alert" className="bad">{r.error}</p>}
                  {!r.streaming && r.text && <div className="acts"><CopyButton text={r.text} /></div>}
                </div>
              )
            })}
          </div>
        )
        return (
          <Turn key={m.id} m={m} chats={conv.conversations} files={files} modelLabel={modelLabel} subLabel={subLabel}
            ttft={i === last ? ttft : null} onRetry={i === last ? retry(i) : null} onOpenChat={onOpenChat} />
        )
      })}
      {pendingWriteFact && (
        <Card title="Save this to memory?" body={pendingWriteFact} yes="Save"
          onYes={() => onAcceptWrite(pendingWriteFact)} onNo={onDismissWrite} />
      )}
      {pendingCalendarWrite && (
        <Card title="Add to your calendar?" body={pendingCalendarWrite.summary} yes="Add"
          onYes={() => onAcceptCalendarWrite(pendingCalendarWrite)} onNo={onDismissCalendarWrite} />
      )}
      <div ref={bottomRef} />
    </div>
  )
}
