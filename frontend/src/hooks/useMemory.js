import { useState, useRef, useEffect, useCallback } from 'react'
import { apiCall } from '../lib/api.js'
import useAction from './useAction.js'

export default function useMemory(token) {
  const [memOpen, setMemOpen] = useState(false)
  const [memTab, setMemTab] = useState('view')
  const [memData, setMemData] = useState(null)
  const [memLoading, setMemLoading] = useState(false)
  const [memFlashed, setMemFlashed] = useState(false)
  const [memTick, setMemTick] = useState(0)
  const [memPending, setMemPending] = useState(false)
  const [editContent, setEditContent] = useState('')
  const [editProj, setEditProj] = useState('')
  const [memSaving, setMemSaving] = useState(false)
  const [memHistory, setMemHistory] = useState([])
  const [histLoading, setHistLoading] = useState(false)
  const [diffIdx, setDiffIdx] = useState(null)
  const [conflicts, setConflicts] = useState([])
  const [conflictsLoading, setConflictsLoading] = useState(false)

  const authHeaders = { 'Authorization': `Bearer ${token}` }
  const prevMemSig = useRef('')
  const writes = useRef(0)
  const { busy: memBusy, note: memNote, setNote: setMemNote, run: runMem } = useAction()

  const pollMemory = useCallback(async (showSpinner = false) => {
    if (showSpinner) setMemLoading(true)
    const seen = writes.current
    try {
      const r = await fetch('/api/memory', { headers: authHeaders })
      if (!r.ok) return
      const data = await r.json()
      if (seen !== writes.current) return
      const sig  = (data.content || '') + '|' + (data.project_summary || '')
      if (sig !== prevMemSig.current) {
        prevMemSig.current = sig; setMemData(data); setMemFlashed(true)
        setTimeout(() => setMemFlashed(false), 1800)
      }
    } catch { /* ignore */ }
    finally { if (showSpinner) setMemLoading(false) }
  }, [token])

  useEffect(() => {
    if (!memOpen) return
    pollMemory(true)
    const id = setInterval(() => pollMemory(), 20000)
    return () => clearInterval(id)
  }, [memOpen])

  useEffect(() => {
    if (memTick === 0) return
    setMemPending(true); let count = 0
    const id = setInterval(() => { pollMemory(); if (++count >= 15) { clearInterval(id); setMemPending(false) } }, 2000)
    return () => { clearInterval(id); setMemPending(false) }
  }, [memTick])

  useEffect(() => {
    if (memTab !== 'history') return
    setHistLoading(true)
    fetch('/api/memory/history', { headers: authHeaders })
      .then(r => r.ok ? r.json() : [])
      .then(h => { setMemHistory(h); setDiffIdx(null) }).catch(() => {})
      .finally(() => setHistLoading(false))
  }, [memTab])

  function openEdit() { setEditContent(memData?.content || ''); setEditProj(memData?.project_summary || ''); setMemTab('edit') }
  function cancelEdit() { setMemTab('view') }

  function showSheet(data) {
    writes.current += 1
    setMemData(data); prevMemSig.current = (data.content||'')+'|'+(data.project_summary||'')
    setMemFlashed(true); setTimeout(() => setMemFlashed(false), 1800)
  }

  async function saveEdit() {
    setMemSaving(true)
    const res = await runMem('save', () => apiCall(token, 'PUT', '/api/memory', { content: editContent, project_summary: editProj }), 'Memory saved')
    if (res.ok) { showSheet(res.data); setMemTab('view') }
    setMemSaving(false)
    return res.ok
  }

  async function changeLine(field, line, next) {
    const res = await runMem('line', async () => {
      const cur = await apiCall(token, 'GET', '/api/memory')
      if (!cur.ok) return cur
      const lines = (cur.data?.[field] || '').split('\n')
      const i = lines.indexOf(line)
      if (i < 0) { showSheet(cur.data); return { ok: false, error: 'Memory changed in the meantime. Look again.' } }
      if (next === null) lines.splice(i, 1)
      else lines[i] = next
      const body = { content: cur.data.content || '', project_summary: cur.data.project_summary || '', [field]: lines.join('\n') }
      return apiCall(token, 'PUT', '/api/memory', body)
    }, next === null ? 'Forgotten' : 'Saved')
    if (res.ok) showSheet(res.data)
    return res.ok
  }

  const loadConflicts = useCallback(async () => {
    setConflictsLoading(true)
    const res = await apiCall(token, 'GET', '/api/memory/conflicts')
    if (res.ok) setConflicts(res.data || [])
    else setMemNote({ ok: false, text: res.error })
    setConflictsLoading(false)
  }, [token])

  async function resolveConflict(id, strategy) {
    if (strategy === 'discard_both' && !window.confirm('Remove both facts from memory?')) return
    const res = await runMem(`resolve-${id}`, () => apiCall(token, 'POST', `/api/memory/conflicts/${id}/resolve`, { strategy }), 'Conflict resolved')
    if (res.ok) { setConflicts(prev => prev.filter(c => c.id !== id)); pollMemory() }
  }

  async function scanConflicts() {
    const res = await runMem('scan', () => apiCall(token, 'POST', '/api/memory/conflicts/scan'),
      r => `Scan done: ${r.data?.detected ?? 0} found`)
    if (res.ok) loadConflicts()
  }

  async function compactMemory() {
    await runMem('compact', async () => {
      const res = await apiCall(token, 'POST', '/api/memory/compact')
      if (res.ok && res.data?.status === 'skipped') return { ok: false, error: `Not started: ${res.data.reason}` }
      return res
    }, 'Compact queued. The sheet updates when it is done.')
  }

  async function decayMemory() {
    const num = v => (typeof v === 'number' ? v.toFixed(3) : 'none')
    await runMem('decay', () => apiCall(token, 'POST', '/api/memory/decay'),
      r => r.data?.salience_after == null ? 'No memory to decay yet' : `Salience ${num(r.data.salience_before)} to ${num(r.data.salience_after)}`)
  }

  async function deleteEntity(name) {
    if (!window.confirm(`Delete "${name}" and its relations from the graph?`)) return false
    const res = await runMem('entity', () => apiCall(token, 'DELETE', `/api/graph/entities/${encodeURIComponent(name)}`), `Deleted "${name}"`)
    return res.ok
  }

  async function pruneGraph() {
    if (!window.confirm('Delete old, untyped and badly named entities from the graph?')) return false
    const res = await runMem('prune', () => apiCall(token, 'POST', '/api/graph/prune'), r => `Pruned ${r.data?.pruned ?? 0} entities`)
    return res.ok
  }

  async function exportMemory() {
    try { const r = await fetch('/api/memory/export',{headers:authHeaders}); if(!r.ok) { setMemNote({ ok:false, text:`Export failed (${r.status})` }); return } const blob=await r.blob(); const url=URL.createObjectURL(blob); const a=document.createElement('a'); a.href=url; a.download='memory.json'; a.click(); URL.revokeObjectURL(url); setMemNote({ ok:true, text:'Memory exported' }) } catch { setMemNote({ ok:false, text:'Export failed' }) }
  }

  async function handleImport(e) {
    const file=e.target.files?.[0]; if(!file) return
    e.target.value=''
    let json
    try { json = JSON.parse(await file.text()) } catch { setMemNote({ ok:false, text:'That file is not valid JSON' }); return }
    if (!window.confirm('Replace the current memory with this file?')) return
    const res = await runMem('import', () => apiCall(token, 'POST', '/api/memory/import', { content: json?.content || '', project_summary: json?.project_summary || '' }), 'Memory imported')
    if (res.ok) showSheet(res.data)
  }

  return {
    memOpen, setMemOpen,
    memTab, setMemTab,
    memData, setMemData,
    memLoading,
    memFlashed,
    memTick, setMemTick,
    memPending,
    editContent, setEditContent,
    editProj, setEditProj,
    memSaving,
    memHistory,
    histLoading,
    diffIdx, setDiffIdx,
    prevMemSig,
    conflicts,
    conflictsLoading,
    loadConflicts,
    resolveConflict,
    pollMemory,
    openEdit,
    cancelEdit,
    saveEdit,
    changeLine,
    exportMemory,
    handleImport,
    memBusy, memNote, setMemNote,
    scanConflicts, compactMemory, decayMemory, deleteEntity, pruneGraph,
  }
}
