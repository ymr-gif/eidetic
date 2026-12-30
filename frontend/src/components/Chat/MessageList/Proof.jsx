import { useState } from 'react'

export function sourceName(item, files, chats) {
  const f = files.libFiles?.find(x => x.id === item.source_id)
  if (f) return { name: f.filename, from: 'File', open: () => files.viewFile(f.id) }
  const c = chats.find(x => x.id === item.source_id)
  if (c) return { name: c.title || 'Untitled chat', from: 'Chat', chatId: c.id }
  return { name: `Saved passage ${String(item.chunk_id || '').slice(0, 6)}`, from: 'Memory' }
}

export function sourceList(m, files, chats) {
  const seen = new Map()
  for (const item of [...(m.provenance || [])].sort((a, b) => (b.dense_score || 0) - (a.dense_score || 0))) {
    const key = item.source_id || item.chunk_id
    if (seen.has(key)) seen.get(key).count++
    else seen.set(key, { key, count: 1, score: item.dense_score, type: item.retrieval_type, ...sourceName(item, files, chats) })
  }
  return [...seen.values()]
}

const LEVELS = { high: 'Well backed by sources', medium: 'Partly backed by sources', low: 'Weakly backed by sources' }

export default function Proof({ m, sources, modelLabel, subLabel, ttft, onSource }) {
  const [open, setOpen] = useState(false)
  const g = m.grounding && m.grounding.level !== 'none' ? m.grounding : null
  const extras = [m.queryType, m.webSearched && 'searched the web', m.urlFetched && 'read a web page'].filter(Boolean)
  const tools = m.toolCalls || []
  const steps = m.activity || []
  return (
    <div className="proof" role="group" aria-label="Sources and cost">
      {sources.length > 0 && (
        <div>
          {sources.map((x, i) => (
            <button type="button" key={x.key} className="pi" disabled={!x.open && !x.chatId} onClick={() => onSource(x)}
              title={`Match ${(x.score || 0).toFixed(2)}${x.type ? `, ${x.type}` : ''}`}>
              <span className="num">{i + 1}</span>
              <span><span className="hl">{x.name}</span><span className="pfrom">{x.from}{x.count > 1 ? `, ${x.count} passages` : ''}</span></span>
            </button>
          ))}
        </div>
      )}
      <div className="pmeta">
        {g && <span>{LEVELS[g.level] || g.level}, {g.score} of 100</span>}
        {m.model && <span>{[modelLabel(m.model), subLabel(m.model)].filter(Boolean).join(' · ')}</span>}
        {(ttft != null || m.totalTokens) && (
          <span>
            {[ttft != null && `First words ${(ttft / 1000).toFixed(1)}s`,
              m.totalTokens && `${m.totalTokens.toLocaleString()} tokens`,
              m.totalTokens && `$${(m.costUsd || 0).toFixed(5)}`].filter(Boolean).join(' · ')}
          </span>
        )}
        {extras.length > 0 && <span>{extras.join(' · ')}</span>}
        {(tools.length > 0 || steps.length > 0) && (
          <button type="button" className="text" aria-expanded={open} onClick={() => setOpen(!open)}>
            {open ? 'Hide tools and steps' : 'Tools and steps'}
          </button>
        )}
        {open && (
          <div className="det">
            <dl>
              {tools.length > 0 && <dt>Tools it ran</dt>}
              {tools.map((t, i) => (
                <dd key={i}>
                  <details>
                    <summary>{t.name}</summary>
                    <span className="wrap" style={{ whiteSpace: 'pre-wrap' }}>{t.result == null ? 'No result' : String(t.result)}</span>
                  </details>
                </dd>
              ))}
              {steps.length > 0 && <dt>Steps</dt>}
              {steps.map((a, i) => (
                <dd key={`s${i}`} className={a.level === 'error' ? 'bad' : ''}>{a.detail}{typeof a.ms === 'number' ? ` · ${a.ms}ms` : ''}</dd>
              ))}
            </dl>
          </div>
        )}
      </div>
    </div>
  )
}
