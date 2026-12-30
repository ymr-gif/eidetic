import { useEffect, useState } from 'react'
import Dialog from '../../ui/Dialog.jsx'
import { usePanelProps } from '../PanelPropsContext.js'
import commands from './commands.js'

const SCOPES = [['all', 'All'], ['conversations', 'Chats'], ['files', 'Files'], ['memory', 'Memory'], ['graph', 'Graph'], ['commands', 'Commands']]
const NAMES = Object.fromEntries(SCOPES)

export default function SearchDialog({ onClose, go }) {
  const p = usePanelProps()
  const { search, conv } = p
  const [scope, setScope] = useState('all')
  const [sel, setSel] = useState(0)
  const q = search.searchQuery

  useEffect(() => { search.clearSearch(); search.setSearchScope('all') }, [])
  useEffect(() => { setSel(0) }, [q, scope])

  function pick(v) {
    setScope(v)
    if (v !== 'commands') search.setSearchScope(v)
  }

  const needle = q.trim().toLowerCase()
  const rows = []
  const add = (group, key, label, sub, run) => {
    if (scope === 'all' || scope === group) rows.push({ group, key, label, sub, run })
  }
  const titled = needle ? conv.conversations.filter(c => (c.title || '').toLowerCase().includes(needle)).slice(0, 8) : []
  titled.forEach(c => add('conversations', `t${c.id}`, c.title, '', () => p.selectConv(c.id)))
  const results = needle ? search.searchResults?.results || [] : []
  results.forEach((r, i) => {
    if (r.source === 'conversations' && titled.some(c => c.id === r.id)) return
    const run = r.source === 'conversations' ? () => p.selectConv(r.id)
      : r.source === 'files' ? () => p.files.viewFile(r.id)
      : r.source === 'graph' ? go.graph : () => go.memory('facts')
    add(r.source, `r${i}`, r.title, r.snippet?.slice(0, 90), run)
  })
  commands(p, q, go).forEach(([label, run]) => add('commands', label, label, '', run))
  rows.sort((a, b) => SCOPES.findIndex(s => s[0] === a.group) - SCOPES.findIndex(s => s[0] === b.group))

  function run(row) {
    if (!row) return
    onClose()
    row.run()
  }

  function onKey(e) {
    if (e.key === 'ArrowDown') { e.preventDefault(); setSel(i => Math.min(i + 1, rows.length - 1)) }
    else if (e.key === 'ArrowUp') { e.preventDefault(); setSel(i => Math.max(i - 1, 0)) }
    else if (e.key === 'Enter') { e.preventDefault(); run(rows[sel]) }
  }

  return (
    <Dialog title="Search" size="wide" onClose={onClose}>
      <div className="pb">
        <input type="search" autoFocus aria-label="Search chats, files, memory and commands" placeholder="Search chats, files, memory, or type a command"
          value={q} onChange={e => search.setSearchQuery(e.target.value)} onKeyDown={onKey} />
        <div className="seg row gap">
          {SCOPES.map(([v, label]) => <button key={v} type="button" aria-pressed={scope === v} onClick={() => pick(v)}>{label}</button>)}
        </div>
        <div role="status">
          {search.searchError && <p>{search.searchError}</p>}
          {search.searchLoading && <p className="sm">Searching...</p>}
          {!search.searchLoading && rows.length === 0 && <p>{needle ? `Nothing found for "${q.trim()}".` : 'Type to search.'}</p>}
        </div>
        {rows.map((row, i) => (
          <div key={row.key}>
            {rows[i - 1]?.group !== row.group && <div className="sm grouphead">{NAMES[row.group] || row.group}</div>}
            <button type="button" className="mi pick" aria-current={i === sel ? 'true' : undefined}
              ref={i === sel ? el => el?.scrollIntoView({ block: 'nearest' }) : undefined} onClick={() => run(row)}>
              <span>{row.label}</span>{row.sub && <span className="sm"> {row.sub}</span>}
            </button>
          </div>
        ))}
      </div>
    </Dialog>
  )
}
