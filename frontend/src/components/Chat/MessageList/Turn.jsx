import { useCallback, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import Popover from '../../ui/Popover.jsx'
import Proof, { sourceList } from './Proof.jsx'

export function Answer({ text, streaming }) {
  if (streaming && !text) return <p className="sm" role="status">Thinking</p>
  if (streaming) return <p style={{ whiteSpace: 'pre-wrap' }}>{text}<span className="caret" aria-hidden="true" /></p>
  return <div className="md-body"><ReactMarkdown remarkPlugins={[remarkGfm]}>{text}</ReactMarkdown></div>
}

export function CopyButton({ text }) {
  const [state, setState] = useState('Copy')
  async function copy() {
    try { await navigator.clipboard.writeText(text); setState('Copied') } catch { setState('Could not copy') }
    setTimeout(() => setState('Copy'), 2000)
  }
  return <button type="button" className="text" onClick={copy}>{state}</button>
}

export default function Turn({ m, chats, files, modelLabel, subLabel, ttft, onRetry, onOpenChat }) {
  const [anchor, setAnchor] = useState(null)
  const close = useCallback(() => setAnchor(null), [])
  const sources = sourceList(m, files, chats)
  const hasDetails = sources.length || m.model || m.totalTokens || m.toolCalls?.length || m.activity?.length
  const running = m.streaming && (m.toolCalls || []).filter(t => t.result == null)
  function openSource(x) {
    close()
    if (x.open) x.open()
    else if (x.chatId) onOpenChat(x.chatId)
  }
  return (
    <div className="turn ai">
      <div className="ans">
        {m.note && <p className="sm" role="status">{m.note}</p>}
        {running && running.map((t, i) => <p key={i} className="sm" role="status">Using {t.name}</p>)}
        <div className="msg"><Answer text={m.text} streaming={m.streaming} /></div>
        {m.askUser && (
          <div className="card">
            <h3>One question first</h3>
            <p>{m.askUser}</p>
            <p className="sm" style={{ margin: 0 }}>Type your answer below.</p>
          </div>
        )}
        {!m.streaming && (
          <div className="acts">
            {m.text && <CopyButton text={m.text} />}
            {onRetry && <button type="button" className="text" onClick={onRetry}>Retry</button>}
            {!!hasDetails && (
              <button type="button" className="text" aria-haspopup="dialog" aria-expanded={!!anchor}
                onClick={e => { const a = e.currentTarget; setAnchor(v => v ? null : a) }}>
                {sources.length ? `${sources.length} source${sources.length > 1 ? 's' : ''}` : 'Details'}
              </button>
            )}
          </div>
        )}
        {anchor && (
          <Popover anchor={anchor} onClose={close} label="Sources and details" className="wide sheet" alignStart>
            <Proof m={m} sources={sources} modelLabel={modelLabel} subLabel={subLabel} ttft={ttft} onSource={openSource} />
          </Popover>
        )}
      </div>
    </div>
  )
}
