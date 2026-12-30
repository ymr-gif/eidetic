import { useState, useCallback, useEffect } from 'react'
import { apiCall } from '../lib/api.js'

export default function useGoals(token) {
  const [goalsOpen, setGoalsOpen]       = useState(false)
  const [goals, setGoals]               = useState([])
  const [goalsLoading, setGoalsLoading] = useState(false)
  const [statusFilter, setStatusFilter] = useState('all')
  const [formOpen, setFormOpen]         = useState(false)
  const [editTarget, setEditTarget]     = useState(null)
  const [formTitle, setFormTitle]       = useState('')
  const [formDesc, setFormDesc]         = useState('')
  const [formStatus, setFormStatus]     = useState('active')
  const [formSaving, setFormSaving]     = useState(false)

  const [goalsNote, setGoalsNote]       = useState(null)
  const fail = res => setGoalsNote({ ok: false, text: res.error })

  const loadGoals = useCallback(async (status = 'all') => {
    setGoalsLoading(true)
    const qs = status !== 'all' ? `?status=${encodeURIComponent(status)}` : ''
    const res = await apiCall(token, 'GET', `/api/goals${qs}`)
    if (res.ok) setGoals(res.data || [])
    else fail(res)
    setGoalsLoading(false)
  }, [token])

  useEffect(() => { if (goalsOpen) loadGoals(statusFilter) }, [goalsOpen])

  async function saveGoal() {
    setFormSaving(true)
    setGoalsNote(null)
    const body = { title: formTitle.trim(), description: formDesc, status: formStatus }
    const res = editTarget
      ? await apiCall(token, 'PATCH', `/api/goals/${editTarget.id}`, body)
      : await apiCall(token, 'POST', '/api/goals', body)
    if (res.ok) {
      setGoalsNote({ ok: true, text: editTarget ? 'Goal updated' : 'Goal created' })
      await loadGoals(statusFilter); setFormOpen(false)
    } else fail(res)
    setFormSaving(false)
  }

  async function deleteGoal(id) {
    if (!window.confirm('Delete this goal?')) return
    const res = await apiCall(token, 'DELETE', `/api/goals/${id}`)
    if (!res.ok) { fail(res); return }
    setGoals(prev => prev.filter(g => g.id !== id))
    setGoalsNote({ ok: true, text: 'Goal deleted' })
  }

  async function toggleStatus(goal) {
    const next = goal.status === 'active' ? 'paused' : 'active'
    const res = await apiCall(token, 'PATCH', `/api/goals/${goal.id}`, { status: next })
    if (!res.ok) { fail(res); return }
    setGoalsNote(null)
    setGoals(prev => prev.map(g => g.id === goal.id ? { ...g, status: next } : g))
  }

  async function linkConversation(goalId, conversationId) {
    const res = await apiCall(token, 'POST', `/api/goals/${goalId}/link/${encodeURIComponent(conversationId)}`)
    if (!res.ok) { fail(res); return }
    setGoalsNote({ ok: true, text: 'Chat linked to the goal' })
    setGoals(prev => prev.map(g => g.id === goalId
      ? { ...g, linked_conversation_ids: [...(g.linked_conversation_ids || []), conversationId] }
      : g))
  }

  function openCreate() {
    setGoalsNote(null); setEditTarget(null); setFormTitle(''); setFormDesc(''); setFormStatus('active')
    setFormOpen(true)
  }

  function openEdit(goal) {
    setGoalsNote(null); setEditTarget(goal); setFormTitle(goal.title); setFormDesc(goal.description || ''); setFormStatus(goal.status || 'active')
    setFormOpen(true)
  }

  function changeFilter(f) {
    setGoalsNote(null); setStatusFilter(f); loadGoals(f)
  }

  return {
    goalsOpen, setGoalsOpen,
    goals, goalsLoading, goalsNote,
    statusFilter, changeFilter,
    formOpen, setFormOpen,
    editTarget,
    formTitle, setFormTitle,
    formDesc, setFormDesc,
    formStatus, setFormStatus,
    formSaving,
    loadGoals,
    saveGoal,
    deleteGoal,
    toggleStatus,
    linkConversation,
    openCreate,
    openEdit,
  }
}
