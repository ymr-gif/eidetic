import { useState, useCallback, useEffect } from 'react'
import { apiCall } from '../lib/api.js'

export default function useUsage(token) {
  const [usageOpen, setUsageOpen] = useState(false)
  const [usageData, setUsageData] = useState(null)
  const [usageLoading, setUsageLoading] = useState(false)

  const [usageNote, setUsageNote] = useState(null)
  const [usageByChat, setUsageByChat] = useState(null)

  const loadUsage = useCallback(async () => {
    setUsageLoading(true)
    const res = await apiCall(token, 'GET', '/api/usage')
    if (res.ok) setUsageData(res.data)
    setUsageNote(res.ok ? null : { ok: false, text: res.error })
    setUsageLoading(false)
  }, [token])

  async function loadUsageByChat() {
    setUsageLoading(true)
    const res = await apiCall(token, 'GET', '/api/usage/history')
    if (res.ok) setUsageByChat(res.data?.conversations || [])
    setUsageNote(res.ok ? null : { ok: false, text: res.error })
    setUsageLoading(false)
  }

  useEffect(() => {
    if (!usageOpen) return
    loadUsage()
  }, [usageOpen])

  return {
    usageOpen, setUsageOpen,
    usageData,
    usageLoading,
    loadUsage,
    usageNote, setUsageNote,
    usageByChat, setUsageByChat, loadUsageByChat,
  }
}
