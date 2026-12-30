import { useState, useCallback, useEffect } from 'react'
import { apiCall } from '../lib/api.js'

export default function useScheduledPrompts(token) {
  const [autoOpen, setAutoOpen]               = useState(false)
  const [schedules, setSchedules]             = useState([])
  const [schedulesLoading, setSchedulesLoading] = useState(false)
  const [formOpen, setFormOpen]               = useState(false)
  const [editTarget, setEditTarget]           = useState(null)
  const [formName, setFormName]               = useState('')
  const [formPrompt, setFormPrompt]           = useState('')
  const [formSchedule, setFormSchedule]       = useState('daily')
  const [formModel, setFormModel]             = useState('')
  const [formSaving, setFormSaving]           = useState(false)
  const [runsMap, setRunsMap]                 = useState({})
  const [runsLoading, setRunsLoading]         = useState({})
  const [expandedId, setExpandedId]           = useState(null)
  const [triggeringId, setTriggeringId]       = useState(null)

  const [note, setNote]                       = useState(null)

  const fail = r => setNote({ ok: false, text: r.error })

  const loadSchedules = useCallback(async () => {
    setSchedulesLoading(true)
    const r = await apiCall(token, 'GET', '/api/scheduled-prompts')
    if (r.ok) setSchedules(r.data); else fail(r)
    setSchedulesLoading(false)
  }, [token])

  useEffect(() => { if (autoOpen) loadSchedules() }, [autoOpen])

  async function saveSchedule() {
    setFormSaving(true); setNote(null)
    const body = { name: formName, prompt: formPrompt, schedule: formSchedule, model_override: formModel.trim() || null }
    const r = editTarget
      ? await apiCall(token, 'PATCH', `/api/scheduled-prompts/${editTarget.id}`, body)
      : await apiCall(token, 'POST', '/api/scheduled-prompts', body)
    if (r.ok) { await loadSchedules(); setFormOpen(false); setNote({ ok: true, text: 'Schedule saved' }) }
    else fail(r)
    setFormSaving(false)
  }

  async function deleteSchedule(id) {
    if (!window.confirm('Delete this schedule?')) return
    setNote(null)
    const r = await apiCall(token, 'DELETE', `/api/scheduled-prompts/${id}`)
    if (!r.ok) { fail(r); return }
    setSchedules(prev => prev.filter(s => s.id !== id))
    if (expandedId === id) setExpandedId(null)
    setNote({ ok: true, text: 'Schedule deleted' })
  }

  async function toggleActive(sc) {
    setNote(null)
    const r = await apiCall(token, 'PATCH', `/api/scheduled-prompts/${sc.id}`, { is_active: !sc.is_active })
    if (r.ok) setSchedules(prev => prev.map(s => s.id === sc.id ? { ...s, is_active: !sc.is_active } : s))
    else fail(r)
  }

  async function triggerRun(id) {
    setTriggeringId(id); setNote(null)
    const r = await apiCall(token, 'POST', `/api/scheduled-prompts/${id}/run`)
    if (r.ok) { setNote({ ok: true, text: 'Run started' }); setExpandedId(id); loadRuns(id) }
    else fail(r)
    setTriggeringId(null)
  }

  async function loadRuns(id) {
    setRunsLoading(prev => ({ ...prev, [id]: true }))
    const r = await apiCall(token, 'GET', `/api/scheduled-prompts/${id}/runs`)
    if (r.ok) setRunsMap(prev => ({ ...prev, [id]: r.data })); else fail(r)
    setRunsLoading(prev => ({ ...prev, [id]: false }))
  }

  function openCreate() {
    setEditTarget(null)
    setFormName(''); setFormPrompt(''); setFormSchedule('daily'); setFormModel('')
    setNote(null); setFormOpen(true)
  }

  function openEdit(sc) {
    setEditTarget(sc)
    setFormName(sc.name); setFormPrompt(sc.prompt || ''); setFormSchedule(sc.cron_expr || 'daily')
    setFormModel(sc.model_override || '')
    setNote(null); setFormOpen(true)
  }

  function toggleExpanded(id) {
    if (expandedId === id) { setExpandedId(null); return }
    setExpandedId(id)
    loadRuns(id)
  }

  return {
    autoOpen, setAutoOpen,
    schedules, schedulesLoading,
    formOpen, setFormOpen,
    editTarget,
    formName, setFormName,
    formPrompt, setFormPrompt,
    formSchedule, setFormSchedule,
    formModel, setFormModel,
    formSaving,
    runsMap, runsLoading,
    expandedId, triggeringId,
    note,
    loadRuns,
    loadSchedules,
    saveSchedule,
    deleteSchedule,
    toggleActive,
    triggerRun,
    openCreate,
    openEdit,
    toggleExpanded,
  }
}
