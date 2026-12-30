import { useMemo, useState } from 'react'
import Dialog from '../../ui/Dialog.jsx'
import { COMPARE_MODELS } from '../../../lib/chatConstants.js'

const MAX_COMPARE = 4

export default function ComparePicker({ catalog, compareModels, setCompareModels, setCompareMode, onClose }) {
  const [filter, setFilter] = useState('')
  const [picked, setPicked] = useState(() => {
    if (compareModels && compareModels.length) return compareModels
    return catalog?.defaultCompareIds?.length ? catalog.defaultCompareIds : COMPARE_MODELS
  })

  const options = useMemo(() => {
    const all = [...(catalog?.roleModelList || []), ...(catalog?.catalogModels || [])]
    const needle = filter.trim().toLowerCase()
    const list = needle
      ? all.filter(m => m.id.toLowerCase().includes(needle) || (m.label || '').toLowerCase().includes(needle))
      : all
    return list.slice(0, 24)
  }, [filter, catalog?.roleModelList, catalog?.catalogModels])

  function toggle(id) {
    setPicked(prev => {
      if (prev.includes(id)) return prev.filter(x => x !== id)
      return prev.length >= MAX_COMPARE ? prev : [...prev, id]
    })
  }

  function confirm() {
    if (picked.length < 2) return
    setCompareModels(picked)
    setCompareMode(true)
    onClose()
  }

  return (
    <Dialog title="Compare models" onClose={onClose}>
      <div className="pb">
        <input type="search" aria-label="Search models to compare" placeholder="Search models" value={filter} onChange={e => setFilter(e.target.value)} autoFocus />
        {options.map(m => {
          const checked = picked.includes(m.id)
          return (
            <label key={m.id} className="li">
              <input type="checkbox" checked={checked} disabled={!checked && picked.length >= MAX_COMPARE} onChange={() => toggle(m.id)} />
              <span className="grow wrap">{m.label || m.id}</span>
              {m.roles?.length > 0 && <span className="sm">{m.roles.join('/')}</span>}
            </label>
          )
        })}
        {options.length === 0 && <p className="sm">No matches</p>}
        <div className="row" style={{ marginTop: 14 }}>
          <span className="sm grow">{picked.length} of {MAX_COMPARE} chosen. Pick at least 2.</span>
          <button type="button" className="text" onClick={onClose}>Cancel</button>
          <button type="button" className="btn" disabled={picked.length < 2} onClick={confirm}>Compare</button>
        </div>
      </div>
    </Dialog>
  )
}
