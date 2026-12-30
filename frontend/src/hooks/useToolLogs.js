import { useState, useEffect, useCallback } from 'react'
import { apiCall } from '../lib/api.js'

export default function useToolLogs(token, activeConvId) {
  const [toolLogOpen, setToolLogOpen] = useState(false)
  const [toolLogs, setToolLogs] = useState([])
  const [toolLogsLoading, setToolLogsLoading] = useState(false)

  const [toolLogAll, setToolLogAll] = useState(false)
  const [toolLogNote, setToolLogNote] = useState(null)

  const loadToolLogs = useCallback(async (convId) => {
    setToolLogsLoading(true)
    const qs = convId ? `?conversation_id=${encodeURIComponent(convId)}&limit=100` : '?limit=100'
    const res = await apiCall(token, 'GET', `/api/tool-calls${qs}`)
    if (res.ok) setToolLogs(res.data || [])
    setToolLogNote(res.ok ? null : { ok: false, text: res.error })
    setToolLogsLoading(false)
  }, [token])

  useEffect(() => {
    if (!toolLogOpen) return
    loadToolLogs(toolLogAll ? null : activeConvId)
  }, [toolLogOpen, activeConvId, toolLogAll])

  return {
    toolLogOpen, setToolLogOpen,
    toolLogs, setToolLogs,
    toolLogsLoading,
    toolLogAll, setToolLogAll, toolLogNote,
    loadToolLogs,
  }
}
