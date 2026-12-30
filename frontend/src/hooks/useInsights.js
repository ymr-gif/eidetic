import { useState, useCallback, useEffect } from 'react'
import { apiCall } from '../lib/api.js'

export default function useInsights(token) {
  const [insightsOpen, setInsightsOpen] = useState(false)
  const [insights, setInsights] = useState([])
  const [insightsLoading, setInsightsLoading] = useState(false)
  const [unreadCount, setUnreadCount] = useState(0)
  const [graphStats, setGraphStats] = useState(null)
  const [graphLoading, setGraphLoading] = useState(false)
  const [graphSample, setGraphSample] = useState(null)
  const [graphSampleLoading, setGraphSampleLoading] = useState(false)

  const [insightsNote, setInsightsNote] = useState(null)
  const [graphNote, setGraphNote] = useState(null)
  const fail = res => ({ ok: false, text: res.error })

  const loadInsights = useCallback(async (all = false) => {
    setInsightsLoading(true)
    const res = await apiCall(token, 'GET', `/api/insights${all ? '?all=true' : ''}`)
    if (res.ok) {
      setInsights(res.data || [])
      if (!all) setUnreadCount((res.data || []).length)
    }
    setInsightsNote(res.ok ? null : fail(res))
    setInsightsLoading(false)
  }, [token])

  useEffect(() => { loadInsights() }, [])

  useEffect(() => {
    if (!insightsOpen) return
    loadInsights(true)
  }, [insightsOpen])

  async function markInsightRead(id) {
    const res = await apiCall(token, 'PATCH', `/api/insights/${id}/read`)
    if (!res.ok) { setInsightsNote(fail(res)); return }
    setInsights(prev => prev.map(i => i.id === id ? { ...i, is_read: true } : i))
    setUnreadCount(prev => Math.max(0, prev - 1))
  }

  async function deleteInsight(id) {
    const wasUnread = insights.find(i => i.id === id && !i.is_read)
    if (!window.confirm('Delete this insight?')) return
    const res = await apiCall(token, 'DELETE', `/api/insights/${id}`)
    if (!res.ok) { setInsightsNote(fail(res)); return }
    setInsights(prev => prev.filter(i => i.id !== id))
    if (wasUnread) setUnreadCount(prev => Math.max(0, prev - 1))
    setInsightsNote({ ok: true, text: 'Insight deleted' })
  }

  const loadGraphSample = useCallback(async (limit = 50, entityType = '') => {
    setGraphSampleLoading(true)
    const qs = new URLSearchParams({ limit: String(limit) })
    if (entityType) qs.set('entity_type', entityType)
    const res = await apiCall(token, 'GET', `/api/graph/sample?${qs}`)
    if (res.ok) setGraphSample(res.data)
    setGraphNote(res.ok ? null : fail(res))
    setGraphSampleLoading(false)
  }, [token])

  const loadGraphStats = useCallback(async () => {
    setGraphLoading(true)
    const res = await apiCall(token, 'GET', '/api/graph/stats')
    if (res.ok) setGraphStats(res.data)
    else setGraphNote(fail(res))
    setGraphLoading(false)
  }, [token])

  return {
    insightsOpen, setInsightsOpen,
    insights,
    insightsLoading,
    insightsNote,
    graphNote,
    unreadCount,
    graphStats,
    graphLoading,
    graphSample,
    graphSampleLoading,
    loadGraphSample,
    loadInsights,
    markInsightRead,
    deleteInsight,
    loadGraphStats,
  }
}
